"""
Worker routes — personal dashboard, invoices, receipts using unified templates.
"""

from flask import Blueprint, render_template, request
from flask_login import current_user, login_required

from app.models import Customer
from app.services import report_service

worker_bp = Blueprint("worker", __name__, url_prefix="/worker")


@worker_bp.route("/dashboard")
@login_required
def dashboard():
    """Worker's personal dashboard showing their own stats."""
    data = report_service.get_dashboard_data(user_id=current_user.id)
    return render_template(
        "dashboard.html",
        user=current_user,
        is_admin_view=False,
        data=data,
    )


@worker_bp.route("/invoices")
@login_required
def my_invoices():
    """Worker's own invoices (paginated, searchable, filterable)."""
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (ValueError, TypeError):
        page = 1

    res = report_service.query_invoices_page(
        current_user,
        q=request.args.get("q", ""),
        status=request.args.get("status", "all"),
        customer_id=request.args.get("customer_id", ""),
        date_from=request.args.get("date_from", ""),
        date_to=request.args.get("date_to", ""),
        page=page,
        per_page=25,
    )
    customers = list(Customer.objects(status="active").only("id", "display_name").order_by("display_name").limit(100))
    return render_template(
        "invoices_list.html",
        user=current_user,
        is_admin_view=False,
        list_endpoint="worker.my_invoices",
        customers=customers,
        filters={
            "q": request.args.get("q", ""),
            "status": request.args.get("status", "all"),
            "customer_id": request.args.get("customer_id", ""),
            "date_from": request.args.get("date_from", ""),
            "date_to": request.args.get("date_to", ""),
        },
        **res,
    )


@worker_bp.route("/receipts")
@login_required
def my_receipts():
    """Receipts from the worker's invoices (paginated, searchable, filterable)."""
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (ValueError, TypeError):
        page = 1

    res = report_service.query_payments_page(
        current_user,
        q=request.args.get("q", ""),
        method=request.args.get("method", ""),
        date_from=request.args.get("date_from", ""),
        date_to=request.args.get("date_to", ""),
        page=page,
        per_page=25,
    )
    return render_template(
        "payments_list.html",
        user=current_user,
        is_admin_view=False,
        list_endpoint="worker.my_receipts",
        filters={
            "q": request.args.get("q", ""),
            "method": request.args.get("method", ""),
            "date_from": request.args.get("date_from", ""),
            "date_to": request.args.get("date_to", ""),
        },
        **res,
    )
