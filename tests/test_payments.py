"""
Tests for Phase 3: partial & full payments, payment plans, computed overdue,
edit blocking, void rules, decimal quantities, and ReportLab PDF generation.
"""

from datetime import timedelta

from app.models import AuditLog, Customer, Invoice, Receipt
from app.services import customer_service, invoice_service
from app.utils.datetime_utils import utcnow_aware


def _login(client, user, password):
    return client.post(
        "/login",
        data={"worker_id": user.worker_id, "password": password},
    )


def test_partial_then_full_payment_and_overpayment_rejected(client, worker_user):
    with client.application.app_context():
        cust = customer_service.create_customer(
            {"display_name": "Ama Bakery", "phone": "0241234567"},
            worker_user,
        )

    _login(client, worker_user, "WorkerPass123")

    res = client.post(
        "/invoices/new",
        data={
            "customer_id": str(cust.id),
            "descriptions[]": ["Logo design", "Brand kit"],
            "quantities[]": ["1.5", "1"],
            "prices[]": ["1000.00", "900.00"],
            "tax_rate": "0",
            "discount": "0",
            "payment_plan": "70/30",
            "action": "issue",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    inv = Invoice.objects(customer_id=cust.id).first()
    assert inv is not None
    # 1.5 * 1000 + 1 * 900 = 2400.00 -> 240000 minor
    assert inv.total_minor == 240000
    assert inv.deposit_minor == 168000
    assert inv.balance_minor == 240000
    assert inv.status == "sent"

    # Over-payment (> balance) is rejected
    over_res = client.post(
        f"/invoices/{inv.id}/payments",
        data={"amount": "2500.00", "method": "momo"},
        follow_redirects=True,
    )
    assert over_res.status_code == 200
    assert b"cannot exceed remaining balance" in over_res.data
    inv.reload()
    assert inv.paid_minor == 0
    assert inv.status == "sent"

    # Record 70% deposit (1680.00)
    dep_res = client.post(
        f"/invoices/{inv.id}/payments",
        data={"amount": "1680.00", "method": "momo", "reference": "MOMO-8832"},
        follow_redirects=True,
    )
    assert dep_res.status_code == 200
    inv.reload()
    assert inv.status == "partial"
    assert inv.paid_minor == 168000
    assert inv.balance_minor == 72000
    assert inv.deposit_due_minor == 0

    # Edit is blocked once a payment exists
    edit_get = client.get(f"/invoices/{inv.id}/edit", follow_redirects=True)
    assert b"Cannot edit an invoice" in edit_get.data
    edit_post = client.post(
        f"/invoices/{inv.id}/edit",
        data={
            "customer_id": str(cust.id),
            "descriptions[]": ["Tampered"],
            "quantities[]": ["1"],
            "prices[]": ["10"],
        },
        follow_redirects=True,
    )
    assert b"Cannot edit an invoice" in edit_post.data

    # Record remaining 30% balance (720.00)
    bal_res = client.post(
        f"/invoices/{inv.id}/payments",
        data={"amount": "720.00", "method": "bank", "reference": "UBA-9910"},
        follow_redirects=True,
    )
    assert bal_res.status_code == 200
    inv.reload()
    assert inv.status == "paid"
    assert inv.paid_minor == 240000
    assert inv.balance_minor == 0

    receipts = Receipt.objects(invoice_id=inv.id).order_by("payment_date")
    assert receipts.count() == 2
    yr = utcnow_aware().strftime("%y")
    assert all(r.receipt_number.startswith("REC-") and r.receipt_number.endswith(f"-{yr}") for r in receipts)
    assert sorted(r.amount_minor for r in receipts) == [72000, 168000]


def test_computed_overdue_and_void_rules(client, worker_user, admin_user):
    with client.application.app_context():
        past_due = utcnow_aware() - timedelta(days=5)
        inv = Invoice(
            invoice_number="OPL-0088-26",
            client_name="Late Client",
            total_minor=50000,
            status="sent",
            due_date=past_due,
            user_id=worker_user.id,
        ).save()
        assert inv.is_overdue is True

        # Paid invoice with past due date is NOT overdue
        inv_paid = Invoice(
            invoice_number="OPL-0089-26",
            client_name="Paid On Time",
            total_minor=50000,
            paid_minor=50000,
            status="paid",
            due_date=past_due,
            user_id=worker_user.id,
        ).save()
        assert inv_paid.is_overdue is False

    # Worker cannot void (403)
    _login(client, worker_user, "WorkerPass123")
    res_w = client.post(f"/invoices/{inv.id}/void", data={"reason": "Test"})
    assert res_w.status_code == 403

    # Admin can void with reason, and voided invoice stops being overdue & rejects payments
    client.get("/logout")
    _login(client, admin_user, "AdminPass123")
    res_a = client.post(
        f"/invoices/{inv.id}/void",
        data={"reason": "Client cancelled project"},
        follow_redirects=True,
    )
    assert res_a.status_code == 200
    inv.reload()
    assert inv.status == "void"
    assert inv.is_overdue is False
    assert AuditLog.objects(action="invoice.voided", entity_id=inv.id).count() == 1

    # Payment on voided invoice rejected
    res_pay = client.post(
        f"/invoices/{inv.id}/payments",
        data={"amount": "100.00", "method": "cash"},
        follow_redirects=True,
    )
    assert b"cannot accept payments" in res_pay.data


def test_pdf_downloads_for_invoice_and_receipt(client, worker_user):
    with client.application.app_context():
        inv = invoice_service.build_invoice(
            {
                "client_name": "PDF Client",
                "client_email": "pdf@client.com",
                "items": [{"description": "Poster Design", "quantity": "2.5", "unit_price": "100.00"}],
                "tax_rate": "10",
                "discount": "50.00",
                "payment_plan": "70/30",
            },
            worker_user,
            issue=True,
        )
        rec = invoice_service.record_payment(inv, 15000, "momo", "TXN-123", worker_user)

    _login(client, worker_user, "WorkerPass123")

    inv_pdf = client.get(f"/invoices/{inv.id}/pdf")
    assert inv_pdf.status_code == 200
    assert inv_pdf.mimetype == "application/pdf"
    assert inv_pdf.data.startswith(b"%PDF")

    rec_pdf = client.get(f"/payments/{rec.id}/pdf")
    assert rec_pdf.status_code == 200
    assert rec_pdf.mimetype == "application/pdf"
    assert rec_pdf.data.startswith(b"%PDF")


def test_api_partial_payment_and_void(client, worker_user, admin_user):
    login_w = client.post(
        "/api/v1/auth/login",
        json={"worker_id": worker_user.worker_id, "password": "WorkerPass123"},
    )
    headers_w = {"Authorization": f"Bearer {login_w.get_json()['token']}"}

    create_res = client.post(
        "/api/v1/invoices",
        headers=headers_w,
        json={
            "client_name": "API Partial Client",
            "items": [{"description": "Design", "quantity": 1, "unit_price": 1000}],
            "status": "draft",
        },
    )
    assert create_res.status_code == 201
    inv_data = create_res.get_json()
    inv_id = inv_data["id"]
    assert inv_data["status"] == "draft"
    assert inv_data["total_minor"] == 100000

    # Send draft -> sent
    send_res = client.post(f"/api/v1/invoices/{inv_id}/send", headers=headers_w)
    assert send_res.status_code == 200
    assert send_res.get_json()["status"] == "sent"

    # Partial payment
    p1 = client.post(
        f"/api/v1/invoices/{inv_id}/payments",
        headers=headers_w,
        json={"amount_minor": 70000, "method": "momo", "reference": "MM1"},
    )
    assert p1.status_code == 200
    assert p1.get_json()["invoice"]["status"] == "partial"
    assert p1.get_json()["invoice"]["balance_minor"] == 30000

    # Over-payment rejected
    p_bad = client.post(
        f"/api/v1/invoices/{inv_id}/payments",
        headers=headers_w,
        json={"amount_minor": 40000, "method": "cash"},
    )
    assert p_bad.status_code == 400

    # Worker cannot void (403)
    v_w = client.post(f"/api/v1/invoices/{inv_id}/void", headers=headers_w, json={"reason": "No"})
    assert v_w.status_code == 403

    # Admin can void
    login_a = client.post(
        "/api/v1/auth/login",
        json={"worker_id": admin_user.worker_id, "password": "AdminPass123"},
    )
    headers_a = {"Authorization": f"Bearer {login_a.get_json()['token']}"}
    v_a = client.post(
        f"/api/v1/invoices/{inv_id}/void",
        headers=headers_a,
        json={"reason": "Duplicate invoice"},
    )
    assert v_a.status_code == 200
    assert v_a.get_json()["status"] == "void"
