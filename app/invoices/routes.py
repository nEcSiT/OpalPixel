"""
Invoice & payment routes — create, view, edit, send, record payment, void,
duplicate, PDF download, and receipt views.
"""

from datetime import datetime, timedelta

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import AuditLog, Customer, Invoice, Receipt, ServiceItem
from app.services import email_service, invoice_service
from app.services.email_service import EmailDeliveryError
from app.services.invoice_service import InvoiceValidationError, preview_next_invoice_number
from app.services.pdf_service import generate_invoice_pdf, generate_receipt_pdf
from app.services.settings_service import get_company_context
from app.utils.datetime_utils import utcnow_aware
from app.utils.money import to_minor
from app.utils.permissions import (
    can_delete_invoice,
    can_edit_invoice,
    can_record_payment,
    can_view_invoice,
    can_void_invoice,
    roles_required,
)

invoices_bp = Blueprint("invoices", __name__)


def _get_invoice(invoice_id):
    """Fetch an invoice by ID, returning None on invalid/missing ID."""
    try:
        return Invoice.objects(id=invoice_id).first()
    except Exception:
        return None


def _get_customer(customer_id):
    try:
        return Customer.objects(id=customer_id).first()
    except Exception:
        return None


def _get_receipt(receipt_id):
    try:
        return Receipt.objects(id=receipt_id).first()
    except Exception:
        return None


def _parse_form_items() -> list[dict]:
    descriptions = request.form.getlist("descriptions[]")
    quantities = request.form.getlist("quantities[]")
    prices = request.form.getlist("prices[]")
    raw_items: list[dict] = []
    for i, desc in enumerate(descriptions):
        raw_items.append({
            "description": desc,
            "quantity": quantities[i] if i < len(quantities) else 0,
            "unit_price": prices[i] if i < len(prices) else 0,
        })
    return raw_items


# --------------------------------------------------------------------------
# Create
# --------------------------------------------------------------------------
@invoices_bp.route("/create-invoice", methods=["GET", "POST"])
@invoices_bp.route("/invoices/new", methods=["GET", "POST"])
@login_required
def create():
    if request.method == "POST":
        action = (request.form.get("action") or "issue").strip().lower()
        issue = action != "draft"
        payload = {
            "customer_id": request.form.get("customer_id"),
            "client_name": request.form.get("client_name"),
            "client_email": request.form.get("client_email"),
            "client_phone": request.form.get("client_phone"),
            "client_address": request.form.get("client_address"),
            "issue_date": request.form.get("issue_date"),
            "due_date": request.form.get("due_date"),
            "tax_rate": request.form.get("tax_rate") or 0,
            "discount": request.form.get("discount") or 0,
            "payment_plan": request.form.get("payment_plan") or "70/30",
            "custom_deposit_pct": request.form.get("custom_deposit_pct"),
            "notes": request.form.get("notes"),
            "items": _parse_form_items(),
        }
        try:
            new_invoice = invoice_service.build_invoice(payload, current_user, issue=issue)
        except InvoiceValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("invoices.create", customer=request.form.get("customer_id") or None))

        flash("Draft invoice saved." if not issue else "Invoice created and issued!")
        return redirect(url_for("invoices.view", invoice_id=new_invoice.id))

    # GET — optional ?customer=<id> preselection
    company = get_company_context()
    preselect_id = (request.args.get("customer") or "").strip()
    preselected_customer = _get_customer(preselect_id) if preselect_id else None
    customer_meta = None
    default_tax_pct = round((company.get("default_tax_rate_bp") or 0) / 100.0, 2)
    due_days = company.get("default_due_in_days") or 14
    default_plan = company.get("default_payment_plan") or "70/30"

    if preselected_customer:
        last_inv = (
            Invoice.objects(customer_id=preselected_customer.id, status__nin=["void", "Void"])
            .order_by("-date_created")
            .first()
        )
        open_count = Invoice.objects(
            customer_id=preselected_customer.id,
            status__in=["Pending", "draft", "sent", "partial"],
        ).count()
        customer_meta = {
            "last_invoice_date": last_inv.date_created.strftime("%d %b %Y") if last_inv and last_inv.date_created else None,
            "open_count": open_count,
            "has_last_items": bool(last_inv and last_inv.items),
        }
        if preselected_customer.default_tax_rate_bp is not None:
            default_tax_pct = round(preselected_customer.default_tax_rate_bp / 100.0, 2)
        if preselected_customer.default_due_in_days is not None:
            due_days = preselected_customer.default_due_in_days
        if preselected_customer.default_payment_plan:
            default_plan = preselected_customer.default_payment_plan

    today_str = utcnow_aware().strftime("%Y-%m-%d")
    default_due_date = (utcnow_aware() + timedelta(days=int(due_days or 14))).strftime("%Y-%m-%d")

    return render_template(
        "create_invoice.html",
        next_invoice_number=preview_next_invoice_number(),
        user=current_user,
        preselected_customer=preselected_customer,
        customer_meta=customer_meta,
        default_tax_pct=default_tax_pct,
        default_due_date=default_due_date,
        default_issue_date=today_str,
        default_plan=default_plan,
        catalog_items=list(ServiceItem.objects(active=True).order_by("name")),
    )


# --------------------------------------------------------------------------
# View
# --------------------------------------------------------------------------
@invoices_bp.route("/invoice/<invoice_id>")
@invoices_bp.route("/invoices/<invoice_id>")
@login_required
def view(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard" if current_user.role == "admin" else "worker.dashboard"))

    if not can_view_invoice(current_user, invoice):
        flash("You can only view your own invoices.", "error")
        return redirect(url_for("worker.dashboard"))

    receipts = invoice.receipts
    timeline = list(AuditLog.objects(entity_type="invoice", entity_id=invoice.id).order_by("-created_at"))
    actor_ids = [ev.actor_id for ev in timeline if ev.actor_id]
    from app.models import User
    timeline_actors = {str(u.id): u.full_name for u in User.objects(id__in=actor_ids).only("id", "full_name")} if actor_ids else {}
    public_url = None
    if invoice.public_token:
        tok = invoice_service.generate_public_link_token(invoice)
        public_url = url_for("invoices.public_view", token=tok, _external=True)

    return render_template(
        "invoice_detail.html",
        invoice=invoice,
        receipts=receipts,
        timeline=timeline,
        timeline_actors=timeline_actors,
        user=current_user,
        can_edit=can_edit_invoice(current_user, invoice),
        can_pay=can_record_payment(current_user, invoice),
        can_void=can_void_invoice(current_user, invoice),
        public_url=public_url,
        today_str=utcnow_aware().strftime("%Y-%m-%d"),
    )


# --------------------------------------------------------------------------
# Edit
# --------------------------------------------------------------------------
@invoices_bp.route("/invoice/<invoice_id>/edit", methods=["GET", "POST"])
@invoices_bp.route("/invoices/<invoice_id>/edit", methods=["GET", "POST"])
@login_required
def edit(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard" if current_user.role == "admin" else "worker.dashboard"))

    if not can_view_invoice(current_user, invoice):
        flash("You can only edit your own invoices.", "error")
        return redirect(url_for("worker.dashboard"))

    if not can_edit_invoice(current_user, invoice):
        flash("Cannot edit an invoice once a payment is recorded or voided. Void and duplicate to re-issue.", "error")
        return redirect(url_for("invoices.view", invoice_id=invoice_id))

    if request.method == "POST":
        action = (request.form.get("action") or "").strip().lower()
        issue = action in ("issue", "send") or (invoice.status or "").lower() != "draft"
        payload = {
            "customer_id": request.form.get("customer_id"),
            "client_name": request.form.get("client_name"),
            "client_email": request.form.get("client_email"),
            "client_phone": request.form.get("client_phone"),
            "client_address": request.form.get("client_address"),
            "issue_date": request.form.get("issue_date"),
            "due_date": request.form.get("due_date"),
            "tax_rate": request.form.get("tax_rate") or 0,
            "discount": request.form.get("discount") or 0,
            "payment_plan": request.form.get("payment_plan") or invoice.payment_plan,
            "custom_deposit_pct": request.form.get("custom_deposit_pct"),
            "notes": request.form.get("notes"),
            "items": _parse_form_items(),
        }
        try:
            invoice_service.build_invoice(payload, current_user, invoice=invoice, issue=issue)
        except InvoiceValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("invoices.edit", invoice_id=invoice_id))

        flash("Invoice updated successfully!")
        return redirect(url_for("invoices.view", invoice_id=invoice_id))

    selected_customer = invoice.customer
    customer_meta = None
    if selected_customer:
        last_inv = (
            Invoice.objects(customer_id=selected_customer.id, status__nin=["void", "Void"])
            .order_by("-date_created")
            .first()
        )
        open_count = Invoice.objects(
            customer_id=selected_customer.id,
            status__in=["Pending", "draft", "sent", "partial"],
        ).count()
        customer_meta = {
            "last_invoice_date": last_inv.date_created.strftime("%d %b %Y") if last_inv and last_inv.date_created else None,
            "open_count": open_count,
            "has_last_items": bool(last_inv and last_inv.items),
        }

    return render_template(
        "edit_invoice.html",
        invoice=invoice,
        user=current_user,
        selected_customer=selected_customer,
        customer_meta=customer_meta,
        catalog_items=list(ServiceItem.objects(active=True).order_by("name")),
    )


# --------------------------------------------------------------------------
# Send (draft -> sent)
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/send", methods=["POST"])
@login_required
def send_invoice(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard"))
    if not can_view_invoice(current_user, invoice):
        flash("Access denied.", "error")
        return redirect(url_for("worker.dashboard"))

    try:
        invoice_service.issue_invoice(invoice, current_user)
        flash(f"Invoice {invoice.invoice_number} marked as sent.")
    except InvoiceValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("invoices.view", invoice_id=invoice.id))


# --------------------------------------------------------------------------
# Record payment (partial or full) + legacy /pay-invoice/<id>
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/payments", methods=["POST"])
@invoices_bp.route("/pay-invoice/<invoice_id>", methods=["POST"])
@login_required
def pay(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard"))

    if not can_record_payment(current_user, invoice):
        if not can_view_invoice(current_user, invoice):
            flash("You can only manage your own invoices.", "error")
            return redirect(url_for("worker.dashboard"))
        flash("This invoice cannot accept payments.", "error")
        return redirect(url_for("invoices.view", invoice_id=invoice.id))

    raw_amount = (request.form.get("amount") or "").strip()
    if raw_amount:
        try:
            amount_minor = to_minor(raw_amount)
        except ValueError:
            flash("Invalid payment amount.", "error")
            return redirect(url_for("invoices.view", invoice_id=invoice.id))
    else:
        amount_minor = invoice.balance_minor

    method = request.form.get("method") or "momo"
    reference = request.form.get("reference") or ""
    date_str = (request.form.get("payment_date") or "").strip()
    pay_dt = None
    if date_str:
        try:
            pay_dt = datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            flash("Invalid payment date.", "error")
            return redirect(url_for("invoices.view", invoice_id=invoice.id))

    try:
        receipt = invoice_service.record_payment(
            invoice,
            amount_minor,
            method,
            reference,
            current_user,
            payment_date=pay_dt,
        )
        msg = f"Payment recorded ({receipt.receipt_number})."
        if request.form.get("email_receipt") == "1":
            try:
                res = email_service.send_receipt_email(receipt, invoice, current_user)
                if res["provider"] == "dry_run":
                    msg += f" Receipt email logged for {res['to']}."
                else:
                    msg += f" Receipt emailed to {res['to']}."
            except EmailDeliveryError as email_exc:
                flash(f"Payment recorded, but receipt email failed: {email_exc}", "error")
                return redirect(url_for("invoices.view", invoice_id=invoice.id))
        flash(msg)
    except InvoiceValidationError as exc:
        flash(str(exc), "error")

    return redirect(url_for("invoices.view", invoice_id=invoice.id))


# --------------------------------------------------------------------------
# Void (admin only)
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/void", methods=["POST"])
@login_required
@roles_required("admin")
def void(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.invoices_list"))

    reason = request.form.get("reason") or ""
    try:
        invoice_service.void_invoice(invoice, reason, current_user)
        flash(f"Invoice {invoice.invoice_number} voided.")
    except InvoiceValidationError as exc:
        flash(str(exc), "error")
    return redirect(url_for("invoices.view", invoice_id=invoice.id))


# --------------------------------------------------------------------------
# Duplicate -> draft
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/duplicate", methods=["POST"])
@login_required
def duplicate(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard"))
    if not can_view_invoice(current_user, invoice):
        flash("Access denied.", "error")
        return redirect(url_for("worker.dashboard"))

    dup = invoice_service.duplicate_invoice(invoice, current_user)
    flash(f"Created draft {dup.invoice_number} from {invoice.invoice_number}.")
    return redirect(url_for("invoices.edit", invoice_id=dup.id))


# --------------------------------------------------------------------------
# PDF Downloads
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/pdf", methods=["GET"])
@login_required
def invoice_pdf(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard"))
    if not can_view_invoice(current_user, invoice):
        flash("Access denied.", "error")
        return redirect(url_for("worker.dashboard"))

    pdf_bytes = generate_invoice_pdf(invoice)
    filename = f"{invoice.invoice_number or 'invoice'}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@invoices_bp.route("/payments/<receipt_id>/pdf", methods=["GET"])
@login_required
def receipt_pdf(receipt_id):
    receipt = _get_receipt(receipt_id)
    if not receipt:
        flash("Receipt not found.", "error")
        return redirect(url_for("admin.dashboard"))
    invoice = receipt.invoice
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("Access denied.", "error")
        return redirect(url_for("worker.dashboard"))

    pdf_bytes = generate_receipt_pdf(receipt, invoice=invoice)
    filename = f"{receipt.receipt_number}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --------------------------------------------------------------------------
# Receipt views (/payments/<receipt_id> and legacy /receipt/<invoice_id>)
# --------------------------------------------------------------------------
@invoices_bp.route("/payments/<receipt_id>")
@login_required
def view_payment(receipt_id):
    receipt = _get_receipt(receipt_id)
    if not receipt:
        flash("Receipt not found.", "error")
        return redirect(url_for("admin.receipts_list" if current_user.role == "admin" else "worker.my_receipts"))

    invoice = receipt.invoice
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("You can only view receipts for your own invoices.", "error")
        return redirect(url_for("worker.dashboard"))

    return render_template("official_receipt.html", invoice=invoice, receipt=receipt, user=current_user)


@invoices_bp.route("/receipt/<invoice_id>")
@login_required
def view_receipt(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.", "error")
        return redirect(url_for("admin.dashboard"))

    if not can_view_invoice(current_user, invoice):
        flash("You can only view receipts for your own invoices.", "error")
        return redirect(url_for("worker.dashboard"))

    receipt = Receipt.objects(invoice_id=invoice.id).order_by("-payment_date").first()
    if not receipt:
        flash("Receipt not found or invoice not paid yet.")
        return redirect(url_for("invoices.view", invoice_id=invoice.id))

    return render_template("official_receipt.html", invoice=invoice, receipt=receipt, user=current_user)


# --------------------------------------------------------------------------
# Delete Invoice (only when NO payments exist; otherwise void!)
# --------------------------------------------------------------------------
@invoices_bp.route("/delete/<invoice_id>", methods=["POST"])
@login_required
def delete(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        flash("Invoice not found.")
        return redirect(request.referrer or url_for("admin.dashboard"))

    if not can_view_invoice(current_user, invoice):
        flash("You can only delete your own invoices.")
        return redirect(request.referrer or url_for("worker.dashboard"))

    has_payments = (invoice.paid_minor or 0) > 0 or Receipt.objects(invoice_id=invoice.id).count() > 0
    if has_payments or (invoice.status or "").lower() in ("paid", "partial"):
        flash("Cannot delete an invoice with payments. Void it instead.", "error")
        return redirect(url_for("invoices.view", invoice_id=invoice.id))

    if not can_delete_invoice(current_user, invoice):
        flash("Cannot delete this invoice.", "error")
        return redirect(request.referrer or url_for("admin.dashboard"))

    inv_num = invoice.invoice_number or f"#{invoice.id}"
    invoice.delete()
    flash(f"Invoice {inv_num} deleted successfully.")
    if current_user.role == "admin":
        return redirect(url_for("admin.invoices_list"))
    return redirect(url_for("worker.my_invoices"))


# --------------------------------------------------------------------------
# Redirects / Fallbacks
# --------------------------------------------------------------------------
@invoices_bp.route("/receipt-workflow")
def receipt_workflow():
    if current_user.is_authenticated:
        return redirect(url_for("admin.receipts_list" if current_user.role == "admin" else "worker.my_receipts"))
    return redirect(url_for("auth.login"))


@invoices_bp.route("/official-receipt")
def official_receipt():
    if current_user.is_authenticated:
        if current_user.role == "admin":
            return redirect(url_for("admin.receipts_list"))
        return redirect(url_for("worker.my_receipts"))
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------
# Email delivery (invoice, overdue reminder, receipt)
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/email", methods=["POST"])
@login_required
def email_invoice(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("Invoice not found or access denied.", "error")
        return redirect(url_for("admin.dashboard"))

    tok = invoice_service.generate_public_link_token(invoice, current_user)
    pub_url = url_for("invoices.public_view", token=tok, _external=True)
    try:
        if (invoice.status or "").lower() == "draft":
            invoice_service.issue_invoice(invoice, current_user)
        res = email_service.send_invoice_email(
            invoice,
            current_user,
            recipient=request.form.get("recipient"),
            public_url=pub_url,
        )
        if res["provider"] == "dry_run":
            flash(f"Email logged for {res['to']} (SMTP/SendGrid not configured in this environment).")
        else:
            flash(f"Invoice emailed to {res['to']}.")
    except EmailDeliveryError as exc:
        flash(str(exc), "error")
    return redirect(url_for("invoices.view", invoice_id=invoice.id))


@invoices_bp.route("/invoices/<invoice_id>/remind", methods=["POST"])
@login_required
def remind_invoice(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("Invoice not found or access denied.", "error")
        return redirect(url_for("admin.dashboard"))

    tok = invoice_service.generate_public_link_token(invoice, current_user)
    pub_url = url_for("invoices.public_view", token=tok, _external=True)
    try:
        res = email_service.send_overdue_reminder(
            invoice,
            current_user,
            recipient=request.form.get("recipient"),
            public_url=pub_url,
        )
        if res["provider"] == "dry_run":
            flash(f"Reminder logged for {res['to']} (SMTP/SendGrid not configured).")
        else:
            flash(f"Payment reminder sent to {res['to']}.")
    except EmailDeliveryError as exc:
        flash(str(exc), "error")
    return redirect(url_for("invoices.view", invoice_id=invoice.id))


@invoices_bp.route("/payments/<receipt_id>/email", methods=["POST"])
@login_required
def email_receipt(receipt_id):
    receipt = _get_receipt(receipt_id)
    if not receipt:
        flash("Receipt not found.", "error")
        return redirect(url_for("admin.payments_list"))
    invoice = receipt.invoice
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("Access denied.", "error")
        return redirect(url_for("worker.dashboard"))

    try:
        res = email_service.send_receipt_email(
            receipt,
            invoice,
            current_user,
            recipient=request.form.get("recipient"),
        )
        flash(f"Receipt emailed to {res['to']}." if res["provider"] != "dry_run" else f"Receipt email logged for {res['to']}.")
    except EmailDeliveryError as exc:
        flash(str(exc), "error")
    return redirect(url_for("invoices.view_payment", receipt_id=receipt.id))


# --------------------------------------------------------------------------
# Public read-only HMAC link (/p/<token>, revocable)
# --------------------------------------------------------------------------
@invoices_bp.route("/invoices/<invoice_id>/public-link", methods=["POST"])
@login_required
def create_public_link(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("Invoice not found or access denied.", "error")
        return redirect(url_for("admin.dashboard"))

    invoice_service.generate_public_link_token(invoice, current_user)
    flash("Public read-only link enabled.")
    return redirect(url_for("invoices.view", invoice_id=invoice.id))


@invoices_bp.route("/invoices/<invoice_id>/public-link/revoke", methods=["POST"])
@login_required
def revoke_public_link(invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice or not can_view_invoice(current_user, invoice):
        flash("Invoice not found or access denied.", "error")
        return redirect(url_for("admin.dashboard"))

    invoice_service.revoke_public_link(invoice, current_user)
    flash("Public link revoked. Previous URLs no longer work.")
    return redirect(url_for("invoices.view", invoice_id=invoice.id))


@invoices_bp.route("/p/<token>", methods=["GET"])
def public_view(token):
    invoice = invoice_service.verify_public_link_token(token)
    if not invoice:
        abort(404)
    return render_template("public_invoice.html", invoice=invoice, receipts=invoice.receipts, token=token)


@invoices_bp.route("/p/<token>/pdf", methods=["GET"])
def public_pdf(token):
    invoice = invoice_service.verify_public_link_token(token)
    if not invoice:
        abort(404)
    pdf_bytes = generate_invoice_pdf(invoice)
    filename = f"{invoice.invoice_number or 'invoice'}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
