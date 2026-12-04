"""
Tests for RESTful API v1 endpoints.
"""

from app.models import Invoice


def test_api_login_success(client, worker_user):
    """API login returns a valid Bearer token for correct credentials."""
    res = client.post(
        "/api/v1/auth/login",
        json={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )
    assert res.status_code == 200
    data = res.get_json()
    assert "token" in data
    assert data["user"]["worker_id"] == worker_user.worker_id


def test_api_login_wrong_password(client, worker_user):
    """API login fails when password does not match."""
    res = client.post(
        "/api/v1/auth/login",
        json={
            "worker_id": worker_user.worker_id,
            "password": "WrongPassword",
        },
    )
    assert res.status_code == 401
    assert "Worker ID or password is incorrect" in res.get_json()["error"]


def test_api_auth_me(client, worker_user):
    """Authenticated API user can retrieve profile via /auth/me."""
    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )
    token = login_res.get_json()["token"]

    res = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    assert res.get_json()["worker_id"] == worker_user.worker_id


def test_api_create_and_pay_invoice(client, worker_user):
    """Worker can create invoice and pay it via API."""
    login_res = client.post(
        "/api/v1/auth/login",
        json={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )
    token = login_res.get_json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Create invoice
    res = client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "client_name": "API Client Ltd",
            "client_email": "client@api.com",
            "items": [
                {"description": "Consulting", "quantity": 5, "unit_price": 200.0}
            ],
            "tax_rate": 0,
            "discount_amount": 0,
        },
    )
    assert res.status_code == 201
    inv_data = res.get_json()
    assert inv_data["amount"] == 1000.0
    inv_id = inv_data["id"]

    # Pay invoice
    pay_res = client.post(
        f"/api/v1/invoices/{inv_id}/pay",
        headers=headers,
    )
    assert pay_res.status_code == 200
    assert pay_res.get_json()["invoice"]["status"] == "paid"
    assert pay_res.get_json()["invoice"]["amount_minor"] == 100000
    assert "receipt" in pay_res.get_json()
