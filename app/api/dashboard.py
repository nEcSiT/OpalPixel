"""
API — Dashboard statistics.
"""

from flask import jsonify

from app.api import api_bp
from app.api.auth import token_required
from app.models import Invoice, Receipt, User
from app.utils.datetime_utils import utcnow_aware


@api_bp.route("/dashboard/stats", methods=["GET"])
@token_required
def dashboard_stats(current_user: User):
    """
    Summary statistics.
    Admins get global numbers; workers get their own.
    """
    today = utcnow_aware().date()

    if current_user.role == "admin":
        invoices = list(Invoice.objects())
        receipts_count = Receipt.objects.count()
        workers_count = User.objects(role="worker", status="active").count()
    else:
        invoices = list(Invoice.objects(user_id=current_user.id))
        my_inv_ids = [i.id for i in invoices]
        receipts_count = Receipt.objects(invoice_id__in=my_inv_ids).count() if my_inv_ids else 0
        workers_count = None

    active_invoices = [i for i in invoices if (i.status or "").lower() != "void"]
    paid = [i for i in active_invoices if (i.status or "").lower() == "paid"]
    pending = [i for i in active_invoices if (i.status or "").lower() in ("sent", "pending", "partial")]

    stats = {
        "total_invoices": len(active_invoices),
        "paid_invoices": len(paid),
        "pending_invoices": len(pending),
        "total_revenue": round(sum((i.paid_minor or 0) for i in active_invoices) / 100.0, 2),
        "pending_amount": round(sum(i.balance_minor for i in pending) / 100.0, 2),
        "total_receipts": receipts_count,
        "invoices_today": sum(
            1 for i in active_invoices if i.date_created and i.date_created.date() == today
        ),
    }

    if workers_count is not None:
        stats["active_workers"] = workers_count

    return jsonify(stats)
