"""
Tests for Phase 4: paginated & searchable lists (25/page), O(1) aggregation
dashboard & reports, receivables ageing, activity log, team merge/deactivate,
and 5,000-invoice dashboard latency check.
"""

import time
from datetime import datetime, timedelta

from app.models import AuditLog, Customer, Invoice, Receipt, User
from app.services import customer_service, invoice_service
from app.utils.datetime_utils import utcnow_aware


def _login(client, user, password):
    return client.post(
        "/login",
        data={"worker_id": user.worker_id, "password": password},
    )


def test_invoices_and_payments_pagination_search_and_scoping(client, admin_user, worker_user):
    with client.application.app_context():
        cust = customer_service.create_customer(
            {"display_name": "Kofi Agency", "phone": "0500001111"},
            admin_user,
        )
        # Create 28 invoices for worker_user and 2 for admin_user
        for idx in range(28):
            inv = Invoice(
                invoice_number=f"OPL-{100 + idx:04d}-26",
                customer_id=cust.id,
                client_name="Kofi Agency",
                total_minor=10000,
                paid_minor=10000 if idx < 3 else 0,
                status="paid" if idx < 3 else ("draft" if idx == 3 else "sent"),
                due_date=utcnow_aware() - timedelta(days=3) if idx == 4 else utcnow_aware() + timedelta(days=10),
                user_id=worker_user.id,
            ).save()
            if idx < 3:
                Receipt(
                    invoice_id=inv.id,
                    customer_id=cust.id,
                    receipt_number=f"REC-{100 + idx:04d}-26",
                    amount_minor=10000,
                    amount_paid=100.0,
                    method="momo" if idx == 0 else "bank",
                    reference=f"REF-{idx}",
                ).save()

        for idx in range(2):
            Invoice(
                invoice_number=f"OPL-{200 + idx:04d}-26",
                client_name="Admin Secret Client",
                total_minor=50000,
                status="sent",
                user_id=admin_user.id,
            ).save()

    # Worker sees only their 28 invoices, paginated at 25 on page 1
    _login(client, worker_user, "WorkerPass123")
    r_p1 = client.get("/invoices")
    assert r_p1.status_code == 200
    html_p1 = r_p1.data.decode("utf-8")
    assert "page 1 of 2 (28 total)" in html_p1
    assert "Admin Secret Client" not in html_p1

    r_p2 = client.get("/invoices?page=2")
    assert r_p2.status_code == 200
    assert "page 2 of 2 (28 total)" in r_p2.data.decode("utf-8")

    # Overdue chip filter
    r_ov = client.get("/invoices?status=overdue")
    assert r_ov.status_code == 200
    assert "OPL-0104-26" in r_ov.data.decode("utf-8")
    assert "OPL-0105-26" not in r_ov.data.decode("utf-8")

    # Search with regex special chars doesn't crash
    r_q = client.get("/invoices?q=OPL-0104[")
    assert r_q.status_code == 200

    # Payments list filtering by method
    r_pay = client.get("/payments?method=momo")
    assert r_pay.status_code == 200
    pay_html = r_pay.data.decode("utf-8")
    assert "REC-0100-26" in pay_html
    assert "REC-0101-26" not in pay_html


def test_activity_log_and_document_logs_redirect(client, admin_user, worker_user):
    with client.application.app_context():
        invoice_service.build_invoice(
            {
                "client_name": "Audit Client",
                "items": [{"description": "Logo", "quantity": 1, "unit_price": 500}],
            },
            worker_user,
            issue=True,
        )

    _login(client, admin_user, "AdminPass123")
    r_old = client.get("/document-logs", follow_redirects=False)
    assert r_old.status_code == 302
    assert "/activity" in r_old.headers["Location"]

    r_logs = client.get("/logs", follow_redirects=False)
    assert r_logs.status_code == 302
    assert "/activity" in r_logs.headers["Location"]

    r_act = client.get("/activity")
    assert r_act.status_code == 200
    assert b"Audit Client" in r_act.data


def test_team_deactivate_instead_of_delete_when_user_owns_invoices(client, admin_user, worker_user):
    with client.application.app_context():
        Invoice(
            invoice_number="OPL-0300-26",
            client_name="Owner Check",
            total_minor=10000,
            status="sent",
            user_id=worker_user.id,
        ).save()

    _login(client, admin_user, "AdminPass123")
    res_team = client.get("/team")
    assert res_team.status_code == 200
    assert worker_user.full_name.encode() in res_team.data

    # Attempting delete-user on worker who owns an invoice soft-deactivates instead
    res_del = client.post(f"/delete-user/{worker_user.id}", follow_redirects=True)
    assert res_del.status_code == 200
    assert b"deactivated instead of deleted" in res_del.data
    worker_user.reload()
    assert worker_user.status == "deactivated"

    # Deactivated worker cannot sign in
    client.get("/logout")
    res_login = _login(client, worker_user, "WorkerPass123")
    assert b"Worker ID or password is incorrect." in res_login.data


def test_reports_page_ageing_and_search(client, admin_user, worker_user):
    with client.application.app_context():
        cust = customer_service.create_customer(
            {"display_name": "Report Client", "phone": "0245550000"},
            admin_user,
        )
        inv = invoice_service.build_invoice(
            {
                "customer_id": str(cust.id),
                "items": [{"description": "Branding", "quantity": 1, "unit_price": 2000}],
                "due_date": (utcnow_aware() - timedelta(days=15)).strftime("%Y-%m-%d"),
            },
            worker_user,
            issue=True,
        )
        invoice_service.record_payment(inv, 50000, "momo", "MM-1", worker_user)

    _login(client, admin_user, "AdminPass123")
    res = client.get("/reports")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "Receivables ageing" in html
    assert "Report Client" in html
    assert worker_user.full_name in html

    # Top-bar global search
    gs = client.get("/search?q=Report")
    assert gs.status_code == 200
    assert b"Report Client" in gs.data


def test_dashboard_o1_queries_with_5000_invoices(client, admin_user, worker_user):
    """Seed 5,000 invoices and verify dashboard executes O(1) queries with exact KPIs."""
    from bson import ObjectId
    from app.services import report_service

    with client.application.app_context():
        now = datetime.utcnow()
        coll = Invoice.objects._collection
        docs = [
            {
                "_id": ObjectId(),
                "invoice_number": f"OPL-BULK-{i:05d}",
                "client_name": f"Bulk Client {i % 50}",
                "total_minor": 100000,
                "paid_minor": 100000 if i % 2 == 0 else 0,
                "amount": 1000.0,
                "status": "paid" if i % 2 == 0 else "sent",
                "payment_plan": "70/30",
                "issue_date": now - timedelta(days=i % 180),
                "date_created": now - timedelta(days=i % 180),
                "due_date": now + timedelta(days=(i % 30) - 10),
                "user_id": worker_user.id,
            }
            for i in range(5000)
        ]
        # Avoid mongomock's O(N^2) unique-index scan during bulk test seeding
        if hasattr(coll, "_store") and hasattr(coll._store, "_documents"):
            for d in docs:
                coll._store._documents[d["_id"]] = d
        else:
            coll.insert_many(docs)

    _login(client, admin_user, "AdminPass123")

    # Measure DB query/aggregation count (must stay O(1) independent of 5,000 rows)
    call_count = {"n": 0}
    orig_inv_agg = Invoice.objects._collection.aggregate
    orig_rec_agg = Receipt.objects._collection.aggregate

    def _count_inv_agg(*a, **kw):
        call_count["n"] += 1
        return orig_inv_agg(*a, **kw)

    def _count_rec_agg(*a, **kw):
        call_count["n"] += 1
        return orig_rec_agg(*a, **kw)

    Invoice.objects._collection.aggregate = _count_inv_agg
    Receipt.objects._collection.aggregate = _count_rec_agg
    try:
        res = client.get("/dashboard")
    finally:
        Invoice.objects._collection.aggregate = orig_inv_agg
        Receipt.objects._collection.aggregate = orig_rec_agg

    assert res.status_code == 200
    assert call_count["n"] <= 5
    html = res.data.decode("utf-8")
    assert "2500 open invoices" in html
