from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from retailprintguard.api.auth import TokenService
from retailprintguard.api.main import create_app
from retailprintguard.api.schemas import AuditEntry, BeeperPattern, RoleName, UserPrincipal
from retailprintguard.common.beeper import has_order_beeper
from retailprintguard.common.config import DeviceConfig
from retailprintguard.db import Base, create_db_engine, session_factory
from retailprintguard.db.models import AuditLog, BeeperProfile, PrintJob, User
from retailprintguard.db.repository import SqlAlchemyApiRepository
from retailprintguard.parser.beeper import (
    PosBeeperConfiguration,
    PosBeeperDispatcher,
    PosBeeperTarget,
)
from retailprintguard.parser.beeper_control import BeeperControl

PATTERN = {"count": 2, "on_ms": 400, "off_ms": 100}
URL = "/api/v1/devices"


@pytest.fixture
def controls(tmp_path: Path):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    factory = session_factory(engine)
    device_ids = ("pos_1", "pos_2", "pos_3")
    repo = SqlAlchemyApiRepository(factory, beeper_ids=device_ids)
    admin_id = uuid4()
    with factory.begin() as session:
        session.add(User(id=admin_id, username="admin", display_name="Test", password_hash="-"))
    secret = b"synthetic-json-web-token-signing-key-for-local-test"
    tokens = TokenService(secret, lifetime_minutes=5)

    def headers(role: RoleName):
        user = UserPrincipal(id=admin_id, username="tester", roles=(role,))
        return {"Authorization": f"Bearer {tokens.issue(user)}"}

    calls = []

    def sender(target, command, timeout):
        calls.append((target.device_id, command))
        if target.device_id == "pos_2":
            raise TimeoutError

    dispatcher = PosBeeperDispatcher(
        PosBeeperConfiguration(enabled=True, printer_selectors=frozenset({"3"})),
        tuple(PosBeeperTarget(key, f"192.0.2.{i}", 9100) for i, key in enumerate(device_ids, 1)),
        sender=sender, managed=True,
    )
    control = BeeperControl(factory, dispatcher, device_ids)
    try:
        assert control.refresh()
        with TestClient(create_app(repository=repo, jwt_secret=secret)) as client:
            client.headers.update(headers(RoleName.ADMIN))
            yield client, control, dispatcher, factory, calls, headers, repo
    finally:
        control.close()
        dispatcher.close()
        engine.dispose()


def test_only_configured_order_printers_accept_web_controls():
    base = dict(
        id="pos_1", name="Comande BAR", type="pos", parser="escpos",
        listen_ip="192.0.2.1", listen_port=9100, target_ip="192.0.2.2", target_port=9100,
        allowed_clients=["192.0.2.9"],
    )
    assert has_order_beeper(DeviceConfig(**base))
    assert has_order_beeper(DeviceConfig(**(base | {"name": "POS", "role": "comande_cucina"})))
    for override in (
        {"name": "Preconto"}, {"enabled": False}, {"type": "rch", "parser": "rch_observed"},
        {"type": "epson", "parser": "opaque_raw"},
    ):
        assert not has_order_beeper(DeviceConfig(**(base | override)))


def test_per_printer_updates_survive_restart_and_conflicts_are_atomic(controls):
    client, control, dispatcher, factory, calls, _, _repo = controls
    profiles = client.get(f"{URL}/beepers").json()
    assert [row["enabled"] for row in profiles] == [False, False, True]
    assert profiles[2]["on_ms"] == 300
    body = {**PATTERN, "enabled": True, "revision": 0}
    path = f"{URL}/pos_1/beeper"
    result = client.put(path, json=body)
    assert result.status_code == 200
    assert result.json() == {**body, "device_id": "pos_1", "revision": 1}
    assert client.put(path, json=body).status_code == 409
    assert control.refresh()
    assert dispatcher.enqueue("pos_1", event_id="synthetic-order")
    assert dispatcher.drain(1)
    assert calls == [("pos_1", bytes.fromhex("1b 28 41 05 00 61 64 02 04 01"))]
    assert dispatcher.supports("pos_3") and not dispatcher.supports("pos_2")
    assert BeeperControl(factory, dispatcher, ("pos_1", "pos_3")).refresh()
    assert not dispatcher.enqueue("pos_1", event_id="synthetic-order")
    assert client.get(f"{URL}/beepers").json()[0] == result.json()
    with factory() as session:
        entry = session.scalars(select(AuditLog)).one()
        assert entry.event_type == "BEEPER_UPDATE"
        assert entry.details["previous"]["enabled"] is False
        assert entry.details["current"]["revision"] == 1


def test_preview_only_sends_sound_without_enabling_or_creating_an_order(controls):
    client, control, dispatcher, factory, calls, *_ = controls
    control.start()
    path = f"{URL}/pos_1/beeper/test"
    before = client.get(f"{URL}/beepers").json()
    response = client.post(path, json=PATTERN)
    assert response.status_code == 200
    assert response.json() == {"status": "sent"}
    assert client.post(path, json=PATTERN).status_code == 429
    assert client.post(f"{URL}/pos_2/beeper/test", json=PATTERN).status_code == 502
    assert client.get(f"{URL}/beepers").json() == before
    assert not dispatcher.supports("pos_1")
    assert calls == [
        ("pos_1", bytes.fromhex("1b 28 41 05 00 61 64 02 04 01")),
        ("pos_2", bytes.fromhex("1b 28 41 05 00 61 64 02 04 01")),
    ]
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(PrintJob)) == 0
        assert session.scalar(select(func.count()).select_from(AuditLog)) == 2


def test_no_delayed_test_or_replay_after_restart(controls):
    _, control, _, factory, calls, _, repo = controls
    entry = AuditEntry(
        actor_id=None,
        action="BEEPER_TEST_REQUESTED", entity_type="device", entity_id="pos_1",
        correlation_id="synthetic", occurred_at=datetime.now(UTC),
    )
    test_id = repo.request_beeper_test("pos_1", BeeperPattern(**PATTERN), entry)
    assert control.refresh()
    assert repo.beeper_test_status("pos_1", test_id) == "queued"
    with factory.begin() as session:
        row = session.get(BeeperProfile, "pos_1")
        row.test_requested_at = datetime.now(UTC) - timedelta(minutes=1)
    assert control.refresh(allow_tests=True)
    assert repo.beeper_test_status("pos_1", test_id) == "expired"
    assert control.refresh(allow_tests=True)
    assert calls == []


def test_beeper_admin_only_strict_validation_and_no_arbitrary_destinations(controls):
    client, _, _, _, calls, headers, _repo = controls
    path = f"{URL}/pos_1/beeper"
    for role in (RoleName.READ_ONLY, RoleName.AUDITOR, RoleName.OPERATOR):
        auth = headers(role)
        assert client.get(f"{URL}/beepers", headers=auth).status_code == 403
        assert client.post(f"{path}/test", headers=auth, json=PATTERN).status_code == 403
        result = client.put(path, headers=auth, json={**PATTERN, "enabled": True, "revision": 0})
        assert result.status_code == 403
    for key in ("rch_1", "epson_1", "pos_unknown", "POS_1"):
        assert client.post(f"{URL}/{key}/beeper/test", json=PATTERN).status_code == 404
    for invalid in (
        {"count": 64}, {"count": True}, {"count": 0}, {"on_ms": 250}, {"off_ms": -100},
        {"on_ms": 25600}, {"host": "192.0.2.1"}, {"port": 9100}, {"enabled": True},
    ):
        assert client.post(f"{path}/test", json=PATTERN | invalid).status_code == 422
    assert calls == []
