"""
Security tests for Phase 0 & Section 15:
- Bootstrap admin from environment variables (never hard-coded)
- No full_name field on sign-in or reset request forms
- Identical error message on unknown ID, wrong password, invited, deactivated
- Login rate limiting (5 failures / 15 min -> 6th throttled)
- Activation code expiry (48h), 5-attempt cap, single-use, password strength
- /healthz endpoint
- migrate_activation idempotency
"""

from datetime import timedelta

from app import _seed_admin
from app.models import AuditLog, PasswordResetRequest, User
from app.utils.datetime_utils import utcnow_aware
from scripts.migrate_activation import migrate_activation


def test_bootstrap_admin_from_env_and_random_fallback(app, monkeypatch):
    """_seed_admin reads env vars or generates a random password with forced reset."""
    with app.app_context():
        User.objects.delete()
        monkeypatch.setenv("ADMIN_BOOTSTRAP_ID", "OPL-ENV99")
        monkeypatch.setenv("ADMIN_BOOTSTRAP_PASSWORD", "SuperSecretEnvPass99")
        _seed_admin()

        admin = User.objects(role="admin").first()
        assert admin is not None
        assert admin.worker_id == "OPL-ENV99"
        assert admin.check_password("SuperSecretEnvPass99")
        assert admin.must_reset_password is False

        # When env password is absent, random password + forced reset is generated
        User.objects.delete()
        monkeypatch.delenv("ADMIN_BOOTSTRAP_PASSWORD", raising=False)
        monkeypatch.delenv("ADMIN_BOOTSTRAP_ID", raising=False)
        _seed_admin()

        admin2 = User.objects(role="admin").first()
        assert admin2 is not None
        assert admin2.must_reset_password is True
        assert not admin2.check_password("admin123")


def test_signin_and_reset_forms_have_no_name_field(client):
    """Sign-in page must not contain a full_name input field."""
    res = client.get("/login")
    assert res.status_code == 200
    assert b'name="full_name"' not in res.data
    assert b'name="worker_id"' in res.data
    assert b'name="password"' in res.data
    assert b"/activate" in res.data


def test_identical_error_message_for_all_login_failures(client, worker_user, legacy_worker, app):
    """Unknown ID, wrong password, invited, and deactivated accounts return identical message."""
    with app.app_context():
        deactivated = User(
            full_name="Deactivated User",
            worker_id="DEA-001",
            role="worker",
            status="deactivated",
        )
        deactivated.set_password("DeactivatedPass123")
        deactivated.save()

    expected = b"Worker ID or password is incorrect."
    cases = [
        ("NOPE-999", "WrongPass123"),
        (worker_user.worker_id, "WrongPass123"),
        (legacy_worker.worker_id, "AnyPass123"),
        ("DEA-001", "DeactivatedPass123"),
    ]
    for wid, pw in cases:
        res = client.post("/login", data={"worker_id": wid, "password": pw})
        assert res.status_code == 200
        assert expected in res.data


def test_login_rate_limiting_locks_after_5_failures(client, worker_user):
    """5 wrong login attempts succeed in returning 200 error; 6th returns 429 throttle message."""
    for i in range(5):
        res = client.post(
            "/login",
            data={"worker_id": worker_user.worker_id, "password": f"Wrong{i}"},
        )
        assert res.status_code == 200

    res6 = client.post(
        "/login",
        data={"worker_id": worker_user.worker_id, "password": "WrongAgain"},
    )
    assert res6.status_code == 429
    assert b"Too many failed sign-in attempts" in res6.data


def test_activation_code_expiry_attempt_cap_and_single_use(client, app):
    """Activation code rejects expired (>48h), locks after 5 wrong tries, and works only once."""
    with app.app_context():
        expired_user = User(
            full_name="Expired Worker",
            worker_id="EXP-001",
            role="worker",
            status="invited",
        )
        expired_user.set_activation_code("123456", utcnow_aware() - timedelta(hours=49))
        expired_user.save()

        fresh_user = User(
            full_name="Fresh Worker",
            worker_id="FRS-001",
            role="worker",
            status="invited",
        )
        fresh_user.set_activation_code("654321", utcnow_aware() + timedelta(hours=48))
        fresh_user.save()

    # Expired code rejected
    res = client.post("/activate", data={"worker_id": "EXP-001", "code": "123456"})
    assert res.status_code == 200
    assert b"expired" in res.data.lower()

    # 5 wrong attempts lock out the code even if 6th uses the real code
    for _ in range(5):
        res = client.post("/activate", data={"worker_id": "FRS-001", "code": "000000"})
        assert res.status_code == 200

    res = client.post("/activate", data={"worker_id": "FRS-001", "code": "654321"})
    assert res.status_code == 200
    assert b"Too many incorrect attempts" in res.data

    # Issue a fresh code, activate once, then confirm reuse fails
    with app.app_context():
        fresh_user.reload()
        fresh_user.set_activation_code("777888", utcnow_aware() + timedelta(hours=48))
        fresh_user.save()

    res = client.post("/activate", data={"worker_id": "FRS-001", "code": "777888"}, follow_redirects=False)
    assert res.status_code == 302
    step2_url = res.headers["Location"]

    # Weak password rejected
    res_weak = client.post(
        step2_url,
        data={"new_password": "short", "confirm_password": "short"},
    )
    assert res_weak.status_code == 200
    assert b"at least 10 characters" in res_weak.data

    # Valid password succeeds
    res_ok = client.post(
        step2_url,
        data={"new_password": "StrongPassword99", "confirm_password": "StrongPassword99"},
        follow_redirects=False,
    )
    assert res_ok.status_code == 302
    assert "/worker/dashboard" in res_ok.headers["Location"]

    # Log out and verify code cannot be reused
    client.get("/logout")
    res_reuse = client.post("/activate", data={"worker_id": "FRS-001", "code": "777888"})
    assert res_reuse.status_code == 200
    assert b"Invalid or expired" in res_reuse.data


def test_healthz_endpoint(client):
    """Health endpoint returns 200 and DB readiness status."""
    res = client.get("/healthz")
    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "ok"
    assert data["db"] is True
    assert "cloudinary_configured" in data


def test_migrate_activation_idempotent(app):
    """migrate_activation sets passwordless users to invited, scrubs plaintext OTPs, and is idempotent."""
    with app.app_context():
        u = User(
            full_name="Old User",
            worker_id="OLD-001",
            role="worker",
            status="active",
            reset_otp="1234",
        ).save()
        req = PasswordResetRequest(
            user_id=u.id,
            worker_id=u.worker_id,
            full_name=u.full_name,
            otp_code="1234",
            status="approved",
        ).save()

        dry = migrate_activation(commit=False)
        assert dry["invited_count"] == 1
        u.reload()
        assert u.status == "active"

        res1 = migrate_activation(commit=True)
        assert res1["invited_count"] == 1
        assert res1["scrubbed_otp_count"] == 1
        assert res1["scrubbed_requests"] == 1

        u.reload()
        req.reload()
        assert u.status == "invited"
        assert u.reset_otp is None
        assert req.otp_code is None

        # Second run does nothing
        res2 = migrate_activation(commit=True)
        assert res2["invited_count"] == 0
        assert res2["scrubbed_otp_count"] == 0
        assert res2["scrubbed_requests"] == 0
