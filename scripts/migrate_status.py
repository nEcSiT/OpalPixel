"""
Idempotent migration script: map legacy invoice statuses ('Pending' -> 'sent',
'Paid' -> 'paid') and sync paid_minor from receipts.

Usage:
    python scripts/migrate_status.py --dry-run
    python scripts/migrate_status.py --commit
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import Invoice, Receipt
from app.utils.money import to_minor


def migrate_statuses(*, commit: bool = False) -> dict:
    """Map legacy Pending/Paid statuses to canonical lowercase statuses."""
    pending_to_sent = 0
    paid_updated = 0

    for inv in Invoice.objects():
        status_raw = inv.status or ""
        if status_raw == "Pending":
            pending_to_sent += 1
            if commit:
                inv.status = "sent"
                if not inv.sent_at:
                    inv.sent_at = inv.issue_date or inv.date_created
                inv.save()
        elif status_raw == "Paid":
            paid_updated += 1
            if commit:
                inv.status = "paid"
                receipt_sum = sum(
                    int(r.amount_minor if r.amount_minor else to_minor(r.amount_paid))
                    for r in Receipt.objects(invoice_id=inv.id)
                )
                inv.paid_minor = receipt_sum or inv.total_minor or to_minor(inv.amount)
                inv.save()

    return {
        "pending_to_sent": pending_to_sent,
        "paid_updated": paid_updated,
        "committed": commit,
    }


def main():
    parser = argparse.ArgumentParser(description="Migrate legacy invoice statuses.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Preview changes without saving.")
    group.add_argument("--commit", action="store_true", help="Apply changes to MongoDB.")
    args = parser.parse_args()

    commit = bool(args.commit)
    app = create_app()
    with app.app_context():
        summary = migrate_statuses(commit=commit)
        mode = "COMMIT" if commit else "DRY-RUN"
        print(f"[{mode}] migrate_status summary: {summary}")


if __name__ == "__main__":
    main()
