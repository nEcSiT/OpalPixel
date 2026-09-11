"""
Tests to verify CSRF protection on forms and exemption on REST APIs.
"""


def test_csrf_protection_blocks_post_without_token(app, client):
    """Web POST requests without CSRF token should return 400 Bad Request when CSRF is enabled."""
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        res = client.post(
            "/login",
            data={"full_name": "Someone", "worker_id": "OPL-001"},
        )
        assert res.status_code == 400
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


def test_api_is_csrf_exempt(app, client, worker_user):
    """API endpoints remain accessible without CSRF tokens even when CSRF is enabled."""
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        res = client.post(
            "/api/v1/auth/login",
            json={
                "full_name": worker_user.full_name,
                "worker_id": worker_user.worker_id,
                "password": "WorkerPass123",
            },
        )
        assert res.status_code == 200
        assert "token" in res.get_json()
    finally:
        app.config["WTF_CSRF_ENABLED"] = False
