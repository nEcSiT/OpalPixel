"""
Tests for Invoice <-> Customer linkage, snapshot vs draft behavior, legacy payloads,
and the idempotent migrate_customers script.
"""

from app.models import Customer, Invoice
from app.services import customer_service


def _login(client, user, password):
    return client.post(
        "/login",
        data={"worker_id": user.worker_id, "password": password},
    )


def test_invoice_snapshot_vs_draft_live_customer(client, worker_user):
    with client.application.app_context():
        cust = customer_service.create_customer(
            {
                "display_name": "Ama Bakery",
                "email": "ama@bakery.com",
                "phone": "0241111111",
                "address_line": "12 Oak St",
            },
            worker_user,
        )

    _login(client, worker_user, "WorkerPass123")

    # 1) Create an ISSUED invoice via customer_id (posted client_name is ignored)
    res_issued = client.post(
        "/invoices/new",
        data={
            "customer_id": str(cust.id),
            "client_name": "Spoofed Name",
            "descriptions[]": ["Logo"],
            "quantities[]": ["1"],
            "prices[]": ["500"],
            "action": "issue",
        },
    )
    assert res_issued.status_code == 302

    # 2) Create a DRAFT invoice via customer_id
    res_draft = client.post(
        "/invoices/new",
        data={
            "customer_id": str(cust.id),
            "descriptions[]": ["Flyer"],
            "quantities[]": ["1"],
            "prices[]": ["200"],
            "action": "draft",
        },
    )
    assert res_draft.status_code == 302

    issued_inv = Invoice.objects(customer_id=cust.id, status="sent").first()
    draft_inv = Invoice.objects(customer_id=cust.id, status="draft").first()
    assert issued_inv is not None
    assert draft_inv is not None
    assert issued_inv.bill_to["name"] == "Ama Bakery"
    assert issued_inv.bill_to["phone"] == "0241111111"

    # Update customer's phone
    with client.application.app_context():
        cust.reload()
        customer_service.update_customer(cust, {"phone": "0559999999"}, worker_user)

    issued_inv.reload()
    draft_inv.reload()
    # Issued invoice keeps frozen snapshot!
    assert issued_inv.bill_to["phone"] == "0241111111"
    # Draft invoice reflects live customer phone!
    assert draft_inv.bill_to["phone"] == "0559999999"

    # Issuing the draft freezes the new phone into its snapshot
    client.post(
        f"/invoices/{draft_inv.id}/edit",
        data={
            "customer_id": str(cust.id),
            "descriptions[]": ["Flyer"],
            "quantities[]": ["1"],
            "prices[]": ["200"],
            "action": "issue",
        },
    )
    draft_inv.reload()
    assert draft_inv.status == "sent"
    assert draft_inv.bill_to["phone"] == "0559999999"
    assert draft_inv.customer_snapshot.phone == "0559999999"


def test_builder_preselect_from_customer_profile(client, worker_user):
    with client.application.app_context():
        cust = customer_service.create_customer(
            {
                "display_name": "Preselect Co",
                "email": "pre@select.com",
                "default_tax_pct": "12.5",
                "default_due_in_days": "30",
            },
            worker_user,
        )

    _login(client, worker_user, "WorkerPass123")
    res = client.get(f"/invoices/new?customer={cust.id}")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "Preselect Co" in html
    assert f'value="{cust.id}"' in html


def test_legacy_api_payload_creates_or_matches_customer(client, worker_user):
    login_res = client.post(
        "/api/v1/auth/login",
        json={"worker_id": worker_user.worker_id, "password": "WorkerPass123"},
    )
    token = login_res.get_json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # First legacy payload creates Customer
    r1 = client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "client_name": "Legacy Client",
            "client_email": "legacy@client.com",
            "items": [{"description": "Design", "quantity": 1, "unit_price": 300}],
        },
    )
    assert r1.status_code == 201
    cid1 = r1.get_json()["customer_id"]
    assert cid1 is not None

    # Second legacy payload with same email reuses the SAME Customer
    r2 = client.post(
        "/api/v1/invoices",
        headers=headers,
        json={
            "client_name": "Legacy Client Ltd",
            "client_email": "legacy@client.com",
            "items": [{"description": "Print", "quantity": 2, "unit_price": 100}],
        },
    )
    assert r2.status_code == 201
    assert r2.get_json()["customer_id"] == cid1
    assert Customer.objects.count() == 1


def test_migrate_customers_from_invoices_idempotent(app, worker_user):
    with app.app_context():
        Invoice(
            invoice_number="OPL-0001-26",
            client_name="Legacy One",
            client_email="one@legacy.com",
            client_phone="0240000001",
            amount=100.0,
            user_id=worker_user.id,
        ).save()
        Invoice(
            invoice_number="OPL-0002-26",
            client_name="Legacy One Updated",
            client_email="one@legacy.com",
            client_phone="0240000001",
            amount=200.0,
            user_id=worker_user.id,
        ).save()

        dry = customer_service.migrate_customers_from_invoices(commit=False)
        assert dry["customers_created"] == 1
        assert dry["invoices_linked"] == 2
        assert Customer.objects.count() == 0

        res1 = customer_service.migrate_customers_from_invoices(commit=True)
        assert res1["customers_created"] == 1
        assert res1["invoices_linked"] == 2
        assert Customer.objects.count() == 1

        # Re-running is idempotent
        res2 = customer_service.migrate_customers_from_invoices(commit=True)
        assert res2["customers_created"] == 0
        assert res2["invoices_linked"] == 0
        assert Customer.objects.count() == 1

        # Original snapshots preserved per invoice
        inv1 = Invoice.objects(invoice_number="OPL-0001-26").first()
        inv2 = Invoice.objects(invoice_number="OPL-0002-26").first()
        assert inv1.customer_id == inv2.customer_id
        assert inv1.bill_to["name"] == "Legacy One"
        assert inv2.bill_to["name"] == "Legacy One Updated"
