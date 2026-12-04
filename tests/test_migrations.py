"""
Idempotency tests for all migration scripts on mongomock fixtures.
"""

from app.models import Invoice, InvoiceItem, Receipt
from scripts.migrate_money import migrate_money
from scripts.migrate_status import migrate_statuses


def test_migrate_money_and_status_idempotent(app, worker_user):
    with app.app_context():
        inv = Invoice(
            invoice_number="OPL-0050-26",
            client_name="Legacy Money",
            user_id=worker_user.id,
            status="Paid",
            amount=1100.0,
            tax_rate=10.0,
            tax_amount=100.0,
            items=[
                InvoiceItem(description="Banner", quantity=2, unit_price=500.0, total=1000.0),
            ],
        )
        # Force legacy state before clean() backfills minor units
        inv.total_minor = 0
        inv.subtotal_minor = 0
        inv.tax_rate_bp = 0
        inv.tax_amount_minor = 0
        inv.paid_minor = 0
        inv.items[0].unit_price_minor = 0
        inv.items[0].line_total_minor = 0
        inv.save(validate=False)

        rec = Receipt(
            invoice_id=inv.id,
            receipt_number="REC-0050-26",
            amount_paid=1100.0,
        )
        rec.amount_minor = 0
        rec.save(validate=False)

        inv_pending = Invoice(
            invoice_number="OPL-0051-26",
            client_name="Legacy Pending",
            user_id=worker_user.id,
            status="Pending",
            amount=250.0,
        ).save()

        # Dry-run makes no changes
        dry_m = migrate_money(commit=False)
        assert dry_m["committed"] is False
        inv.reload()
        assert inv.total_minor == 0

        # Commit money migration
        res_m1 = migrate_money(commit=True)
        assert res_m1["invoices_updated"] >= 1
        assert res_m1["receipts_updated"] >= 1
        inv.reload()
        rec.reload()
        assert inv.total_minor == 110000
        assert inv.tax_amount_minor == 10000
        assert inv.subtotal_minor == 100000
        assert inv.paid_minor == 110000
        assert rec.amount_minor == 110000

        # Re-running money migration changes nothing
        res_m2 = migrate_money(commit=True)
        assert res_m2["invoices_updated"] == 0
        assert res_m2["receipts_updated"] == 0

        # Status migration
        dry_s = migrate_statuses(commit=False)
        assert dry_s["pending_to_sent"] == 1
        assert dry_s["paid_updated"] == 1
        inv_pending.reload()
        assert inv_pending.status == "Pending"

        res_s1 = migrate_statuses(commit=True)
        assert res_s1["pending_to_sent"] == 1
        assert res_s1["paid_updated"] == 1
        inv.reload()
        inv_pending.reload()
        assert inv.status == "paid"
        assert inv_pending.status == "sent"

        # Re-running status migration changes nothing
        res_s2 = migrate_statuses(commit=True)
        assert res_s2["pending_to_sent"] == 0
        assert res_s2["paid_updated"] == 0
