"""
Tests for authentication and user management workflows.
"""

from datetime import timedelta
import re
from app.models import AuditLog, PasswordResetRequest, User
from app.utils.datetime_utils import ensure_aware, utcnow_aware


def test_login_with_valid_password(client, worker_user):
    """Worker with active account and password signs in with Worker ID + password only."""
    res = client.post(
        "/login",
        data={
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]


def test_login_with_wrong_password(client, worker_user):
    """Worker with wrong password is rejected with generic error."""
    res = client.post(
        "/login",
        data={
            "worker_id": worker_user.worker_id,
            "password": "WrongPassword",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Worker ID or password is incorrect." in res.data


def test_login_invited_user_cannot_sign_in(client, legacy_worker):
    """Invited / passwordless account cannot log in or self-set a password."""
    for pw in ("", "AnyPassword123"):
        res = client.post(
            "/login",
            data={
                "worker_id": legacy_worker.worker_id,
                "password": pw,
            },
            follow_redirects=True,
        )
        assert res.status_code == 200
        assert b"Worker ID or password is incorrect." in res.data

    legacy_worker.reload()
    assert legacy_worker.password_hash is None
    assert legacy_worker.status == "invited"


def test_login_invalid_worker_id(client, worker_user):
    """Unknown worker ID returns the exact same generic error message."""
    res = client.post(
        "/login",
        data={
            "worker_id": "NON-EXISTENT",
            "password": "SomePassword123",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Worker ID or password is incorrect." in res.data


def test_admin_login_redirects_to_admin_dashboard(client, admin_user):
    """Admin login redirects to /dashboard."""
    res = client.post(
        "/login",
        data={
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/dashboard" in res.headers["Location"]


def test_logout(client, worker_user):
    """Logging out ends the session."""
    client.post(
        "/login",
        data={
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )
    res = client.get("/logout", follow_redirects=False)
    assert res.status_code == 302
    assert "/login" in res.headers["Location"]


def test_create_worker_by_admin_invites_with_code(client, admin_user):
    """Admin inviting a new worker creates an invited user with a hashed 6-digit code."""
    client.post(
        "/login",
        data={
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.post(
        "/create-worker",
        data={
            "full_name": "New Hire",
            "position": "Junior Designer",
            "location": "Kumasi",
            "nationality": "Ghanaian",
            "role": "worker",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    new_user = User.objects(full_name="New Hire").first()
    assert new_user is not None
    assert new_user.role == "worker"
    assert new_user.status == "invited"
    assert new_user.password_hash is None
    assert new_user.activation_code_hash is not None
    assert new_user.worker_id.startswith("OPL-")

    # Extract 6-digit code shown once to admin and verify activation works
    match = re.search(r"One-time activation code:\s*(\d{6})", res.data.decode("utf-8"))
    assert match is not None
    code = match.group(1)
    assert new_user.check_activation_code(code)


def test_admin_delete_worker(client, admin_user, worker_user):
    """Admin can delete a worker account."""
    client.post(
        "/login",
        data={
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.post(
        f"/delete-user/{worker_user.id}",
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert User.objects(id=worker_user.id).first() is None


def test_admin_cannot_delete_self(client, admin_user):
    """Admin cannot delete their own account."""
    client.post(
        "/login",
        data={
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.post(
        f"/delete-user/{admin_user.id}",
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert User.objects(id=admin_user.id).first() is not None


def test_password_reset_request_and_activation_flow(client, admin_user, worker_user):
    """Worker requests reset (Worker ID only) -> admin issues 6-digit code -> worker activates and sets password."""
    # 1. Worker requests password reset with Worker ID only
    res = client.post(
        "/request-password-reset",
        data={"worker_id": worker_user.worker_id},
        follow_redirects=True,
    )
    assert res.status_code == 200
    req = PasswordResetRequest.objects(user_id=worker_user.id, status="pending").first()
    assert req is not None
    assert req.worker_id == worker_user.worker_id

    # 2. Admin logs in and views requests
    client.post(
        "/login",
        data={
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.get("/password-requests")
    assert res.status_code == 200
    assert worker_user.full_name.encode() in res.data

    # 3. Admin issues 6-digit code
    res = client.post(f"/generate-otp/{req.id}", follow_redirects=True)
    assert res.status_code == 200
    req.reload()
    assert req.status == "approved"
    assert req.otp_code is None  # Plaintext never persisted

    match = re.search(r"One-Time Code for [^:]+:\s*(\d{6})", res.data.decode("utf-8"))
    assert match is not None
    code = match.group(1)

    worker_user.reload()
    assert worker_user.activation_code_hash is not None
    assert worker_user.check_activation_code(code)

    # 4. Admin logs out
    client.get("/logout")

    # 5. Worker activates step 1
    res = client.post(
        "/activate",
        data={"worker_id": worker_user.worker_id, "code": code},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/activate/password" in res.headers["Location"]

    # 6. Worker sets new compliant password on step 2
    res = client.post(
        res.headers["Location"],
        data={
            "new_password": "BrandNewPassword123",
            "confirm_password": "BrandNewPassword123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]

    # Code fields cleared and reset request removed from admin end
    worker_user.reload()
    assert worker_user.activation_code_hash is None
    assert worker_user.activation_expires_at is None
    assert worker_user.must_reset_password is False
    assert worker_user.status == "active"
    assert worker_user.check_password("BrandNewPassword123") is True
    assert PasswordResetRequest.objects(user_id=worker_user.id).count() == 0

    # AuditLog written without the secret code
    log_entry = AuditLog.objects(entity_id=worker_user.id, action="user.activated").first()
    assert log_entry is not None
    assert code not in log_entry.summary

    # 7. Worker logs out and signs in with new password
    client.get("/logout")
    res = client.post(
        "/login",
        data={
            "worker_id": worker_user.worker_id,
            "password": "BrandNewPassword123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]


def test_admin_direct_user_otp_generation(client, admin_user, worker_user):
    """Admin can directly issue a hashed 6-digit code for a worker from user management."""
    client.post(
        "/login",
        data={
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.post(f"/generate-user-otp/{worker_user.id}", follow_redirects=True)
    assert res.status_code == 200

    worker_user.reload()
    assert worker_user.activation_code_hash is not None
    assert worker_user.reset_otp is None
    assert worker_user.must_reset_password is True
    assert worker_user.activation_code_kind == "reset"
    assert b"5 minutes" in res.data

    now = utcnow_aware()
    exp = ensure_aware(worker_user.activation_expires_at)
    assert exp is not None
    remaining = exp - now
    assert timedelta(minutes=4) <= remaining <= timedelta(minutes=5, seconds=5)


def test_reset_code_expires_in_5_minutes_and_allows_re_request(client, admin_user, worker_user):
    """Unused reset codes expire after 5 minutes and allow filing a fresh reset request."""
    client.post(
        "/login",
        data={"worker_id": admin_user.worker_id, "password": "AdminPass123"},
    )
    res = client.post(f"/generate-user-otp/{worker_user.id}", follow_redirects=True)
    match = re.search(r"One-Time Code for [^:]+:\s*(\d{6})", res.data.decode("utf-8"))
    assert match is not None
    code = match.group(1)

    # Simulate 5 minutes + 1 second passing before worker uses the code
    worker_user.reload()
    worker_user.activation_expires_at = utcnow_aware() - timedelta(seconds=1)
    worker_user.save()

    client.get("/logout")
    res_expired = client.post(
        "/activate",
        data={"worker_id": worker_user.worker_id, "code": code},
        follow_redirects=True,
    )
    assert res_expired.status_code == 200
    assert b"expired" in res_expired.data.lower()

    # Worker can request a fresh reset even if the stale approved request existed
    worker_user.reload()
    assert worker_user.activation_code_hash is None
    assert PasswordResetRequest.objects(user_id=worker_user.id, status="approved").count() == 0

    client.post("/request-password-reset", data={"worker_id": worker_user.worker_id})
    new_req = PasswordResetRequest.objects(user_id=worker_user.id, status="pending").first()
    assert new_req is not None


def test_request_password_reset_replaces_stale_approved_request(client, admin_user, worker_user):
    """Submitting forgot-password after an unredeemed code expires creates a fresh pending request."""
    client.post(
        "/login",
        data={"worker_id": admin_user.worker_id, "password": "AdminPass123"},
    )
    client.post(f"/generate-user-otp/{worker_user.id}", follow_redirects=True)
    client.get("/logout")

    # Expire the code without hitting /activate or /team cleanup
    worker_user.reload()
    worker_user.activation_expires_at = utcnow_aware() - timedelta(seconds=10)
    worker_user.save()
    assert PasswordResetRequest.objects(user_id=worker_user.id, status="approved").count() == 1

    res = client.post(
        "/request-password-reset",
        data={"worker_id": worker_user.worker_id},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert PasswordResetRequest.objects(user_id=worker_user.id, status="approved").count() == 0
    assert PasswordResetRequest.objects(user_id=worker_user.id, status="pending").count() == 1


def test_reset_code_whitespace_and_step2_grace_window(client, admin_user, worker_user):
    """Pasted spaces in Worker ID/code work, and Step 2 succeeds even if 5-min window elapses mid-typing."""
    client.post(
        "/login",
        data={"worker_id": admin_user.worker_id, "password": "AdminPass123"},
    )
    res = client.post(f"/generate-user-otp/{worker_user.id}", follow_redirects=True)
    match = re.search(r"One-Time Code for [^:]+:\s*(\d{6})", res.data.decode("utf-8"))
    assert match is not None
    code = match.group(1)

    # Enter code right before 5-min expiry with spaces and lowercase worker_id
    worker_user.reload()
    worker_user.activation_expires_at = utcnow_aware() + timedelta(seconds=15)
    worker_user.save()

    client.get("/logout")
    spaced_code = f" {code[:3]} {code[3:]} "
    res_step1 = client.post(
        "/activate",
        data={"worker_id": f" {worker_user.worker_id.lower()} ", "code": spaced_code},
        follow_redirects=False,
    )
    assert res_step1.status_code == 302
    step2_url = res_step1.headers["Location"]
    assert "/activate/password" in step2_url

    # Simulate 5-min entry window elapsing while worker is typing their new password
    worker_user.reload()
    worker_user.activation_expires_at = utcnow_aware() - timedelta(seconds=5)
    worker_user.save()

    res_step2 = client.post(
        step2_url,
        data={
            "new_password": "ResetSuccessPassword9",
            "confirm_password": "ResetSuccessPassword9",
        },
        follow_redirects=False,
    )
    assert res_step2.status_code == 302
    assert "/worker/dashboard" in res_step2.headers["Location"]

    worker_user.reload()
    assert worker_user.check_password("ResetSuccessPassword9") is True
    assert worker_user.activation_code_hash is None
    assert worker_user.activation_verified_until is None
