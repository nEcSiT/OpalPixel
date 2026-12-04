"""
CSV export routes (admin only).
"""

import csv
import io

from flask import Blueprint, redirect, url_for, Response
from flask_login import login_required

from app.models import Customer, User, Invoice, Receipt
from app.services import customer_service
from app.utils.decorators import admin_required
from app.utils.datetime_utils import utcnow_aware

exports_bp = Blueprint("exports", __name__, url_prefix="/export")


def _csv_response(output: io.StringIO, filename: str) -> Response:
    """Build a CSV download response."""
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _timestamp() -> str:
    return utcnow_aware().strftime("%Y%m%d_%H%M%S")


def _users_by_id() -> dict[str, User]:
    return {str(u.id): u for u in User.objects()}


# --------------------------------------------------------------------------
# Invoices
# --------------------------------------------------------------------------
@exports_bp.route("/invoices")
@login_required
@admin_required
def invoices_csv():
    invoices = list(Invoice.objects.order_by("-date_created"))
    users_map = _users_by_id()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "Invoice Number", "Customer Number", "Client Name", "Client Email", "Client Phone",
        "Client Address", "Amount (GH₵)", "Tax Rate (%)", "Tax Amount (GH₵)",
        "Status", "Date Created", "Due Date", "Created By", "Worker ID",
    ])
    cust_ids = [i.customer_id for i in invoices if i.customer_id]
    cust_map = {str(c.id): c for c in Customer.objects(id__in=cust_ids)} if cust_ids else {}

    for inv in invoices:
        creator = users_map.get(str(inv.user_id))
        cust = cust_map.get(str(inv.customer_id)) if inv.customer_id else None
        bt = inv.bill_to
        w.writerow([
            inv.invoice_number or f"INV-{str(inv.id)[:8]}",
            cust.customer_number if cust else "",
            bt.get("name") or inv.client_name,
            bt.get("email") or "",
            bt.get("phone") or "",
            bt.get("address") or "",
            f"{inv.amount:.2f}",
            f"{inv.tax_rate:.2f}",
            f"{inv.tax_amount:.2f}",
            inv.status,
            inv.date_created.strftime("%Y-%m-%d %H:%M") if inv.date_created else "",
            inv.due_date.strftime("%Y-%m-%d") if inv.due_date else "",
            creator.full_name if creator else "",
            creator.worker_id if creator else "",
        ])
    return _csv_response(buf, f"invoices_{_timestamp()}.csv")


# --------------------------------------------------------------------------
# Receipts
# --------------------------------------------------------------------------
@exports_bp.route("/receipts")
@login_required
@admin_required
def receipts_csv():
    receipts = list(Receipt.objects.order_by("-payment_date"))
    users_map = _users_by_id()
    inv_ids = [r.invoice_id for r in receipts if r.invoice_id]
    inv_map = {str(i.id): i for i in Invoice.objects(id__in=inv_ids)} if inv_ids else {}

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "Receipt Number", "Invoice Number", "Client Name", "Client Email",
        "Client Phone", "Client Address", "Amount Paid (GH₵)", "Payment Date",
        "Issued By", "Worker ID",
    ])
    for rec in receipts:
        inv = inv_map.get(str(rec.invoice_id))
        creator = users_map.get(str(inv.user_id)) if inv else None
        bt = inv.bill_to if inv else {}
        w.writerow([
            rec.receipt_number,
            inv.invoice_number if inv else "",
            bt.get("name") if inv else "",
            bt.get("email", "") if inv else "",
            bt.get("phone", "") if inv else "",
            bt.get("address", "") if inv else "",
            f"{rec.amount_paid:.2f}",
            rec.payment_date.strftime("%Y-%m-%d %H:%M") if rec.payment_date else "",
            creator.full_name if creator else "",
            creator.worker_id if creator else "",
        ])
    return _csv_response(buf, f"receipts_{_timestamp()}.csv")


# --------------------------------------------------------------------------
# Customers (CRM) + legacy /export/clients redirect
# --------------------------------------------------------------------------
@exports_bp.route("/customers")
@login_required
@admin_required
def customers_csv():
    customers = list(Customer.objects.order_by("display_name"))
    stats_map = customer_service.get_customer_stats([c.id for c in customers])

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "Customer Number", "Type", "Display Name", "Company", "Contact Person",
        "Email", "Phone", "WhatsApp", "Address", "TIN", "Tags", "Status",
        "Total Invoices", "Billed (GH₵)", "Paid (GH₵)", "Owing (GH₵)",
    ])
    for c in customers:
        st = stats_map.get(str(c.id), {})
        w.writerow([
            c.customer_number or "",
            c.kind or "business",
            c.display_name,
            c.company_name or "",
            c.contact_person or "",
            c.email or "",
            c.phone or "",
            c.whatsapp or "",
            c.full_address,
            c.tin or "",
            ", ".join(c.tags or []),
            c.status or "active",
            st.get("invoice_count", 0),
            f"{st.get('billed', 0.0):.2f}",
            f"{st.get('paid', 0.0):.2f}",
            f"{st.get('owing', 0.0):.2f}",
        ])
    return _csv_response(buf, f"customers_{_timestamp()}.csv")


@exports_bp.route("/clients")
@login_required
@admin_required
def clients_csv():
    return redirect(url_for("exports.customers_csv"))


# --------------------------------------------------------------------------
# Full Report
# --------------------------------------------------------------------------
@exports_bp.route("/all")
@login_required
@admin_required
def all_csv():
    invoices = list(Invoice.objects.order_by("-date_created"))
    users_map = _users_by_id()
    inv_ids = [i.id for i in invoices]
    rec_map = {}
    if inv_ids:
        for r in Receipt.objects(invoice_id__in=inv_ids):
            rec_map.setdefault(str(r.invoice_id), r)

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "Invoice Number", "Client Name", "Client Email", "Client Phone",
        "Client Address", "Item Description", "Quantity", "Unit Price (GH₵)",
        "Line Total (GH₵)", "Invoice Total (GH₵)", "Tax Rate (%)",
        "Tax Amount (GH₵)", "Status", "Date Created", "Due Date",
        "Receipt Number", "Payment Date", "Created By", "Worker ID",
    ])
    for inv in invoices:
        creator = users_map.get(str(inv.user_id))
        receipt = rec_map.get(str(inv.id))
        rec_num = receipt.receipt_number if receipt else ""
        pay_date = (
            receipt.payment_date.strftime("%Y-%m-%d %H:%M")
            if receipt and receipt.payment_date
            else ""
        )
        bt = inv.bill_to
        inv_items = inv.items
        base = [
            inv.invoice_number or f"INV-{str(inv.id)[:8]}",
            bt.get("name") or inv.client_name,
            bt.get("email") or "",
            bt.get("phone") or "",
            bt.get("address") or "",
        ]
        tail = [
            f"{inv.amount:.2f}",
            f"{inv.tax_rate:.2f}",
            f"{inv.tax_amount:.2f}",
            inv.status,
            inv.date_created.strftime("%Y-%m-%d %H:%M") if inv.date_created else "",
            inv.due_date.strftime("%Y-%m-%d") if inv.due_date else "",
            rec_num,
            pay_date,
            creator.full_name if creator else "",
            creator.worker_id if creator else "",
        ]
        if inv_items:
            for item in inv_items:
                w.writerow(base + [item.description, item.quantity, f"{item.unit_price:.2f}", f"{item.total:.2f}"] + tail)
        else:
            w.writerow(base + ["", "", "", ""] + tail)

    return _csv_response(buf, f"full_report_{_timestamp()}.csv")
