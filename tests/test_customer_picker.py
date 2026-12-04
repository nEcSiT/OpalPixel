"""
Tests for the HTMX Customer Picker search endpoint (/customers/search).
"""

from app.services import customer_service


def _login(client, user, password):
    return client.post(
        "/login",
        data={"worker_id": user.worker_id, "password": password},
    )


def test_customer_picker_search_excludes_archived_and_respects_limit(client, admin_user):
    with client.application.app_context():
        for i in range(10):
            customer_service.create_customer(
                {"display_name": f"Ama Studio {i}", "phone": f"02400000{i:02d}"},
                admin_user,
            )
        archived = customer_service.create_customer(
            {"display_name": "Ama Archived", "phone": "0249999999"},
            admin_user,
        )
        customer_service.archive_customer(archived, admin_user)

    _login(client, admin_user, "AdminPass123")
    res = client.get("/customers/search?q=Ama&limit=5")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "Ama Archived" not in html
    assert html.count("data-customer-id=") == 5
    assert 'Create "Ama" as new customer' in html


def test_customer_picker_escapes_regex_characters(client, worker_user):
    with client.application.app_context():
        customer_service.create_customer(
            {"display_name": "A+ Design (GH)", "phone": "0241112222"},
            worker_user,
        )
        customer_service.create_customer(
            {"display_name": "Other Studio", "phone": "0243334444"},
            worker_user,
        )

    _login(client, worker_user, "WorkerPass123")
    res = client.get("/customers/search?q=A%2B%20Design%20(GH)")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "A+ Design (GH)" in html
    assert "Other Studio" not in html
