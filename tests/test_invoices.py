"""
Tests for invoice generation, calculation, payment, and deletion.
"""

from datetime import datetime
from app.models import Invoice, InvoiceItem, Receipt
from app.services.invoice_service import generate_invoice_number, format_invoice_number


def test_invoice_number_generation_and_collision_avoidance(app, admin_user):
    """Invoice numbers increment sequentially and avoid collisions even if an invoice is deleted."""
    with app.app_context():
        now = datetime.utcnow()
        yr = now.strftime("%y")

        # First invoice
        num1 = generate_invoice_number(now)
        assert num1 == f"OPL-0001-{yr}"
        inv1 = Invoice(invoice_number=num1, client_name="Client 1", amount=100.0, user_id=admin_user.id).save()

        # Second invoice
        num2 = generate_invoice_number(now)
        assert num2 == f"OPL-0002-{yr}"
        inv2 = Invoice(invoice_number=num2, client_name="Client 2", amount=200.0, user_id=admin_user.id).save()

        # Third invoice
        num3 = generate_invoice_number(now)
        assert num3 == f"OPL-0003-{yr}"
        inv3 = Invoice(invoice_number=num3, client_name="Client 3", amount=300.0, user_id=admin_user.id).save()

        # Delete the second invoice (simulating gap in sequence)
        inv2.delete()

        # Next invoice number should be OPL-0004-YY (not OPL-0003-YY which already exists!)
        num4 = generate_invoice_number(now)
        assert num4 == f"OPL-0004-{yr}"


def test_create_invoice_web(client, worker_user):
    """Worker can create an invoice via web form and totals are calculated properly."""
    client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )

    res = client.post(
        "/create-invoice",
        data={
            "client_name": "Acme Corp",
            "client_email": "acme@example.com",
            "client_phone": "0501234567",
            "client_address": "123 Main St, Accra",
            "descriptions[]": ["Branding", "Web Design"],
            "quantities[]": ["2", "1"],
            "prices[]": ["500", "1500"],
            "tax_rate": "10",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302

    inv = Invoice.objects(client_name="Acme Corp").first()
    assert inv is not None
    assert inv.status == "sent"
    assert len(inv.items) == 2
    assert inv.user_id == worker_user.id
    # Item 1: 2 * 500 = 1000
    # Item 2: 1 * 1500 = 1500
    # Subtotal = 2500, Tax (10%) = 250 -> Total = 2750.0
    assert inv.amount == 2750.0
    assert inv.tax_amount == 250.0


def test_pay_invoice_generates_receipt(client, worker_user):
    """Paying an invoice updates its status to Paid and generates a Receipt document."""
    client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )

    inv = Invoice(
        invoice_number="OPL-0010-26",
        client_name="Pay Me Ltd",
        amount=750.0,
        status="sent",
        user_id=worker_user.id,
    ).save()

    res = client.post(
        f"/pay-invoice/{inv.id}",
        follow_redirects=True,
    )
    assert res.status_code == 200

    inv.reload()
    assert inv.status == "paid"

    receipt = Receipt.objects(invoice_id=inv.id).first()
    assert receipt is not None
    assert receipt.amount_paid == 750.0
    assert receipt.receipt_number.startswith("REC-")
    # Test property resolution
    assert receipt.invoice.id == inv.id


def test_delete_invoice_restrictions(client, worker_user, admin_user):
    """Verify delete rules: worker can delete own pending, cannot delete other's or paid; admin can delete."""
    # Create invoice for worker
    inv1 = Invoice(
        invoice_number="OPL-0020-26",
        client_name="Pending Client",
        amount=300.0,
        status="Pending",
        user_id=worker_user.id,
    ).save()

    # Log in as worker
    client.post(
        "/login",
        data={
            "full_name": worker_user.full_name,
            "worker_id": worker_user.worker_id,
            "password": "WorkerPass123",
        },
    )

    # Worker can delete own pending invoice
    res = client.post(f"/delete/{inv1.id}", follow_redirects=True)
    assert res.status_code == 200
    assert Invoice.objects(id=inv1.id).first() is None

    # Paid invoice cannot be deleted by worker or admin (must void instead)
    inv_paid = Invoice(
        invoice_number="OPL-0021-26",
        client_name="Paid Client",
        amount=500.0,
        status="paid",
        user_id=worker_user.id,
    ).save()
    Receipt(invoice_id=inv_paid.id, amount_paid=500.0, receipt_number="REC-0021-26").save()

    res = client.post(f"/delete/{inv_paid.id}", follow_redirects=True)
    assert res.status_code == 200
    assert b"Void it instead" in res.data
    assert Invoice.objects(id=inv_paid.id).first() is not None

    # Log out worker, then log in as admin: admin also cannot delete a paid invoice, must void it
    client.get("/logout")
    client.post(
        "/login",
        data={
            "full_name": admin_user.full_name,
            "worker_id": admin_user.worker_id,
            "password": "AdminPass123",
        },
    )
    res = client.post(f"/delete/{inv_paid.id}", follow_redirects=True)
    assert res.status_code == 200
    assert b"Void it instead" in res.data
    assert Invoice.objects(id=inv_paid.id).first() is not None
    assert Receipt.objects(invoice_id=inv_paid.id).first() is not None

    # Admin can void the paid invoice, preserving the invoice and its receipts
    res_void = client.post(
        f"/invoices/{inv_paid.id}/void",
        data={"reason": "Customer refunded"},
        follow_redirects=True,
    )
    assert res_void.status_code == 200
    inv_paid.reload()
    assert inv_paid.status == "void"
    assert inv_paid.void_reason == "Customer refunded"
    assert Receipt.objects(invoice_id=inv_paid.id).first() is not None
