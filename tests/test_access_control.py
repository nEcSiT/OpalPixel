"""
Tests for role-based access control (Admin vs Worker vs Unauthenticated).
"""


def test_unauthenticated_redirected_to_login(client):
    """Unauthenticated users must be redirected to /login for all protected routes."""
    protected_urls = [
        "/dashboard",
        "/invoices",
        "/team",
        "/user-management",
        "/reports",
        "/settings",
        "/worker/dashboard",
        "/worker/invoices",
        "/worker/receipts",
        "/create-invoice",
    ]
    for url in protected_urls:
        res = client.get(url, follow_redirects=False)
        assert res.status_code == 302, f"Expected 302 redirect for {url}, got {res.status_code}"
        assert "/login" in res.headers["Location"], f"Expected redirect to /login for {url}"


def test_worker_denied_admin_routes(client, worker_user):
    """Worker users should be redirected to /worker/dashboard when attempting to access admin routes."""
    client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )

    admin_urls = [
        "/dashboard",
        "/user-management",
        "/reports",
        "/settings",
        "/team",
    ]
    for url in admin_urls:
        res = client.get(url, follow_redirects=False)
        assert res.status_code == 302, f"Expected redirect for worker accessing {url}"
        assert "/worker/dashboard" in res.headers["Location"]


def test_admin_access_allowed(client, admin_user):
    """Admin user can access admin dashboard and user management without redirection."""
    client.post(
        "/login",
        data={
            "full_name": admin_user.full_name,
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )

    res = client.get("/dashboard")
    assert res.status_code == 200

    res = client.get("/user-management")
    assert res.status_code == 200
