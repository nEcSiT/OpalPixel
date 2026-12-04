"""
API — Invoice CRUD, send, partial/full payments, and void endpoints.
"""

from datetime import datetime

from flask import jsonify, request

from app.api import api_bp
from app.api.auth import admin_token_required, token_required
from app.api.schemas import serialize_invoice, serialize_receipt
from app.models import Invoice, Receipt, User
from app.services import invoice_service
from app.services.invoice_service import InvoiceValidationError
from app.utils.money import to_minor
from app.utils.permissions import (
    can_delete_invoice,
    can_edit_invoice,
    can_record_payment,
    can_view_invoice,
    can_void_invoice,
)


def _get_invoice(invoice_id):
    try:
        return Invoice.objects(id=invoice_id).first()
    except Exception:
        return None


# --------------------------------------------------------------------------
# List invoices
# --------------------------------------------------------------------------
@api_bp.route("/invoices", methods=["GET"])
@token_required
def list_invoices(current_user: User):
    query = Invoice.objects()

    if current_user.role != "admin":
        query = query.filter(user_id=current_user.id)

    status = request.args.get("status")
    if status:
        query = query.filter(status=status)

    customer_id = request.args.get("customer_id")
    if customer_id:
        query = query.filter(customer_id=customer_id)

    client = request.args.get("client_name")
    if client:
        query = query.filter(client_name__icontains=client)

    try:
        page = max(int(request.args.get("page", 1)), 1)
        per_page = min(max(int(request.args.get("per_page", 25)), 1), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 25

    query = query.order_by("-date_created")
    total = query.count()
    items = list(query.skip((page - 1) * per_page).limit(per_page))
    pages = max(1, (total + per_page - 1) // per_page)

    return jsonify({
        "invoices": [serialize_invoice(i) for i in items],
        "total": total,
        "page": page,
        "pages": pages,
    })


# --------------------------------------------------------------------------
# Get single invoice
# --------------------------------------------------------------------------
@api_bp.route("/invoices/<invoice_id>", methods=["GET"])
@token_required
def get_invoice(current_user: User, invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404

    if not can_view_invoice(current_user, invoice):
        return jsonify({"error": "Access denied"}), 403

    return jsonify(serialize_invoice(invoice, include_items=True))


# --------------------------------------------------------------------------
# Create invoice
# --------------------------------------------------------------------------
@api_bp.route("/invoices", methods=["POST"])
@token_required
def create_invoice(current_user: User):
    data = request.get_json(silent=True) or {}
    issue = str(data.get("status") or "").lower() != "draft"
    try:
        invoice = invoice_service.build_invoice(data, current_user, issue=issue)
    except InvoiceValidationError as exc:
        msg = str(exc)
        code = 404 if "could not be found" in msg.lower() else 400
        return jsonify({"error": msg}), code

    return jsonify(serialize_invoice(invoice, include_items=True)), 201


# --------------------------------------------------------------------------
# Update invoice
# --------------------------------------------------------------------------
@api_bp.route("/invoices/<invoice_id>", methods=["PUT", "PATCH"])
@token_required
def update_invoice(current_user: User, invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404

    if not can_view_invoice(current_user, invoice):
        return jsonify({"error": "Access denied"}), 403

    if not can_edit_invoice(current_user, invoice):
        return jsonify({"error": "Cannot edit an invoice that has payments or is voided"}), 400

    data = request.get_json(silent=True) or {}
    target_status = (data.get("status") or "").strip().lower()
    issue = target_status in ("sent", "pending") or (invoice.status or "").lower() != "draft"

    try:
        invoice = invoice_service.build_invoice(data, current_user, invoice=invoice, issue=issue)
    except InvoiceValidationError as exc:
        msg = str(exc)
        code = 404 if "could not be found" in msg.lower() else 400
        return jsonify({"error": msg}), code

    return jsonify(serialize_invoice(invoice, include_items=True))


# --------------------------------------------------------------------------
# Delete invoice (blocked once payments exist)
# --------------------------------------------------------------------------
@api_bp.route("/invoices/<invoice_id>", methods=["DELETE"])
@token_required
def delete_invoice(current_user: User, invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404

    if not can_view_invoice(current_user, invoice):
        return jsonify({"error": "Access denied"}), 403

    has_payments = (invoice.paid_minor or 0) > 0 or Receipt.objects(invoice_id=invoice.id).count() > 0
    if has_payments or (invoice.status or "").lower() in ("paid", "partial"):
        return jsonify({"error": "Cannot delete an invoice with payments; void it instead"}), 400

    if not can_delete_invoice(current_user, invoice):
        return jsonify({"error": "Access denied"}), 403

    invoice.delete()
    return jsonify({"message": "Invoice deleted"}), 200


# --------------------------------------------------------------------------
# Send invoice (draft -> sent)
# --------------------------------------------------------------------------
@api_bp.route("/invoices/<invoice_id>/send", methods=["POST"])
@token_required
def send_invoice_api(current_user: User, invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    if not can_view_invoice(current_user, invoice):
        return jsonify({"error": "Access denied"}), 403
    try:
        invoice_service.issue_invoice(invoice, current_user)
    except InvoiceValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(serialize_invoice(invoice, include_items=True))


# --------------------------------------------------------------------------
# Void invoice (admin only)
# --------------------------------------------------------------------------
@api_bp.route("/invoices/<invoice_id>/void", methods=["POST"])
@admin_token_required
def void_invoice_api(current_user: User, invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    if not can_void_invoice(current_user, invoice):
        return jsonify({"error": "Invoice is already voided"}), 400
    data = request.get_json(silent=True) or {}
    try:
        invoice_service.void_invoice(invoice, data.get("reason") or "", current_user)
    except InvoiceValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(serialize_invoice(invoice, include_items=True))


# --------------------------------------------------------------------------
# Record payment (partial or full) + legacy /pay endpoint
# --------------------------------------------------------------------------
@api_bp.route("/invoices/<invoice_id>/payments", methods=["POST"])
@api_bp.route("/invoices/<invoice_id>/pay", methods=["POST"])
@token_required
def pay_invoice(current_user: User, invoice_id):
    invoice = _get_invoice(invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404

    if not can_view_invoice(current_user, invoice):
        return jsonify({"error": "Access denied"}), 403

    if not can_record_payment(current_user, invoice):
        return jsonify({"error": "Invoice cannot accept payments"}), 400

    data = request.get_json(silent=True) or {}
    if "amount_minor" in data and data["amount_minor"] is not None:
        try:
            amount_minor = int(data["amount_minor"])
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid amount_minor"}), 400
    elif "amount" in data and data["amount"] is not None:
        try:
            amount_minor = to_minor(data["amount"])
        except ValueError:
            return jsonify({"error": "Invalid amount"}), 400
    else:
        amount_minor = invoice.balance_minor

    pay_dt = None
    if data.get("payment_date"):
        try:
            pay_dt = datetime.strptime(str(data["payment_date"]), "%Y-%m-%d")
        except ValueError:
            return jsonify({"error": "payment_date must be YYYY-MM-DD"}), 400

    try:
        receipt = invoice_service.record_payment(
            invoice,
            amount_minor,
            data.get("method") or "momo",
            data.get("reference") or "",
            current_user,
            payment_date=pay_dt,
        )
    except InvoiceValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "message": "Payment recorded",
        "invoice": serialize_invoice(invoice),
        "receipt": serialize_receipt(receipt),
    }), 200
