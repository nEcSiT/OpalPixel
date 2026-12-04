"""
Idempotent migration script: mark legacy passwordless users as `invited`
and clear legacy plaintext reset_otp fields.

Usage:
    python scripts/migrate_activation.py --dry-run
    python scripts/migrate_activation.py --commit
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import PasswordResetRequest, User


def migrate_activation(*, commit: bool = False) -> dict:
    """Set users without password_hash to status='invited' and scrub plaintext OTPs."""
    invited_count = 0
    activated_count = 0
    scrubbed_otp_count = 0

    for user in User.objects():
        changed = False
        if not user.password_hash:
            if user.status != "invited":
                invited_count += 1
                user.status = "invited"
                changed = True
        else:
            if not user.status:
                activated_count += 1
                user.status = "active"
                changed = True

        if user.reset_otp:
            scrubbed_otp_count += 1
            user.reset_otp = None
            changed = True

        if changed and commit:
            user.save()

    scrubbed_requests = 0
    for req in PasswordResetRequest.objects(otp_code__ne=None):
        scrubbed_requests += 1
        if commit:
            req.otp_code = None
            req.save()

    return {
        "invited_count": invited_count,
        "activated_count": activated_count,
        "scrubbed_otp_count": scrubbed_otp_count,
        "scrubbed_requests": scrubbed_requests,
        "committed": commit,
    }


def main():
    parser = argparse.ArgumentParser(description="Migrate legacy user activation status.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Preview changes without saving.")
    group.add_argument("--commit", action="store_true", help="Apply changes to the database.")
    args = parser.parse_args()

    commit = bool(args.commit)
    app = create_app()
    with app.app_context():
        summary = migrate_activation(commit=commit)
        mode = "COMMIT" if commit else "DRY-RUN"
        print(f"[{mode}] migrate_activation summary: {summary}")


if __name__ == "__main__":
    main()
