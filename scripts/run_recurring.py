"""
CLI / Render cron runner for due recurring invoice schedules.

Usage:
    python scripts/run_recurring.py
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.services.recurring_service import run_due_schedules


def main():
    app = create_app()
    with app.app_context():
        created = run_due_schedules()
        print(f"[run_recurring] Generated {len(created)} invoice(s).")


if __name__ == "__main__":
    main()
