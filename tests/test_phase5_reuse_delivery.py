"""
Tests for Phase 5: Duplicate invoice, Service catalog, Recurring schedules,
Email delivery (invoice, reminder, receipt), and Revocable public HMAC links.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

from app.models import AuditLog, Invoice, Receipt, RecurringSchedule, ServiceItem, User
from app.services import customer_service, email_service, invoice_service, recurring_service
from app.utils.datetime_utils import utcnow_aware


def _login(client, user, password):
    client.get("/logout")
    return client.post(
        "/login",
        data={"worker_id": user.worker_id, "password": password},
    )


def _make_worker_two():
    u = User(
        full_name="Worker Two",
        worker_id="WRK-002",
        position="Designer",
        role="worker",
        status="active",
    )
    u.set_password("WorkerTwoPass123")
    u.save()
    return u


def test_duplicate_invoice_creates_draft_and_enforces_permissions(client, admin_user, worker_user):
    with client.application.app_context():
        other_worker = _make_worker_two()
        cust = customer_service.create_customer(
            {"display_name": "Ama Bakery", "phone": "0241234567", "email": "ama@bakery.com"},
            worker_user,
        )
        inv = invoice_service.build_invoice(
            {
                "customer_id": str(cust.id),
                "issue_date": "2026-01-10",
                "due_date": "2026-01-20",
                "tax_rate": "12.5",
                "discount": "50",
                "payment_plan": "70/30",
                "notes": "Rush branding package",
                "items": [
                    {"description": "Logo design", "quantity": "1", "unit_price": "1500"},
                    {"description": "Brand kit", "quantity": "2", "unit_price": "450"},
                ],
            },
            worker_user,
            issue=True,
        )
        invoice_service.record_payment(inv, inv.total_minor, "momo", "TX-1", worker_user)
        assert inv.status == "paid"

    # Other worker cannot duplicate worker_user's invoice
    _login(client, other_worker, "WorkerTwoPass123")
    r_deny = client.post(f"/invoices/{inv.id}/duplicate", follow_redirects=False)
    assert r_deny.status_code == 302
    assert Invoice.objects.count() == 1

    # Owning worker duplicates paid invoice -> opens draft with paid_minor=0
    _login(client, worker_user, "WorkerPass123")
    r_dup = client.post(f"/invoices/{inv.id}/duplicate", follow_redirects=False)
    assert r_dup.status_code == 302
    assert "/edit" in r_dup.headers["Location"]

    with client.application.app_context():
        assert Invoice.objects.count() == 2
        dup = Invoice.objects(id__ne=inv.id).first()
        assert dup.status == "draft"
        assert dup.paid_minor == 0
        assert dup.total_minor == inv.total_minor
        assert dup.customer_id == cust.id
        assert len(dup.items) == 2
        assert dup.notes == "Rush branding package"
        assert AuditLog.objects(entity_id=dup.id, action="invoice.duplicated").count() == 1


def test_service_catalog_crud_and_permissions(client, admin_user, worker_user):
    # Worker cannot create catalog items
    _login(client, worker_user, "WorkerPass123")
    r_w_get = client.get("/catalog")
    assert r_w_get.status_code == 200
    r_w_post = client.post(
        "/catalog/new",
        data={"name": "Flyer", "unit_price": "200", "unit": "design"},
    )
    assert r_w_post.status_code == 403

    # Admin creates and toggles catalog items
    _login(client, admin_user, "AdminPass123")
    r_a_post = client.post(
        "/catalog/new",
        data={
            "name": "Logo Design",
            "description": "Custom logo + vector pack",
            "unit_price": "1500.50",
            "unit": "project",
        },
        follow_redirects=True,
    )
    assert r_a_post.status_code == 200
    assert b"Logo Design" in r_a_post.data

    with client.application.app_context():
        item = ServiceItem.objects(name="Logo Design").first()
        assert item is not None
        assert item.default_unit_price_minor == 150050
        assert item.active is True

    # JSON endpoint returns active catalog items for builder picker
    _login(client, worker_user, "WorkerPass123")
    r_json = client.get("/catalog/items.json")
    assert r_json.status_code == 200
    data = r_json.get_json()
    assert len(data["items"]) == 1
    assert data["items"][0]["unit_price_minor"] == 150050

    # Builder renders catalog dropdown
    r_new = client.get("/invoices/new")
    assert r_new.status_code == 200
    assert b"catalogPickerSelect" in r_new.data
    assert b"Logo Design" in r_new.data

    # Worker cannot toggle
    assert client.post(f"/catalog/{item.id}/toggle").status_code == 403

    # Admin archives item -> excluded from items.json
    _login(client, admin_user, "AdminPass123")
    r_tog = client.post(f"/catalog/{item.id}/toggle", follow_redirects=True)
    assert r_tog.status_code == 200
    assert b"Archived" in r_tog.data

    r_json2 = client.get("/catalog/items.json")
    assert r_json2.get_json()["items"] == []


def test_recurring_schedules_and_cli_execution(client, admin_user, worker_user):
    # Date clamping checks
    jan31 = datetime(2026, 1, 31, 9, 0, tzinfo=timezone.utc)
    feb = recurring_service.advance_schedule_date(jan31, "monthly")
    assert (feb.year, feb.month, feb.day) == (2026, 2, 28)

    leap = datetime(2024, 2, 29, 9, 0, tzinfo=timezone.utc)
    next_yr = recurring_service.advance_schedule_date(leap, "yearly")
    assert (next_yr.year, next_yr.month, next_yr.day) == (2025, 2, 28)

    with client.application.app_context():
        cust = customer_service.create_customer(
            {"display_name": "Kofi Retainer", "email": "kofi@retainer.com"},
            admin_user,
        )

    # Worker cannot create recurring schedule
    _login(client, worker_user, "WorkerPass123")
    assert (
        client.post(
            "/catalog/recurring/new",
            data={
                "title": "Monthly Social",
                "customer_id": str(cust.id),
                "item_description": "Social media management",
                "item_quantity": "1.5",
                "item_price": "800",
                "frequency": "monthly",
                "next_run_date": "2026-12-01",
            },
        ).status_code
        == 403
    )

    # Admin creates due recurring schedule (auto_send=1) and a future schedule
    _login(client, admin_user, "AdminPass123")
    r_due = client.post(
        "/catalog/recurring/new",
        data={
            "title": "Monthly Social",
            "customer_id": str(cust.id),
            "item_description": "Social media pack",
            "item_quantity": "1.5",
            "item_price": "1000",
            "frequency": "monthly",
            "next_run_date": "2026-12-01",
            "auto_send": "1",
            "payment_plan": "full",
        },
        follow_redirects=True,
    )
    assert r_due.status_code == 200

    r_future = client.post(
        "/catalog/recurring/new",
        data={
            "title": "Annual Hosting",
            "customer_id": str(cust.id),
            "item_description": "Domain & hosting",
            "item_quantity": "1",
            "item_price": "500",
            "frequency": "yearly",
            "next_run_date": "2027-06-01",
        },
        follow_redirects=True,
    )
    assert r_future.status_code == 200

    with client.application.app_context():
        as_of = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
        created = recurring_service.run_due_schedules(as_of=as_of)
        assert len(created) == 1
        inv = created[0]
        assert inv.status == "sent"
        assert inv.total_minor == 150000  # 1.5 * 1000 GH₵ in minor units
        assert inv.payment_plan == "full"

        sched_due = RecurringSchedule.objects(title="Monthly Social").first()
        assert sched_due.last_run_at is not None
        assert sched_due.next_run_date.month == 1 and sched_due.next_run_date.year == 2027
        assert AuditLog.objects(entity_id=inv.id, action="invoice.recurring_created").count() == 1

        # Re-running same day creates nothing else
        assert recurring_service.run_due_schedules(as_of=as_of) == []

        # Manual run on paused/future schedule via admin route
        sched_future = RecurringSchedule.objects(title="Annual Hosting").first()

    r_run = client.post(f"/catalog/recurring/{sched_future.id}/run", follow_redirects=False)
    assert r_run.status_code == 302
    assert "/invoices/" in r_run.headers["Location"]
    with client.application.app_context():
        assert Invoice.objects.count() == 2
        draft_inv = Invoice.objects(status="draft").first()
        assert draft_inv is not None
        assert draft_inv.total_minor == 50000

    # Pause & resume toggle
    client.post(f"/catalog/recurring/{sched_future.id}/toggle")
    with client.application.app_context():
        assert RecurringSchedule.objects(id=sched_future.id).first().active is False


def test_email_invoice_reminder_and_receipt_routes_and_transports(client, admin_user, worker_user):
    with client.application.app_context():
        other_worker = _make_worker_two()
        cust_with_email = customer_service.create_customer(
            {"display_name": "Esi Studio", "email": "esi@studio.gh"},
            worker_user,
        )
        cust_no_email = customer_service.create_customer(
            {"display_name": "No Mail Ltd", "phone": "0201112222"},
            worker_user,
        )
        inv = invoice_service.build_invoice(
            {
                "customer_id": str(cust_with_email.id),
                "items": [{"description": "Packaging", "quantity": 1, "unit_price": 1000}],
            },
            worker_user,
            issue=False,  # draft
        )
        inv_no_mail = invoice_service.build_invoice(
            {
                "customer_id": str(cust_no_email.id),
                "items": [{"description": "Poster", "quantity": 1, "unit_price": 200}],
            },
            worker_user,
            issue=True,
        )

    # Other worker cannot email worker_user's invoice
    _login(client, other_worker, "WorkerTwoPass123")
    r_deny = client.post(f"/invoices/{inv.id}/email", follow_redirects=False)
    assert r_deny.status_code == 302
    with client.application.app_context():
        assert Invoice.objects(id=inv.id).first().status == "draft"

    # Owning worker emails draft -> transitions to sent, enables public link, logs audit
    _login(client, worker_user, "WorkerPass123")
    r_mail = client.post(f"/invoices/{inv.id}/email", follow_redirects=True)
    assert r_mail.status_code == 200
    assert b"esi@studio.gh" in r_mail.data

    with client.application.app_context():
        inv_refreshed = Invoice.objects(id=inv.id).first()
        assert inv_refreshed.status == "sent"
        assert inv_refreshed.public_token is not None
        assert AuditLog.objects(entity_id=inv.id, action="invoice.emailed").count() == 1

    # Send payment reminder -> logs invoice.reminded and appears on detail timeline
    r_rem = client.post(f"/invoices/{inv.id}/remind", follow_redirects=True)
    assert r_rem.status_code == 200
    assert b"Reminder logged" in r_rem.data
    assert b"Sent payment reminder" in r_rem.data
    assert b"Worker John" in r_rem.data  # timeline actor_name check

    # Record payment with email_receipt=1 -> logs receipt.emailed
    r_pay = client.post(
        f"/invoices/{inv.id}/payments",
        data={"amount": "500.00", "method": "momo", "reference": "MM-99", "email_receipt": "1"},
        follow_redirects=True,
    )
    assert r_pay.status_code == 200
    assert b"Receipt email logged" in r_pay.data
    with client.application.app_context():
        rec = Receipt.objects(invoice_id=inv.id).first()
        assert rec is not None
        assert AuditLog.objects(entity_id=inv.id, action="receipt.emailed").count() == 1

    # Direct email_receipt route works too
    r_rec_mail = client.post(f"/payments/{rec.id}/email", follow_redirects=True)
    assert r_rec_mail.status_code == 200
    with client.application.app_context():
        assert AuditLog.objects(entity_id=inv.id, action="receipt.emailed").count() == 2

    # Missing email shows error flash cleanly without crashing
    r_no_mail = client.post(f"/invoices/{inv_no_mail.id}/email", follow_redirects=True)
    assert r_no_mail.status_code == 200
    assert b"email address is required" in r_no_mail.data

    # Test SMTP and SendGrid transport branches directly
    with client.application.app_context():
        client.application.config["SENDGRID_API_KEY"] = "SG.test-key"
        fake_resp = MagicMock()
        fake_resp.status = 202
        fake_resp.__enter__ = MagicMock(return_value=fake_resp)
        fake_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=fake_resp) as mock_url:
            res_sg = email_service.send_email("to@example.com", "Subj", "Body", attachment_bytes=b"%PDF", attachment_name="inv.pdf")
            assert res_sg["provider"] == "sendgrid"
            assert res_sg["delivered"] is True
            assert mock_url.called

        client.application.config["SENDGRID_API_KEY"] = ""
        client.application.config["MAIL_SERVER"] = "smtp.example.com"
        fake_smtp = MagicMock()
        fake_smtp.__enter__ = MagicMock(return_value=fake_smtp)
        fake_smtp.__exit__ = MagicMock(return_value=False)
        with patch("smtplib.SMTP", return_value=fake_smtp) as mock_smtp:
            res_smtp = email_service.send_email("to@example.com", "Subj", "Body")
            assert res_smtp["provider"] == "smtp"
            assert res_smtp["delivered"] is True
            assert mock_smtp.called
            assert fake_smtp.send_message.called
        client.application.config["MAIL_SERVER"] = ""


def test_public_invoice_link_creation_access_and_revocation(client, admin_user, worker_user):
    with client.application.app_context():
        other_worker = _make_worker_two()
        cust = customer_service.create_customer(
            {"display_name": "Public Client", "email": "pub@client.gh"},
            worker_user,
        )
        inv = invoice_service.build_invoice(
            {
                "customer_id": str(cust.id),
                "items": [{"description": "Web Design", "quantity": 1, "unit_price": 2500}],
            },
            worker_user,
            issue=True,
        )

    # Other worker cannot enable public link
    _login(client, other_worker, "WorkerTwoPass123")
    assert client.post(f"/invoices/{inv.id}/public-link", follow_redirects=False).status_code == 302
    with client.application.app_context():
        assert Invoice.objects(id=inv.id).first().public_token is None

    # Owning worker enables public link
    _login(client, worker_user, "WorkerPass123")
    client.post(f"/invoices/{inv.id}/public-link", follow_redirects=True)
    with client.application.app_context():
        inv_refreshed = Invoice.objects(id=inv.id).first()
        tok = invoice_service.generate_public_link_token(inv_refreshed)

    # Log out completely -> public link and public PDF work without authentication
    client.get("/logout")
    r_pub = client.get(f"/p/{tok}")
    assert r_pub.status_code == 200
    assert inv.invoice_number.encode("utf-8") in r_pub.data
    assert b"Public Client" in r_pub.data
    assert b"Web Design" in r_pub.data
    # Does not expose authenticated sidebar/team/settings
    assert b"/settings" not in r_pub.data

    r_pub_pdf = client.get(f"/p/{tok}/pdf")
    assert r_pub_pdf.status_code == 200
    assert r_pub_pdf.mimetype == "application/pdf"
    assert r_pub_pdf.data.startswith(b"%PDF-")

    # Tampered signature returns 404
    assert client.get(f"/p/{inv.id}.00000000000000000000000000000000").status_code == 404

    # Revoking stops old URLs immediately
    _login(client, worker_user, "WorkerPass123")
    client.post(f"/invoices/{inv.id}/public-link/revoke", follow_redirects=True)
    client.get("/logout")
    assert client.get(f"/p/{tok}").status_code == 404
    assert client.get(f"/p/{tok}/pdf").status_code == 404
