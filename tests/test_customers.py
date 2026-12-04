"""
Tests for CRM Customer CRUD, validation, duplicate detection, normalization,
archive/restore, merge, permissions, CSV import/export, and API.
"""

import io
import json

from app.models import Customer, Invoice
from app.models.customer import normalize_phone
from app.services import customer_service


def _login(client, user, password):
    client.get("/logout")
    return client.post(
        "/login",
        data={"worker_id": user.worker_id, "password": password},
    )


def test_phone_normalization():
    assert normalize_phone("024 123 4567") == "+233241234567"
    assert normalize_phone("050-000-1111") == "+233500001111"
    assert normalize_phone("233241234567") == "+233241234567"
    assert normalize_phone("+233 24 123 4567") == "+233241234567"
    assert normalize_phone("  ") is None


def test_create_customer_and_validation(client, worker_user):
    _login(client, worker_user, "WorkerPass123")

    # Missing phone and email rejected
    res_bad = client.post(
        "/customers/new?format=json",
        data={"display_name": "No Contact Co"},
    )
    assert res_bad.status_code == 400

    # Valid customer created
    res_ok = client.post(
        "/customers/new?format=json",
        data={
            "display_name": "Ama Bakery",
            "phone": "024 123 4567",
            "email": "ama@bakery.com",
            "tags": "retail, referral",
        },
    )
    assert res_ok.status_code == 201
    payload = res_ok.get_json()
    assert payload["customer_number"].startswith("CUS-")
    assert payload["display_name"] == "Ama Bakery"

    cust = Customer.objects(id=payload["id"]).first()
    assert cust is not None
    assert cust.phone_e164 == "+233241234567"
    assert cust.tags == ["referral", "retail"]


def test_duplicate_detection_order(app, admin_user):
    with app.app_context():
        c1 = customer_service.create_customer(
            {"display_name": "Ama Bakery", "email": "ama@bakery.com", "phone": "0241234567"},
            admin_user,
        )
        # Same email
        dups_email = customer_service.find_duplicates(display_name="Other", email="AMA@BAKERY.COM")
        assert len(dups_email) == 1
        assert dups_email[0]["reason"] == "same email"
        assert dups_email[0]["customer"].id == c1.id

        # Same phone (normalized)
        dups_phone = customer_service.find_duplicates(display_name="Other", phone="+233 24 123 4567")
        assert len(dups_phone) == 1
        assert dups_phone[0]["reason"] == "same phone"

        # Same normalized name
        dups_name = customer_service.find_duplicates(display_name="  ama   bakery! ")
        assert len(dups_name) == 1
        assert dups_name[0]["reason"] == "same name"


def test_worker_vs_admin_permissions(client, worker_user, admin_user):
    with client.application.app_context():
        c1 = customer_service.create_customer(
            {"display_name": "Kofi Agency", "phone": "0500001111"},
            admin_user,
        )
        c2 = customer_service.create_customer(
            {"display_name": "Kofi Agency Duplicate", "phone": "0500002222"},
            admin_user,
        )

    _login(client, worker_user, "WorkerPass123")

    # Worker can list, view, edit, add note
    assert client.get("/customers").status_code == 200
    assert client.get(f"/customers/{c1.id}").status_code == 200
    assert client.post(f"/customers/{c1.id}/notes", data={"text": "Prefers WhatsApp"}).status_code == 302
    c1.reload()
    assert len(c1.notes) == 1

    # Worker CANNOT archive, restore, merge, import, or export (403)
    assert client.post(f"/customers/{c1.id}/archive").status_code == 403
    assert client.post(f"/customers/{c1.id}/restore").status_code == 403
    assert client.get("/customers/merge").status_code == 403
    assert client.post("/customers/merge", data={"keep_id": str(c1.id), "drop_id": str(c2.id)}).status_code == 403
    assert client.get("/customers/import").status_code == 403
    res_exp = client.get("/export/customers")
    assert res_exp.status_code == 302
    assert "/worker/dashboard" in res_exp.headers["Location"]

    # Admin CAN archive & restore & export
    _login(client, admin_user, "AdminPass123")
    assert client.post(f"/customers/{c1.id}/archive").status_code == 302
    c1.reload()
    assert c1.status == "archived"

    assert client.post(f"/customers/{c1.id}/restore").status_code == 302
    c1.reload()
    assert c1.status == "active"

    exp = client.get("/export/customers")
    assert exp.status_code == 200
    assert b"Kofi Agency" in exp.data


def test_merge_customers_keeps_snapshots_intact(client, admin_user):
    with client.application.app_context():
        keep = customer_service.create_customer(
            {"display_name": "Ama Bakery", "phone": "0241111111", "tags": "retail"},
            admin_user,
        )
        drop = customer_service.create_customer(
            {"display_name": "Ama Bakery Ltd", "email": "ama@bakery.com", "phone": "0242222222", "tags": "vip"},
            admin_user,
        )
        inv = Invoice(
            invoice_number="OPL-0001-26",
            client_name="Ama Bakery Ltd",
            amount=500.0,
            status="Pending",
            user_id=admin_user.id,
        )
        inv.snapshot_from_customer(drop)
        inv.save()

    _login(client, admin_user, "AdminPass123")
    res = client.post(
        "/customers/merge",
        data={
            "keep_id": str(keep.id),
            "drop_id": str(drop.id),
            "choice_display_name": "keep",
            "choice_email": "drop",
            "choice_phone": "keep",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    keep.reload()
    drop.reload()
    inv.reload()

    assert drop.status == "archived"
    assert drop.merged_into.id == keep.id
    assert keep.email == "ama@bakery.com"
    assert set(keep.tags) == {"retail", "vip"}
    # Invoice moved to surviving customer, but frozen snapshot NOT rewritten!
    assert inv.customer_id == keep.id
    assert inv.bill_to["name"] == "Ama Bakery Ltd"


def test_csv_import_preview_and_commit(client, admin_user):
    _login(client, admin_user, "AdminPass123")
    csv_bytes = b"name,email,phone,address\nAlpha Co,alpha@co.com,0240000001,Accra\nBroken Row,,\n"
    res = client.post(
        "/customers/import",
        data={"action": "preview", "csv_file": (io.BytesIO(csv_bytes), "clients.csv")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 200
    assert b"Alpha Co" in res.data
    assert b"Missing email and phone" in res.data

    rows_json = json.dumps([
        {"display_name": "Alpha Co", "company_name": "", "email": "alpha@co.com", "phone": "0240000001", "address_line": "Accra", "tin": "", "tags": "", "error": None},
        {"display_name": "Broken Row", "company_name": "", "email": "", "phone": "", "address_line": "", "tin": "", "tags": "", "error": "Missing email and phone"},
    ])
    res_commit = client.post(
        "/customers/import",
        data={"action": "commit", "rows_json": rows_json},
    )
    assert res_commit.status_code == 302
    assert Customer.objects(display_name="Alpha Co").count() == 1
    assert Customer.objects(display_name="Broken Row").count() == 0


def test_api_customers_crud_and_search(client, worker_user):
    login_res = client.post(
        "/api/v1/auth/login",
        json={"worker_id": worker_user.worker_id, "password": "WorkerPass123"},
    )
    token = login_res.get_json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    create_res = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"display_name": "API Customer", "phone": "0249998888"},
    )
    assert create_res.status_code == 201
    cid = create_res.get_json()["id"]

    list_res = client.get("/api/v1/customers", headers=headers)
    assert list_res.status_code == 200
    assert list_res.get_json()["total"] == 1

    search_res = client.get("/api/v1/customers/search?q=API", headers=headers)
    assert search_res.status_code == 200
    assert len(search_res.get_json()["customers"]) == 1

    patch_res = client.patch(
        f"/api/v1/customers/{cid}",
        headers=headers,
        json={"email": "api@customer.com"},
    )
    assert patch_res.status_code == 200
    assert patch_res.get_json()["email"] == "api@customer.com"
