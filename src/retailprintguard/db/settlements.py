"""Read-only, versioned settlement projection shared by reporting and search.

Amounts and links here are interpretations. The immutable capture, original
printed totals and the fraud engine's correlations are never rewritten.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from retailprintguard.db.models import (
    Document,
    DocumentCorrelationMember,
    DocumentLine,
    DocumentVersion,
    Payment,
    PrintJob,
)

PROJECTION_VERSION = "settlements-1"
_ZERO = Decimal("0.00")
_SALES = {"COMMERCIAL_DOCUMENT", "INVOICE"}
_ORDERS = {"KITCHEN_ORDER", "ORDER"}
_ROOM = re.compile(
    r"(?im)^[ \t]*conto[ \t]*:[ \t]*camera[ \t]+"
    r"([a-z]?\d{1,8}(?:[ \t]?[a-z]|[-/][a-z0-9]{1,6})?)[ \t]*$"
)
_UNPAID = re.compile(r"(?im)^[ \t]*corrispettivo[ \t]+non[ \t]+riscosso[ \t]*$")
_MONEY = r"([+-]?\d{1,9}(?:\.\d{3})*,\d{2})"
_TENDER = re.compile(
    rf"^\s*(CONTANTI?|CARTA(?: DI (?:CREDITO|DEBITO))?|BANCOMAT|BONIFICO(?: BANCARIO)?"
    rf"|ASSEGNO|PAGAMENTO|RESTO)\s*[:\-]?\s+{_MONEY}\s*$", re.I,
)
_PRODUCT = re.compile(rf"^\s*(.+?)\s+{_MONEY}(?:\s+[A-Z])?\s*$", re.I)
_TOTAL = re.compile(r"^\s*TOT(?:ALE)?\b", re.I)
_IGNORE = re.compile(
    r"^(?:SCONT|COPERT|SUBTOT|TOT[A-Z]*\b|IVA\b|TAVOLO\b|ORDINE\b|CONTO\b|PAGAMENTO|RESTO)"
)
_CARD = {"CARTA", "CARTA DI CREDITO", "CARTA DI DEBITO", "BANCOMAT", "CARD", "POS"}
_CASH = {"CONTANTE", "CONTANTI", "CASH"}


@dataclass(slots=True)
class SettlementEntry:
    document_id: UUID
    kind: str
    captured_at: datetime
    issued_at: datetime | None = None
    document_code: str | None = None
    table_code: str | None = None
    room_number: str | None = None
    amount: Decimal | None = None
    settlement: str | None = None
    cash_amount: Decimal | None = None
    card_amount: Decimal | None = None
    counted: bool = False
    transaction_id: UUID | None = None
    association_source: str | None = None
    related_ids: frozenset[UUID] = frozenset()


def _key(value: str | None) -> str:
    return " ".join((value or "").upper().split())


def _product(value: str | None) -> str:
    name = _key(value)
    if _IGNORE.match(name):
        return ""
    name = re.sub(r"[\W_]+", "", name)
    return name if len(name) >= 3 and not name.isdecimal() else ""


def _room_number(body: str) -> str | None:
    numbers = {"".join(m.upper().split()) for m in _ROOM.findall(body)}
    return numbers.pop() if len(numbers) == 1 and _UNPAID.search(body) else None


def _printed_items(body: str) -> set[str]:
    items = set()
    for line in body.splitlines():
        if _TOTAL.match(line):
            break
        if (match := _PRODUCT.match(line)) and (name := _product(match[1])):
            items.add(name)
    return items


def _printed_tenders(body: str) -> list[tuple[str, Decimal]]:
    """Only payment lines between the first total and the tax breakdown."""
    payment_area = False
    tenders = []
    for line in body.splitlines():
        if _TOTAL.match(line):
            if payment_area:
                break
            payment_area = True
        elif payment_area:
            if "ALIQUOTA IVA" in line.upper():
                break
            if match := _TENDER.match(line):
                amount = Decimal(match[2].replace(".", "").replace(",", "."))
                tenders.append((_key(match[1]), amount))
    return tenders


def _allocate(
    entry: SettlementEntry, payments: list[tuple[str, Decimal]], total: Decimal,
) -> bool:
    """Preserve split tenders, subtract change once and never prorate a mismatch."""
    if not payments or any(value < 0 for _, value in payments):
        return False
    cash = sum((v for method, v in payments if method in _CASH), _ZERO)
    card = sum((v for method, v in payments if method in _CARD), _ZERO)
    change = sum((v for method, v in payments if method == "RESTO"), _ZERO)
    if cash < change or sum((v for _, v in payments), _ZERO) - 2 * change != total:
        return False
    cash -= change
    entry.cash_amount = cash if cash else None
    entry.card_amount = card if card else None
    if cash and card:
        entry.settlement = "MIXED"
    elif cash:
        entry.settlement = "CASH"
    elif card:
        entry.settlement = "CARD"
    return True


def _link(a: SettlementEntry, b: SettlementEntry) -> None:
    a.related_ids |= {b.document_id}
    b.related_ids |= {a.document_id}


def _evidence(session: Session) -> list[Any]:
    from retailprintguard.db.repository import _latest_version_id, _version_column

    def semantic(field: str) -> Any:
        column = _version_column(getattr(DocumentVersion, field), getattr(Document, field))
        return column.label(field)

    kind = semantic("document_type")
    meta = DocumentVersion.raw_metadata
    return list(session.execute(
        select(
            Document.id, Document.device_id, Document.captured_at,
            DocumentVersion.id.label("version_id"), kind, semantic("subtype"),
            semantic("external_document_code"), semantic("external_document_code_suffix"),
            semantic("commercial_reference_code"), semantic("table_code"), semantic("order_code"),
            semantic("application_timestamp"), semantic("document_timestamp"),
            semantic("rch_footer_timestamp"), DocumentVersion.normalized_text,
            DocumentVersion.gross_total, DocumentVersion.payment_method,
            DocumentVersion.complete, PrintJob.analysis_excluded,
            meta["settlement_kind"].as_string().label("settlement_kind"),
            meta["z_report_number"].as_string().label("z_number"),
            meta["fiscal_receipt_number"].as_string().label("receipt_number"),
        )
        .select_from(Document)
        .join(PrintJob, PrintJob.id == Document.job_id)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .where(DocumentVersion.id == _latest_version_id())
        .where(kind.in_((*_SALES, *_ORDERS, "MANAGEMENT_DOCUMENT", "PRE_BILL", "ORDER_CHANGE")))
        .order_by(Document.captured_at, Document.id)
    ))


def _current_groups(
    session: Session, entries: dict[UUID, SettlementEntry],
) -> dict[UUID, set[UUID]]:
    from retailprintguard.db.repository import _ranked_correlations

    ranked = _ranked_correlations()
    groups: dict[UUID, set[UUID]] = defaultdict(set)
    authorities: dict[UUID, set[UUID]] = defaultdict(set)
    for identifier, tid, criteria in session.execute(
        select(
            DocumentCorrelationMember.document_id, ranked.c.transaction_id,
            DocumentCorrelationMember.criteria,
        )
        .join(ranked, ranked.c.correlation_id == DocumentCorrelationMember.correlation_id)
        .where(ranked.c.row_number == 1)
    ):
        entry = entries.get(identifier)
        if entry is None:
            continue
        entry.transaction_id = tid
        groups[tid].add(identifier)
        if (
            "ECONOMIC_TOTAL_AUTHORITY" in (criteria or []) and entry.counted
            and entry.kind == "COMMERCIAL_DOCUMENT" and not entry.room_number
        ):
            authorities[tid].add(identifier)
    for tid, ids in groups.items():
        tables = {entries[i].table_code for i in ids if entries[i].table_code}
        rooms = {entries[i].room_number for i in ids if entries[i].room_number}
        for key in ids:
            row = entries[key]
            if (
                tid in authorities and row.kind == "COMMERCIAL_DOCUMENT"
                and not row.room_number and key not in authorities[tid]
            ):
                row.counted = False
            if len(tables) > 1 or len(rooms) > 1 or len(ids) > 128:
                continue
            row.related_ids = frozenset(ids - {key})
            if len(tables) == 1 and not row.table_code:
                row.table_code = next(iter(tables))
                row.association_source = "Tavolo dalla transazione correlata"
    return groups


def _reconcile_copies(
    rows: list[Any], entries: dict[UUID, SettlementEntry], items: dict[UUID, set[str]],
) -> None:
    """A management copy describes the sale. Never add its total a second time."""
    recent: deque[Any] = deque()
    used: set[UUID] = set()
    for row in rows:
        entry = entries[row.id]
        while recent and row.captured_at - recent[0].captured_at > timedelta(seconds=60):
            recent.popleft()
        if entry.kind == "COMMERCIAL_DOCUMENT" and entry.counted and not entry.room_number:
            recent.append(row)
            continue
        ref = _key(row.commercial_reference_code).replace("/", "-")
        if (
            entry.kind != "MANAGEMENT_DOCUMENT" or not ref or not row.complete
            or row.analysis_excluded or row.gross_total is None or entry.room_number
            or _UNPAID.search(row.normalized_text)
        ):
            continue
        tenders = _printed_tenders(row.normalized_text)
        if not tenders or not _allocate(entry, tenders, row.gross_total):
            continue
        tendered = [value for method, value in tenders if method != "RESTO"]
        possible = {row.gross_total, sum(tendered, _ZERO)}
        if len(tendered) > 1:
            possible.add(tendered[-1])
        candidates = [
            sale for sale in recent
            if sale.device_id == row.device_id and sale.id not in used
            and sale.gross_total in possible
            and (
                (row.table_code and _key(row.table_code) == _key(sale.table_code))
                or (row.order_code and _key(row.order_code) == _key(sale.order_code))
                or (sale.external_document_code and _key(sale.external_document_code) == ref)
            )
            and (not sale.external_document_code or _key(sale.external_document_code) == ref)
        ]
        if len(candidates) != 1:
            continue
        sale = candidates[0]
        suffix = _key(sale.external_document_code_suffix)
        exact = bool(sale.external_document_code or (suffix and ref.rsplit("-", 1)[-1] == suffix))
        # A suffix alone is not proof of identity. For inconsistent references
        # report the independently matched tender as probable, never copy the code.
        if not exact and (
            row.captured_at - sale.captured_at > timedelta(seconds=10)
            or not (items[sale.id] & _printed_items(row.normalized_text))
        ):
            continue
        fiscal = entries[sale.id]
        used.add(sale.id)
        _link(fiscal, entry)
        fiscal.amount = row.gross_total
        fiscal.settlement = entry.settlement
        fiscal.cash_amount, fiscal.card_amount = entry.cash_amount, entry.card_amount
        if exact and not fiscal.document_code:
            fiscal.document_code = ref
        if not fiscal.table_code:
            fiscal.table_code = entry.table_code
        if not entry.table_code:
            entry.table_code = fiscal.table_code
        basis = (
            "Copia gestionale riconciliata" if exact
            else "Pagamento probabile da prodotto, importo e orario. Progressivo da verificare"
        )
        fiscal.association_source = entry.association_source = basis


def _associate_orders(
    rows: list[Any], entries: dict[UUID, SettlementEntry], items: dict[UUID, set[str]],
) -> None:
    """Prefer explicit tables. Never infer a table from the clock or amount alone."""
    recent: deque[SettlementEntry] = deque()
    closed: dict[str, datetime] = {}
    for row in rows:
        current = entries[row.id]
        if not row.complete or row.analysis_excluded:
            continue
        if current.kind in _ORDERS and current.table_code:
            recent.append(current)
            continue
        if not current.counted and current.kind != "PRE_BILL":
            continue
        while recent and current.captured_at - recent[0].captured_at > timedelta(minutes=90):
            recent.popleft()
        candidates: dict[str, list[SettlementEntry]] = defaultdict(list)
        for order in recent:
            table = _key(order.table_code)
            if current.table_code and table != _key(current.table_code):
                continue
            if table in closed and order.captured_at <= closed[table]:
                continue
            matches = items[order.document_id] & items[current.document_id]
            age = current.captured_at - order.captured_at
            if not matches or (
                not current.table_code and len(matches) < 2 and age > timedelta(minutes=5)
            ):
                continue
            candidates[table].append(order)
        if len(candidates) == 1 and (current.table_code or not row.order_code):
            table, orders = next(iter(candidates.items()))
            if not current.table_code:
                current.table_code = table
                current.association_source = "Tavolo probabile da prodotti e orario della comanda"
            for order in orders:
                _link(current, order)
                if not order.association_source:
                    order.association_source = "Prodotti e orario compatibili"
        if current.table_code and current.counted:
            closed[_key(current.table_code)] = current.captured_at


def load_settlements(session: Session) -> dict[UUID, SettlementEntry]:
    """Resolve identities across the full archive before filtering by acquisition."""
    rows = _evidence(session)
    entries = {}
    items: dict[UUID, set[str]] = defaultdict(set)
    version_ids = {}
    for row in rows:
        body = (row.normalized_text or "").replace("\r", "")
        room = _room_number(body) if row.document_type in {*_SALES, "MANAGEMENT_DOCUMENT"} else None
        unpaid = _UNPAID.search(body) or row.settlement_kind == "ROOM_CHARGE" or _key(
            row.payment_method
        ) in {"ADDEBITO IN CAMERA", "NON RISCOSSO", "CORRISPETTIVO NON RISCOSSO"}
        counted = (
            row.complete and not row.analysis_excluded and row.gross_total is not None
            and (bool(room) or (row.document_type in _SALES and not unpaid))
        )
        entries[row.id] = SettlementEntry(
            document_id=row.id, kind=row.document_type, captured_at=row.captured_at,
            issued_at=(
                row.application_timestamp or row.document_timestamp or row.rch_footer_timestamp
            ),
            document_code=row.external_document_code, table_code=row.table_code, room_number=room,
            amount=row.gross_total, counted=counted, settlement="ROOM_CHARGE" if room else None,
        )
        if row.complete and not row.analysis_excluded:
            version_ids[row.version_id] = row.id
            if room or row.document_type == "PRE_BILL":
                items[row.id] = _printed_items(body)
    _current_groups(session, entries)
    seen: set[tuple[Any, ...]] = set()
    for row in rows:
        entry = entries[row.id]
        if not entry.counted:
            continue
        key: tuple[Any, ...] = (row.id,)
        if entry.room_number and entry.document_code:
            key = (row.device_id, "ROOM", entry.document_code)
        elif row.z_number and row.receipt_number:
            key = (row.device_id, entry.kind, row.z_number, row.receipt_number)
        elif entry.document_code and entry.transaction_id is not None:
            key = (row.device_id, entry.kind, entry.transaction_id, entry.document_code)
        if key in seen:
            entry.counted = False
        seen.add(key)
    payments: dict[UUID, list[tuple[str, Decimal]]] = defaultdict(list)
    for version_id, method, amount in session.execute(
        select(Payment.document_version_id, Payment.method, Payment.amount)
        .where(
            Payment.document_version_id.in_(version_ids.keys()), Payment.currency == "EUR",
            Payment.status == "RECORDED",
        )
    ):
        if method:
            payments[version_ids[version_id]].append((_key(method), amount))
    for row in rows:
        entry = entries[row.id]
        if not entry.counted or entry.room_number:
            continue
        tenders = payments[row.id]
        if not tenders and row.payment_method:
            tenders = [(_key(row.payment_method), row.gross_total)]
        _allocate(entry, tenders, row.gross_total)
    for version_id, description in session.execute(
        select(DocumentLine.document_version_id, DocumentLine.description)
        .where(
            DocumentLine.document_version_id.in_(version_ids.keys()),
            DocumentLine.description.is_not(None), DocumentLine.cancelled.is_(False),
            DocumentLine.removed.is_(False), DocumentLine.quantity > 0,
        )
    ):
        key = version_ids[version_id]
        if entries[key].kind in _ORDERS | _SALES and (name := _product(description)):
            items[key].add(name)
    _reconcile_copies(rows, entries, items)
    _associate_orders(rows, entries, items)
    return entries


def period_totals(
    entries: dict[UUID, SettlementEntry], filters: dict[str, Any],
) -> dict[str, Any]:
    lower, upper = filters.get("from"), filters.get("to")
    rooms = sales = cash = card = _ZERO
    count = excluded = receipts = classified = probable = 0
    for entry in entries.values():
        if (lower and entry.captured_at < lower) or (upper and entry.captured_at >= upper):
            continue
        if entry.room_number and not entry.counted:
            excluded += 1
        if not entry.counted or entry.amount is None:
            continue
        if entry.room_number:
            rooms += entry.amount
            count += 1
        else:
            sales += entry.amount
            receipts += 1
            if entry.settlement:
                classified += 1
                if (entry.association_source or "").startswith("Pagamento probabile"):
                    probable += 1
            cash += entry.cash_amount or _ZERO
            card += entry.card_amount or _ZERO
    return {
        "room_charge_count": count,
        "room_charge_total": rooms,
        "room_charge_excluded": excluded,
        "observed_receipts_total": sales,
        "observed_receipts_count": receipts,
        "cash_total": cash if classified else None,
        "card_total": card if classified else None,
        "payments_unclassified_total": sales - cash - card,
        "payment_basis": (
            "Scontrini e fatture al netto del resto verificato"
            + (f" · {probable} abbinamenti con progressivo da verificare" if probable else "")
        ),
    }
