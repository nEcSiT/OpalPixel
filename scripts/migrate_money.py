"""
Idempotent migration script: populate integer minor-unit money fields on
existing Invoice, InvoiceItem, and Receipt documents from legacy float fields.

Usage:
    python scripts/migrate_money.py --dry-run
    python scripts/migrate_money.py --commit
"""

import argparse
import os
import sys
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import Invoice, Receipt
from app.utils.money import to_minor


def migrate_money(*, commit: bool = False) -> dict:
    """Convert legacy float money values to integer minor units idempotently."""
    invoices_updated = 0
    receipts_updated = 0

    for inv in Invoice.objects():
        changed = False
        for item in inv.items or []:
            if (not item.unit_price_minor) and item.unit_price:
                item.unit_price_minor = to_minor(item.unit_price)
                changed = True
            expected_line = int(
                (Decimal(str(item.quantity or 1)) * Decimal(item.unit_price_minor or 0)).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            )
            if item.line_total_minor != expected_line and expected_line > 0:
                item.line_total_minor = expected_line
                changed = True

        if (not inv.total_minor) and inv.amount:
            inv.total_minor = to_minor(inv.amount)
            changed = True
        if (not inv.tax_rate_bp) and inv.tax_rate:
            inv.tax_rate_bp = max(0, int(round(float(inv.tax_rate) * 100)))
            changed = True
        if (not inv.tax_amount_minor) and inv.tax_amount:
            inv.tax_amount_minor = to_minor(inv.tax_amount)
            changed = True
        if not inv.subtotal_minor:
            if inv.items:
                inv.subtotal_minor = sum(i.line_total_minor for i in inv.items)
            elif inv.total_minor:
                inv.subtotal_minor = max(0, inv.total_minor - (inv.tax_amount_minor or 0))
            if inv.subtotal_minor:
                changed = True
        if (inv.status or "").lower() == "paid" and not inv.paid_minor and inv.total_minor:
            inv.paid_minor = inv.total_minor
            changed = True

        if changed:
            invoices_updated += 1
            if commit:
                inv.save()

    for rec in Receipt.objects():
        if (not rec.amount_minor) and rec.amount_paid:
            receipts_updated += 1
            if commit:
                rec.amount_minor = to_minor(rec.amount_paid)
                rec.save()

    return {
        "invoices_updated": invoices_updated,
        "receipts_updated": receipts_updated,
        "committed": commit,
    }


def main():
    parser = argparse.ArgumentParser(description="Migrate float money fields to integer minor units.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Preview changes without saving.")
    group.add_argument("--commit", action="store_true", help="Apply changes to MongoDB.")
    args = parser.parse_args()

    commit = bool(args.commit)
    app = create_app()
    with app.app_context():
        summary = migrate_money(commit=commit)
        mode = "COMMIT" if commit else "DRY-RUN"
        print(f"[{mode}] migrate_money summary: {summary}")


if __name__ == "__main__":
    main()
