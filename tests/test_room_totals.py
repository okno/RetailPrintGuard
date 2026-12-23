"""Synthetic integration checks for document, search and dashboard projections."""

from datetime import timedelta
from decimal import Decimal

import pytest
from test_db_repository import NOW, _add_correlated_document, _factory, _seed_api

from retailprintguard.db.models import Document, DocumentVersion
from retailprintguard.db.repository import SqlAlchemyApiRepository
from retailprintguard.db.settlements import load_settlements

ROOM_TEXT = (
    "Conto: Camera 8\nProdotto esempio 2,10\nTOT 2,10\nCORRISPETTIVO NON RISCOSSO"
)


@pytest.fixture
def settlement_store():
    engine, factory = _factory()
    ids = _seed_api(factory)
    try:
        yield factory, ids, SqlAlchemyApiRepository(factory)
    finally:
        engine.dispose()


def _management(session, ids, number, text, *, total="2.10", complete=True):
    key, version_id = _add_correlated_document(
        session, ids, document_type="MANAGEMENT_DOCUMENT", total=total,
        complete=complete, minute=number,
    )
    version = session.get(DocumentVersion, version_id)
    version.normalized_text = text
    version.external_document_code = f"0044-{number:04d}"
    session.flush()
    return key, version


def test_room_charge_requires_both_markers_and_a_complete_document(settlement_store) -> None:
    factory, ids, repo = settlement_store
    with factory.begin() as session:
        first, _ = _management(session, ids, 1, ROOM_TEXT)
        _management(session, ids, 2, "Conto: Camera 8\nTOT 2,10")
        _management(session, ids, 3, "TOT 2,10\nCORRISPETTIVO NON RISCOSSO")
        _management(session, ids, 4, ROOM_TEXT, complete=False)
        entries = load_settlements(session)
        charges = {
            entry.document_id for entry in entries.values()
            if entry.settlement == "ROOM_CHARGE" and entry.counted
        }
        assert charges == {first}
        assert entries[first].room_number == "8"
        assert entries[first].amount == Decimal("2.10")

    dashboard = repo.dashboard()
    assert dashboard.room_charge_count == 1
    assert dashboard.room_charge_total == Decimal("2.10")
    assert dashboard.observed_receipts_total == Decimal("0")
    hits, total = repo.search(
        query="", limit=10, offset=0,
        filters={
            "room_number": "8", "table_code": "LAB-25",
            "settlement": "ROOM_CHARGE", "associated": False,
        },
    )
    assert total == 1 and hits[0].entity_id == first
    assert hits[0].room_number == "8" and hits[0].table_code == "LAB-25"


def test_equal_room_charges_keep_distinct_codes_and_capture_windows(settlement_store) -> None:
    factory, ids, repo = settlement_store
    with factory.begin() as session:
        first, _ = _management(session, ids, 1, ROOM_TEXT)
        second, _ = _management(session, ids, 9, ROOM_TEXT)
        assert first != second

    full = repo.dashboard()
    assert full.room_charge_count == 2
    assert full.room_charge_total == Decimal("4.20")
    lower = NOW + timedelta(minutes=1, seconds=1)
    upper = NOW + timedelta(minutes=9, seconds=1)
    before = repo.dashboard(filters={"to": lower})
    assert before.room_charge_count == 0 and before.room_charge_total == Decimal("0")
    selected = repo.dashboard(filters={"from": lower, "to": upper})
    assert selected.room_charge_count == 1
    assert selected.room_charge_total == Decimal("2.10")
    after = repo.dashboard(filters={"from": upper})
    assert after.room_charge_count == 1
    assert after.room_charge_total + selected.room_charge_total == full.room_charge_total


def test_mixed_payment_subtracts_change_once_and_links_receipt_to_copy(settlement_store) -> None:
    factory, ids, repo = settlement_store
    with factory.begin() as session:
        fiscal, fiscal_version = _add_correlated_document(
            session, ids, document_type="COMMERCIAL_DOCUMENT", total="10.00",
            complete=True, minute=1,
        )
        sale = session.get(DocumentVersion, fiscal_version)
        sale.external_document_code = None
        sale.external_document_code_suffix = "0003"
        copy, printed = _management(
            session, ids, 2, "TOT 7,00\nContanti 5,00\nCarta di credito 5,00\nRESTO 3,00",
            total="7.00",
        )
        printed.commercial_reference_code = "0043-0003"
        printed.document_timestamp = sale.document_timestamp + timedelta(seconds=1)
        session.get(Document, copy).captured_at = (
            session.get(Document, fiscal).captured_at + timedelta(seconds=1)
        )
        session.flush()
        entries = load_settlements(session)
        assert entries[fiscal].counted and not entries[copy].counted
        assert copy in entries[fiscal].related_ids
        assert entries[fiscal].settlement == "MIXED"
        assert entries[fiscal].cash_amount == Decimal("2.00")
        assert entries[fiscal].card_amount == Decimal("5.00")

    dashboard = repo.dashboard()
    assert dashboard.cash_total == Decimal("2.00")
    assert dashboard.card_total == Decimal("5.00")
    assert dashboard.observed_receipts_count == 1
    assert dashboard.observed_receipts_total == Decimal("7.00")
    assert dashboard.room_charge_count == 0
    for method in ("CARD", "CASH"):
        hits, total = repo.search(
            query="", limit=10, offset=0, filters={"settlement": method, "associated": False},
        )
        assert total == 1 and hits[0].entity_id == fiscal
        assert hits[0].cash_amount == Decimal("2.00")
        assert hits[0].card_amount == Decimal("5.00")


@pytest.mark.parametrize("suffix", ["8B", "8 B", "8 b"])
def test_room_suffix_and_exclusive_classification(settlement_store, suffix) -> None:
    factory, ids, repo = settlement_store
    with factory.begin() as session:
        _, room = _management(session, ids, 4, ROOM_TEXT.replace("Camera 8", "Camera " + suffix))
        room.payment_method = "CONTANTI"
        _management(session, ids, 7, ROOM_TEXT.replace("Camera 8", "Camera 8B"))
        _management(session, ids, 8, ROOM_TEXT.replace("Camera 8", "Camera 7\nConto: Camera 8"))
    dash = repo.dashboard()
    assert dash.room_charge_count == 2 and dash.room_charge_total == Decimal("4.20")
    assert dash.cash_total is None and dash.card_total is None
    hits, total = repo.search(query="", filters={"room_number": "8 b", "associated": False},
                              limit=5, offset=0)
    assert total == 2 and all(hit.room_number == "8B" for hit in hits)


@pytest.mark.parametrize("ambiguous", [False, True])
def test_room_matches_products_only_at_one_recent_table(settlement_store, ambiguous) -> None:
    from retailprintguard.db.models import DocumentCorrelationMember, DocumentLine

    factory, ids, repo = settlement_store
    with factory.begin() as session:
        for i, table in enumerate(("T-1", "T-2")):
            key, version_id = _add_correlated_document(
                session, ids, document_type="KITCHEN_ORDER", total=None,
                minute=i+1, complete=True,
            )
            version = session.get(DocumentVersion, version_id)
            version.table_code = table
            session.add(DocumentLine(
                document_version_id=version_id, sequence=1, quantity=Decimal(1),
                description="Prodotto esempio" if ambiguous or i == 0 else "Altro prodotto",
            ))
            session.flush()
            session.delete(session.get(DocumentCorrelationMember, (ids["correlation"], key)))
        identifier, room = _management(session, ids, 3, ROOM_TEXT)
        session.delete(session.get(DocumentCorrelationMember, (ids["correlation"], identifier)))
        room.table_code = room.order_code = None
    entry = repo.get_document(identifier)
    assert entry.associated_table_code == (None if ambiguous else "T-1")
    if not ambiguous:
        assert "probabile" in entry.association_source
    _, n = repo.search(query="", filters={"room_number": "8"}, limit=10, offset=0)
    assert n == (1 if ambiguous else 2)
