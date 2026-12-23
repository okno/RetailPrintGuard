"""Format only aggregate dashboard fields for the daily Discord report."""

from decimal import Decimal
from typing import Any


def payment_lines(dashboard: dict[str, Any]) -> list[str]:
    """Accept legacy daily snapshots without inventing unknown totals."""
    if "room_charge_count" not in dashboard:
        return []

    def euro(field: str) -> str:
        value = dashboard.get(field)
        if value is None:
            return "—"
        amount = Decimal(str(value))
        return f"{amount:,.2f}".translate(str.maketrans(",.", ".,")) + " €"

    count = int(dashboard["room_charge_count"])
    lines = [
        f"**Carta / Bancomat**   {euro('card_total')}  ·  **Contanti**   {euro('cash_total')}",
        f"**Addebiti in camera**   {count}  ·  **Importo**   {euro('room_charge_total')}",
    ]
    if dashboard.get("payments_unclassified_total") is not None and Decimal(
        str(dashboard["payments_unclassified_total"])
    ):
        lines.append(f"Altri metodi o importi da verificare · {euro('payments_unclassified_total')}")
    if dashboard.get("room_charge_excluded"):
        lines.append(f"Addebiti esclusi dal conteggio · {int(dashboard['room_charge_excluded'])}")
    if dashboard.get("payment_basis"):
        lines.append(str(dashboard["payment_basis"])[:180])
    lines.append("Gli addebiti sono separati dagli incassi e possono figurare nelle chiusure.")
    return lines
