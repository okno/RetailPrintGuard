"""Publish the parser's defaults and apply web settings off the capture path."""

from __future__ import annotations

import logging
import threading
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from retailprintguard.db.base import utc_now
from retailprintguard.db.models import BeeperProfile
from retailprintguard.parser.beeper import PosBeeperConfiguration, PosBeeperDispatcher

LOGGER = logging.getLogger("retailprintguard.parser.beeper")


class BeeperControl:
    """Keep the last working snapshot if the settings database is unavailable."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        dispatcher: PosBeeperDispatcher,
        device_ids: tuple[str, ...],
    ) -> None:
        self._factory = factory
        self._dispatcher = dispatcher
        self._ids = device_ids
        self._initialized = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="rpg-beeper-control", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def _run(self) -> None:
        while not self._stop.wait(0.5):
            if not self.refresh(allow_tests=True):
                self._stop.wait(5)

    def _publish_defaults(self) -> None:
        config = self._dispatcher.configuration
        with self._factory.begin() as session:
            for device_id in sorted(self._ids):
                row = session.get(BeeperProfile, device_id, with_for_update=True)
                if row is None:
                    row = BeeperProfile(device_id=device_id, revision=0)
                    session.add(row)
                if row.revision == 0:
                    row.enabled = config.enabled and config.selects(device_id)
                    row.count, row.on_ms, row.off_ms = config.count, config.on_ms, config.off_ms
        self._initialized = True

    def refresh(self, *, allow_tests: bool = False) -> bool:
        try:
            if not self._initialized:
                self._publish_defaults()
            with self._factory() as session:
                rows = session.scalars(
                    select(BeeperProfile).where(BeeperProfile.device_id.in_(self._ids))
                ).all()
            profiles = {
                row.device_id: PosBeeperConfiguration(
                    enabled=row.enabled, count=row.count, on_ms=row.on_ms, off_ms=row.off_ms
                )
                for row in rows
            }
            self._dispatcher.set_profiles(profiles)
            if allow_tests:
                for row in rows:
                    if row.test_status == "queued" and row.test_id and not self._stop.is_set():
                        self._dispatch_test(row.device_id, row.test_id)
            return True
        except (SQLAlchemyError, ValueError, TypeError) as exc:
            LOGGER.warning(
                "POS beeper settings unavailable",
                extra={"event": "pos_beeper_settings_error", "error": type(exc).__name__},
            )
            return False

    def _dispatch_test(self, device_id: str, test_id: UUID) -> None:
        # Claim before network I/O. A crash or uncertain send must never replay a test.
        match = (BeeperProfile.device_id == device_id, BeeperProfile.test_id == test_id)
        with self._factory.begin() as session:
            claimed = session.execute(
                update(BeeperProfile)
                .where(*match, BeeperProfile.test_status == "queued")
                .values(test_status="sending")
            )
            if claimed.rowcount != 1:
                return
            row = session.get(BeeperProfile, device_id)
            deadline = row.test_requested_at + timedelta(seconds=BeeperProfile.TEST_TTL_SECONDS)
            pattern = row.test_pattern
        status = "expired"
        if not self._stop.is_set() and utc_now() < deadline:
            status = "failed"
            try:
                config = PosBeeperConfiguration(
                    count=pattern["count"], on_ms=pattern["on_ms"], off_ms=pattern["off_ms"]
                )
            except (TypeError, KeyError, ValueError):
                LOGGER.warning("Invalid stored POS beeper test pattern")
            else:
                if self._dispatcher.send_test(device_id, config):
                    status = "sent"
        with self._factory.begin() as session:
            session.execute(
                update(BeeperProfile).where(*match).values(test_status=status, test_pattern=None)
            )
