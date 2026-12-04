"""
Tests for atomic Counter-based invoice, receipt, and customer numbering.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.services.numbering import (
    next_customer_number,
    next_invoice_number,
    next_receipt_number,
)


def test_invoice_number_uses_issue_date_year(app):
    """Invoice number year suffix comes from issue_date, not due_date."""
    with app.app_context():
        dec_2026 = datetime(2026, 12, 28, tzinfo=timezone.utc)
        num = next_invoice_number(issue_date=dec_2026)
        assert num == "OPL-0001-26"

        jan_2027 = datetime(2027, 1, 5, tzinfo=timezone.utc)
        num_27 = next_invoice_number(issue_date=jan_2027)
        assert num_27 == "OPL-0001-27"


def test_receipt_and_customer_numbering(app):
    with app.app_context():
        dt = datetime(2026, 5, 1, tzinfo=timezone.utc)
        assert next_receipt_number(dt) == "REC-0001-26"
        assert next_receipt_number(dt) == "REC-0002-26"
        assert next_customer_number() == "CUS-0001"
        assert next_customer_number() == "CUS-0002"


def test_concurrent_invoice_number_generation_never_duplicates(app):
    """Concurrent calls to next_invoice_number produce strictly unique sequential numbers."""
    dt = datetime(2026, 6, 1, tzinfo=timezone.utc)

    def _gen(_):
        with app.app_context():
            return next_invoice_number(issue_date=dt)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_gen, range(20)))

    assert len(results) == 20
    assert len(set(results)) == 20
