"""
Idempotent migration script: extract Customer records from legacy invoices,
link invoice.customer_id, and freeze invoice.customer_snapshot from original client_*.

Usage:
    python scripts/migrate_customers.py --dry-run
    python scripts/migrate_customers.py --commit
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.services.customer_service import migrate_customers_from_invoices


def main():
    parser = argparse.ArgumentParser(description="Build Customer records from legacy invoices.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Preview changes without saving.")
    group.add_argument("--commit", action="store_true", help="Apply changes to MongoDB.")
    parser.add_argument("--report", default="migration_report.csv", help="CSV path for ambiguous groups.")
    args = parser.parse_args()

    commit = bool(args.commit)
    app = create_app()
    with app.app_context():
        summary = migrate_customers_from_invoices(commit=commit, report_path=args.report)
        mode = "COMMIT" if commit else "DRY-RUN"
        print(f"[{mode}] migrate_customers summary: {summary}")


if __name__ == "__main__":
    main()
