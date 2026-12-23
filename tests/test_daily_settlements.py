"""Offline formatting contract for the overnight bot. No Discord client is loaded."""

import runpy
from pathlib import Path


def test_daily_report_uses_aggregate_fields_without_personal_data() -> None:
    path = Path(__file__).resolve().parents[1] / "deploy" / "discord" / "settlement_report.py"
    formatter = runpy.run_path(str(path))["payment_lines"]
    assert not formatter({})
    lines = formatter({
        "room_charge_count": 2, "room_charge_total": "7.13", "cash_total": "1010.10",
        "card_total": None, "notes": "Synthetic guest", "room_number": "X-999",
        "payments_unclassified_total": "2.50",
    })
    message = "\n".join(lines)
    assert "1.010,10 €" in message and "7,13 €" in message and "2,50 €" in message
    assert "—" in message and "Synthetic guest" not in message and "X-999" not in message
    assert len(message) < 700
