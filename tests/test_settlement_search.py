"""Focused tests for the document search contract on synthetic projections."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_api import _client, _login
from test_db_repository import NOW, _add_correlated_document, _factory, _seed_api

from retailprintguard.db.models import DocumentVersion
from retailprintguard.db.repository import SqlAlchemyApiRepository


def test_search_accepts_single_digit_filters_and_requires_a_criterion() -> None:
    client, repository = _client()
    headers = _login(client, "reader")
    endpoint = "/api/v1/search"
    response = client.get(
        endpoint,
        params={
            "room_number": " 8 ", "table_code": "4", "document_code": "0001",
            "settlement": "ROOM_CHARGE", "associated": "false", "time_basis": "issued",
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert repository.last_search_filters == {
        "room_number": "8", "table_code": "4", "document_code": "0001",
        "settlement": "ROOM_CHARGE", "associated": False, "time_basis": "issued",
        "from": None, "to": None, "include_technical": False,
    }
    by_time = client.get(endpoint, params={"from": NOW.isoformat()}, headers=headers)
    assert by_time.status_code == 200
    assert repository.last_search_filters["time_basis"] == "captured"
    assert repository.last_search_filters["associated"] is True
    for params in (
        {}, {"q": "A"}, {"room_number": " "}, {"settlement": "UNKNOWN"},
        {"table_code": "A", "time_basis": "printed"}, {"from": "2042-05-06T00:00:00"},
    ):
        assert client.get(endpoint, params=params, headers=headers).status_code == 422


@pytest.fixture
def linked_documents(monkeypatch):
    engine, factory = _factory()
    ids = _seed_api(factory)
    with factory.begin() as session:
        charge, version = _add_correlated_document(
            session, ids, document_type="MANAGEMENT_DOCUMENT", total="12.35", complete=True,
        )
        current = session.get(DocumentVersion, version)
        current.external_document_code = "0050-0001"
        current.external_document_code_suffix = "0001"
        current.table_code = None
        current.normalized_text = "Conto: Camera 8\nCORRISPETTIVO NON RISCOSSO"
        current.application_timestamp = NOW - timedelta(minutes=5)
        other, _ = _add_correlated_document(
            session, ids, document_type="COMMERCIAL_DOCUMENT", total="13.50",
            complete=True, minute=3,
        )
        hidden, _ = _add_correlated_document(
            session, ids, document_type="DEVICE_RESPONSE", total=None,
            complete=True, minute=2,
        )
    ids.update(charge=charge, other=other, hidden=hidden)
    # This fixture isolates search visibility, date selection and expansion from
    # the independent rules constructing the current settlement projection.
    entries = {
        ids["document"]: SimpleNamespace(
            room_number=None, table_code="LAB-25", document_code="PB-0001",
            transaction_id=ids["transaction"], settlement="CASH", counted=False,
            cash_amount=Decimal("100.00"), card_amount=None, association_source=None,
            related_ids=frozenset({charge}),
        ),
        charge: SimpleNamespace(
            room_number="8", table_code="LAB-25", document_code="0050-0001",
            transaction_id=ids["transaction"], settlement="ROOM_CHARGE", counted=True,
            amount=Decimal("12.35"),
            cash_amount=None, card_amount=None, association_source="Tavolo correlato",
            related_ids=frozenset({ids["document"], hidden}),
        ),
        other: SimpleNamespace(
            room_number=None, table_code="LAB-25", document_code=None,
            transaction_id=None, settlement="MIXED", counted=True, amount=Decimal("13.50"),
            cash_amount=Decimal("3.50"), card_amount=Decimal("10.00"),
            association_source=None, related_ids=frozenset(),
        ),
    }
    monkeypatch.setattr("retailprintguard.db.settlements.load_settlements", lambda _: entries)
    try:
        yield SqlAlchemyApiRepository(factory), ids
    finally:
        engine.dispose()


def test_search_expands_only_visible_linked_rows_and_paginates_globally(linked_documents) -> None:
    repo, ids = linked_documents
    filters = {"room_number": "8", "settlement": "ROOM_CHARGE"}
    first, total = repo.search(query="", filters=filters, limit=1, offset=0)
    second, remaining = repo.search(query="", filters=filters, limit=1, offset=1)
    assert total == remaining == 2
    assert [first[0].entity_id, second[0].entity_id] == [ids["charge"], ids["document"]]
    assert [first[0].match_kind, second[0].match_kind] == ["direct", "related"]
    assert first[0].transaction_id == ids["transaction"]
    assert first[0].table_code == "LAB-25"
    assert first[0].room_number == "8"
    assert first[0].gross_total == Decimal("12.35")
    assert repo.search(query="", filters=filters, limit=1, offset=2) == ([], 2)
    visible, total = repo.search(
        query="", filters={**filters, "include_technical": True}, limit=10, offset=0,
    )
    assert total == 3
    assert ids["hidden"] in {hit.entity_id for hit in visible}
    detail = repo.get_document(ids["charge"])
    assert detail is not None and detail.table_code is None
    assert detail.associated_table_code == "LAB-25"
    assert detail.room_number == "8" and detail.settlement == "ROOM_CHARGE"


def test_search_times_are_half_open_and_use_capture_when_issuance_missing(linked_documents) -> None:
    repo, ids = linked_documents
    filters = {"room_number": "8", "from": NOW - timedelta(minutes=5), "to": NOW}
    assert repo.search(query="", filters=filters, limit=10, offset=0) == ([], 0)
    hits, total = repo.search(
        query="", filters={**filters, "time_basis": "issued"}, limit=10, offset=0,
    )
    assert total == 1 and hits[0].entity_id == ids["charge"]
    assert hits[0].issued_at == filters["from"]
    assert hits[0].captured_at == NOW + timedelta(minutes=1, seconds=1)
    hits, total = repo.search(
        query="", filters={
            "from": NOW, "to": NOW + timedelta(seconds=1), "time_basis": "issued",
        }, limit=10, offset=0,
    )
    assert total == 1 and hits[0].entity_id == ids["document"]
    assert hits[0].issued_at is None and hits[0].captured_at == NOW


def test_search_exact_identifiers_and_mixed_payments(linked_documents) -> None:
    repo, ids = linked_documents
    for code in ("0001", "0050-0001"):
        hits, total = repo.search(
            query="Camera", filters={
                "table_code": "lab-25", "document_code": code, "associated": False,
            }, limit=10, offset=0,
        )
        assert total == 1 and hits[0].entity_id == ids["charge"]
    for payment in ("CASH", "CARD"):
        hits, total = repo.search(
            query="", filters={"settlement": payment, "associated": False}, limit=10, offset=0,
        )
        assert total == 1 and hits[0].entity_id == ids["other"]
        assert hits[0].cash_amount == Decimal("3.50")
        assert hits[0].card_amount == Decimal("10.00")
    assert repo.search(query="", filters={"room_number": "80"}, limit=10, offset=0) == ([], 0)


def test_search_free_text_joins_only_visible_entities_and_escapes_wildcards(
    linked_documents,
) -> None:
    repo, ids = linked_documents
    hits, total = repo.search(query="POS uno", limit=10, offset=0)
    assert total == 4
    assert {hit.entity_id for hit in hits} == {
        ids["charge"], ids["document"], ids["other"], ids["device"],
    }
    assert repo.search(query="P%S uno", limit=10, offset=0) == ([], 0)
    assert repo.search(query="P_S uno", limit=10, offset=0) == ([], 0)
