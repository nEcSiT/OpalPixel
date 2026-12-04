"""
Tests for Phase 1 money helpers, Jinja filters, Settings, and unified templates.
"""

from decimal import Decimal
import pytest

from app.models import Invoice, Settings
from app.utils.money import fmt, from_minor, to_minor


def test_to_minor_avoids_float_drift():
    """0.1 + 0.2 and odd decimal strings convert cleanly to pesewas."""
    assert to_minor("0.1") + to_minor("0.2") == 30
    assert to_minor("2,400.50") == 240050
    assert to_minor(Decimal("19.995")) == 2000
    assert to_minor("") == 0
    assert to_minor(None) == 0
    with pytest.raises(ValueError):
        to_minor("not-a-number")


def test_from_minor_and_fmt():
    assert from_minor(240050) == Decimal("2400.50")
    assert fmt(240050) == "GH₵ 2,400.50"
    assert fmt(240050, symbol="", include_symbol=False) == "2,400.50"


def test_settings_edit_and_invoice_print_reads_settings(client, admin_user):
    """Admin can edit Settings (payment accounts, business details) and invoice detail renders them."""
    client.post(
        "/login",
        data={"worker_id": admin_user.worker_id, "password": "AdminPass123"},
    )

    res = client.post(
        "/settings",
        data={
            "section": "business",
            "tab": "business",
            "business_name": "OpalPixel Studio",
            "tagline": "Brand Systems",
            "address": "10 Independence Ave, Accra",
            "phones": "050 999 0000",
            "email": "hello@opalpixel.example",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200

    res = client.post(
        "/settings",
        data={
            "section": "payment_accounts",
            "tab": "payment_accounts",
            "account_kind[]": ["bank", "momo"],
            "account_label[]": ["Stanbic", "MTN MoMo"],
            "account_number[]": ["904000123456", "024 555 1234"],
            "account_name[]": ["OpalPixel Ltd", "OpalPixel MoMo"],
        },
        follow_redirects=True,
    )
    assert res.status_code == 200

    s = Settings.objects(key="default").first()
    assert s is not None
    assert s.business_name == "OpalPixel Studio"
    assert len(s.payment_accounts) == 2

    inv = Invoice(
        invoice_number="OPL-0001-26",
        client_name="Test Print Client",
        amount=1000.0,
        user_id=admin_user.id,
    ).save()
    detail_res = client.get(f"/invoice/{inv.id}")
    assert detail_res.status_code == 200
    assert b"Stanbic" in detail_res.data
    assert b"904000123456" in detail_res.data
    assert b"cdn.tailwindcss.com" not in detail_res.data


def test_all_pages_render_without_tailwind_cdn(client, admin_user, worker_user):
    """Unified base.html renders key admin and worker pages without Tailwind CDN."""
    client.post("/login", data={"worker_id": admin_user.worker_id, "password": "AdminPass123"})
    for url in ("/dashboard", "/invoices", "/receipts", "/reports", "/settings", "/user-management", "/create-invoice"):
        res = client.get(url)
        assert res.status_code == 200, f"Failed GET {url}"
        assert b"cdn.tailwindcss.com" not in res.data
        assert b"/static/css/app.css" in res.data

    client.get("/logout")
    client.post("/login", data={"worker_id": worker_user.worker_id, "password": "WorkerPass123"})
    for url in ("/worker/dashboard", "/worker/invoices", "/worker/receipts", "/create-invoice"):
        res = client.get(url)
        assert res.status_code == 200, f"Failed GET {url}"
        assert b"cdn.tailwindcss.com" not in res.data
        assert b"/static/css/app.css" in res.data
