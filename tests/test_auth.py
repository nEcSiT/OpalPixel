"""
Tests for authentication and user management workflows.
"""

from flask import url_for
from app.models import User


def test_login_with_valid_password(client, worker_user):
    """Worker with password should log in successfully and redirect to worker dashboard."""
    res = client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]


def test_login_with_wrong_password(client, worker_user):
    """Worker with wrong password should be rejected."""
    res = client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WrongPassword",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Invalid Password" in res.data


def test_login_legacy_user_without_password(client, legacy_worker):
    """Legacy worker without password set can log in with just full_name and worker_id."""
    res = client.post(
        "/login",
        data={
            "full_name": legacy_worker.full_name,
            "worker_id": legacy_worker.worker_id,
            "password": "",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]


def test_login_invalid_worker_id(client, worker_user):
    """Unknown worker ID fails login."""
    res = client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": "NON-EXISTENT",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Invalid Name or Worker ID" in res.data


def test_admin_login_redirects_to_admin_dashboard(client, admin_user):
    """Admin login redirects to /dashboard."""
    res = client.post(
        "/login",
        data={
            "full_name": admin_user.full_name,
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
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )
    res = client.get("/logout", follow_redirects=False)
    assert res.status_code == 302
    assert "/login" in res.headers["Location"]


def test_create_worker_by_admin(client, admin_user):
    """Admin can create a new worker with password."""
    client.post(
        "/login",
        data={
            "full_name": admin_user.full_name,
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
            "password": "HirePass123",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    new_user = User.objects(full_name="New Hire").first()
    assert new_user is not None
    assert new_user.role == "worker"
    assert new_user.check_password("HirePass123") is True
    assert new_user.worker_id.startswith("OPL-")


def test_admin_delete_worker(client, admin_user, worker_user):
    """Admin can delete a worker account."""
    client.post(
        "/login",
        data={
            "full_name": admin_user.full_name,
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
            "full_name": admin_user.full_name,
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


def test_password_reset_request_and_otp_flow(client, admin_user, worker_user):
    """Full workflow: request reset -> admin generates 4-digit OTP -> worker logs in with OTP -> resets password."""
    from app.models import PasswordResetRequest

    # 1. Worker requests password reset from login page
    res = client.post(
        "/request-password-reset",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
        },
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
            "full_name": admin_user.full_name,
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.get("/password-requests")
    assert res.status_code == 200
    assert worker_user.full_name.encode() in res.data

    # 3. Admin generates 4-digit OTP
    res = client.post(f"/generate-otp/{req.id}", follow_redirects=True)
    assert res.status_code == 200
    req.reload()
    assert req.status == "approved"
    assert req.otp_code is not None
    assert len(req.otp_code) == 4
    assert req.otp_code.isdigit()

    worker_user.reload()
    assert worker_user.reset_otp == req.otp_code
    assert worker_user.must_reset_password is True

    # 4. Admin logs out
    client.get("/logout")

    # 5. Worker signs in using the 4-digit OTP
    res = client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": req.otp_code,
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/reset-password" in res.headers["Location"]

    # Verify OTP is immediately cleared so it can never be used again
    worker_user.reload()
    assert worker_user.reset_otp is None

    # 6. Worker is on reset password screen and cannot browse elsewhere until reset
    res = client.get("/worker/dashboard", follow_redirects=False)
    assert res.status_code == 302
    assert "/reset-password" in res.headers["Location"]

    # 7. Worker sets new password
    res = client.post(
        "/reset-password",
        data={
            "new_password": "BrandNewPassword123",
            "confirm_password": "BrandNewPassword123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]

    worker_user.reload()
    assert worker_user.must_reset_password is False
    assert worker_user.check_password("BrandNewPassword123") is True

    # 8. Worker logs out and logs back in with the brand new password
    client.get("/logout")
    res = client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "BrandNewPassword123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/worker/dashboard" in res.headers["Location"]


def test_admin_direct_user_otp_generation(client, admin_user, worker_user):
    """Admin can directly generate a 4-digit code for a worker from user management."""
    client.post(
        "/login",
        data={
            "full_name": admin_user.full_name,
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.post(f"/generate-user-otp/{worker_user.id}", follow_redirects=True)
    assert res.status_code == 200

    worker_user.reload()
    assert worker_user.reset_otp is not None
    assert len(worker_user.reset_otp) == 4
    assert worker_user.must_reset_password is True

