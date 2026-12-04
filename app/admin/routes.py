"""
Admin and shared list routes — dashboard, invoices, payments, reports, activity log, team, settings.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import timedelta

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from mongoengine.queryset.visitor import Q

from app.models import AuditLog, Customer, Invoice, PasswordResetRequest, Receipt, User
from app.services import report_service
from app.services.audit_service import log as audit_log
from app.utils.datetime_utils import ensure_aware, utcnow_aware
from app.utils.decorators import admin_required

admin_bp = Blueprint("admin", __name__)


# --------------------------------------------------------------------------
# Global Search (HTMX top bar)
# --------------------------------------------------------------------------
@admin_bp.route("/search")
@login_required
def global_search():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return ""

    pat = re.compile(re.escape(q), re.IGNORECASE)
    customers = list(
        Customer.objects(status="active")
        .filter(Q(display_name=pat) | Q(customer_number=pat) | Q(phone=pat) | Q(email=pat))
        .limit(4)
    )
    inv_q = Invoice.objects(Q(invoice_number=pat) | Q(client_name=pat) | Q(client_phone=pat))
    if current_user.role != "admin":
        inv_q = inv_q.filter(user_id=current_user.id)
    invoices = list(inv_q.order_by("-date_created").limit(4))

    rec_q = Receipt.objects(Q(receipt_number=pat) | Q(reference=pat))
    if current_user.role != "admin":
        my_ids = [i.id for i in Invoice.objects(user_id=current_user.id).only("id")]
        rec_q = rec_q.filter(invoice_id__in=my_ids)
    receipts = list(rec_q.order_by("-payment_date").limit(4))

    return render_template(
        "components/global_search_results.html",
        q=q,
        customers=customers,
        invoices=invoices,
        receipts=receipts,
    )


# --------------------------------------------------------------------------
# Dashboard (W2)
# --------------------------------------------------------------------------
@admin_bp.route("/dashboard")
@login_required
@admin_required
def dashboard():
    data = report_service.get_dashboard_data(user_id=None)
    return render_template(
        "dashboard.html",
        user=current_user,
        is_admin_view=True,
        data=data,
    )


# --------------------------------------------------------------------------
# Unified Invoices & Payments Lists (W3, W11)
# --------------------------------------------------------------------------
@admin_bp.route("/invoices")
@login_required
def invoices_list():
    """Unified invoices list (admin sees all, worker sees own)."""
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
        is_admin_view=(current_user.role == "admin"),
        list_endpoint="admin.invoices_list",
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


@admin_bp.route("/payments")
@login_required
def payments_list():
    """Unified payments (receipts) list (admin sees all, worker sees own)."""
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
        is_admin_view=(current_user.role == "admin"),
        list_endpoint="admin.payments_list",
        filters={
            "q": request.args.get("q", ""),
            "method": request.args.get("method", ""),
            "date_from": request.args.get("date_from", ""),
            "date_to": request.args.get("date_to", ""),
        },
        **res,
    )


@admin_bp.route("/receipts")
@login_required
@admin_required
def receipts_list():
    """Legacy /receipts URL serving the unified payments list."""
    return payments_list()


# --------------------------------------------------------------------------
# Activity Log (W16) + legacy /document-logs & /logs redirects
# --------------------------------------------------------------------------
@admin_bp.route("/activity")
@login_required
@admin_required
def activity_log():
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (ValueError, TypeError):
        page = 1

    actor_id = request.args.get("actor", "")
    action_type = request.args.get("type", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")

    res = report_service.query_activity_page(
        actor_id=actor_id,
        action_type=action_type,
        date_from=date_from,
        date_to=date_to,
        page=page,
        per_page=25,
    )
    actors = list(User.objects().only("id", "full_name", "worker_id").order_by("full_name"))
    return render_template(
        "activity_log.html",
        user=current_user,
        actors=actors,
        filters={
            "actor": actor_id,
            "type": action_type,
            "date_from": date_from,
            "date_to": date_to,
        },
        **res,
    )


@admin_bp.route("/document-logs")
@login_required
@admin_required
def document_logs():
    return redirect(url_for("admin.activity_log"))


@admin_bp.route("/logs")
@login_required
@admin_required
def logs():
    return redirect(url_for("admin.activity_log"))


# --------------------------------------------------------------------------
# Team (W14) — merges User Management + Password Resets as tabs
# --------------------------------------------------------------------------
def _cleanup_expired_codes() -> None:
    """Clear expired unused activation/reset codes and close stale requests."""
    now = utcnow_aware()
    users_with_codes = User.objects(activation_code_hash__ne=None)
    for u in users_with_codes:
        exp = ensure_aware(u.activation_expires_at)
        verified_until = ensure_aware(getattr(u, "activation_verified_until", None))
        code_expired = not exp or exp < now
        step2_active = verified_until is not None and verified_until >= now
        if code_expired and not step2_active:
            u.clear_activation_code()
            u.save()
            PasswordResetRequest.objects(user_id=u.id, status="approved").delete()

    for req in PasswordResetRequest.objects(status="approved"):
        u = User.objects(id=req.user_id).first()
        if not u or not u.activation_code_hash:
            req.delete()


def _render_team_page(active_tab: str = "members"):
    _cleanup_expired_codes()
    all_users = list(User.objects().order_by("full_name"))
    inv_stats = report_service.get_user_invoice_stats()
    users_data = []
    for u in all_users:
        st = inv_stats.get(str(u.id), {})
        users_data.append({
            "user": u,
            "invoice_count": st.get("invoice_count", 0),
            "revenue_minor": st.get("revenue_minor", 0),
        })

    requests_list = list(
        PasswordResetRequest.objects(status__in=["pending", "approved"]).order_by("-date_requested")
    )
    stats = {
        "total_users": len(all_users),
        "active_users": sum(1 for u in all_users if u.status == "active"),
        "invited_users": sum(1 for u in all_users if u.status == "invited"),
        "pending_requests": sum(1 for r in requests_list if r.status == "pending"),
    }
    last_code = session.pop("last_issued_code", None)
    return render_template(
        "team.html",
        user=current_user,
        active_tab=active_tab,
        users=users_data,
        requests=requests_list,
        stats=stats,
        last_issued_code=last_code,
    )


@admin_bp.route("/team")
@login_required
@admin_required
def team_list():
    tab = request.args.get("tab", "members")
    if tab not in ("members", "requests"):
        tab = "members"
    return _render_team_page(active_tab=tab)


@admin_bp.route("/user-management")
@login_required
@admin_required
def user_management():
    return _render_team_page(active_tab="members")


@admin_bp.route("/password-requests")
@login_required
@admin_required
def password_requests():
    return _render_team_page(active_tab="requests")


@admin_bp.route("/edit-user/<user_id>", methods=["GET", "POST"])
@login_required
@admin_required
def edit_user(user_id):
    try:
        user_to_edit = User.objects(id=user_id).first()
    except Exception:
        user_to_edit = None
    if not user_to_edit:
        flash("User not found.", "error")
        return redirect(url_for("admin.team_list"))

    if request.method == "POST":
        old_role = user_to_edit.role
        user_to_edit.full_name = request.form.get("full_name", user_to_edit.full_name).strip()
        user_to_edit.position = request.form.get("position", "").strip() or None
        user_to_edit.location = request.form.get("location", "").strip() or None
        user_to_edit.nationality = request.form.get("nationality", "").strip() or None
        user_to_edit.role = request.form.get("role", user_to_edit.role)

        if "image" in request.files:
            file = request.files["image"]
            if file and file.filename:
                from app.services.storage_service import upload_profile_image
                new_image_path, new_file_id = upload_profile_image(
                    file_storage=file,
                    worker_id=user_to_edit.worker_id,
                    old_file_id=getattr(user_to_edit, "image_file_id", None),
                )
                if new_image_path:
                    user_to_edit.image_path = new_image_path
                    if new_file_id:
                        user_to_edit.image_file_id = new_file_id

        new_password = (request.form.get("password") or "").strip()
        if new_password:
            user_to_edit.set_password(new_password)

        user_to_edit.save()
        if old_role != user_to_edit.role:
            audit_log(
                current_user,
                "user.role_changed",
                "user",
                user_to_edit.id,
                f"Changed role of {user_to_edit.full_name} ({user_to_edit.worker_id}) from {old_role} to {user_to_edit.role}",
            )
        flash("User updated successfully")
        return redirect(url_for("admin.team_list"))

    return render_template("edit_user.html", user=current_user, edit_user=user_to_edit)


@admin_bp.route("/deactivate-user/<user_id>", methods=["POST"])
@login_required
@admin_required
def deactivate_user(user_id):
    try:
        target = User.objects(id=user_id).first()
    except Exception:
        target = None
    if not target:
        flash("User not found.", "error")
        return redirect(url_for("admin.team_list"))
    if str(target.id) == str(current_user.id):
        flash("You cannot deactivate your own account.", "error")
        return redirect(url_for("admin.team_list"))

    target.status = "deactivated"
    target.clear_activation_code()
    target.save()
    audit_log(
        current_user,
        "user.deactivated",
        "user",
        target.id,
        f"Deactivated team member {target.full_name} ({target.worker_id})",
    )
    flash(f"{target.full_name} has been deactivated.")
    return redirect(url_for("admin.team_list"))


@admin_bp.route("/reactivate-user/<user_id>", methods=["POST"])
@login_required
@admin_required
def reactivate_user(user_id):
    try:
        target = User.objects(id=user_id).first()
    except Exception:
        target = None
    if not target:
        flash("User not found.", "error")
        return redirect(url_for("admin.team_list"))

    target.status = "active" if target.password_hash else "invited"
    target.save()
    audit_log(
        current_user,
        "user.reactivated",
        "user",
        target.id,
        f"Reactivated team member {target.full_name} ({target.worker_id})",
    )
    flash(f"{target.full_name} has been reactivated.")
    return redirect(url_for("admin.team_list"))


@admin_bp.route("/delete-user/<user_id>", methods=["POST"])
@login_required
@admin_required
def delete_user(user_id):
    try:
        user_to_delete = User.objects(id=user_id).first()
    except Exception:
        user_to_delete = None

    if not user_to_delete:
        flash("User not found.", "error")
        return redirect(url_for("admin.team_list"))

    if str(user_to_delete.id) == str(current_user.id):
        flash("You cannot delete your own account.", "error")
        return redirect(url_for("admin.edit_user", user_id=user_id))

    # B8: Never hard-delete users who own documents; soft-deactivate instead.
    if Invoice.objects(user_id=user_to_delete.id).count() > 0:
        user_to_delete.status = "deactivated"
        user_to_delete.clear_activation_code()
        user_to_delete.save()
        audit_log(
            current_user,
            "user.deactivated",
            "user",
            user_to_delete.id,
            f"Deactivated {user_to_delete.full_name} ({user_to_delete.worker_id}) because they own invoices",
        )
        flash(f"{user_to_delete.full_name} owns invoices and was deactivated instead of deleted.")
        return redirect(url_for("admin.team_list"))

    user_name = user_to_delete.full_name
    user_to_delete.delete()
    flash(f"User {user_name} has been deleted successfully.")
    return redirect(url_for("admin.team_list"))


# --------------------------------------------------------------------------
# Reports (W13)
# --------------------------------------------------------------------------
@admin_bp.route("/reports")
@login_required
@admin_required
def reports():
    """Financial analytics with aggregation pipelines and receivables ageing."""
    now = utcnow_aware()
    try:
        selected_year = int(request.args.get("year") or now.year)
    except (ValueError, TypeError):
        selected_year = now.year

    raw_month = (request.args.get("month") or "").strip()
    selected_month = None
    if raw_month:
        try:
            m = int(raw_month)
            if 1 <= m <= 12:
                selected_month = m
        except (ValueError, TypeError):
            selected_month = None

    data = report_service.get_reports_data(selected_year, selected_month)
    return render_template(
        "reports.html",
        user=current_user,
        data=data,
        monthly_labels=json.dumps(data["charts"]["month_names"]),
        monthly_invoiced=json.dumps(data["charts"]["monthly_invoiced"]),
        monthly_collected=json.dumps(data["charts"]["monthly_collected"]),
        ageing_labels=json.dumps(data["charts"]["ageing_labels"]),
        ageing_values=json.dumps(data["charts"]["ageing_values"]),
    )


# --------------------------------------------------------------------------
# Settings (W15)
# --------------------------------------------------------------------------
@admin_bp.route("/settings", methods=["GET", "POST"])
@login_required
@admin_required
def settings():
    from app.services.settings_service import get_settings, update_settings_from_form
    from app.services.numbering import peek_next_invoice_number

    if request.method == "POST":
        update_settings_from_form(request.form, request.files)
        audit_log(
            current_user,
            "settings.updated",
            "settings",
            summary="Updated business and invoicing settings",
        )
        flash("Settings saved.")
        tab = request.form.get("tab") or "business"
        return redirect(url_for("admin.settings", tab=tab))

    settings_doc = get_settings()
    cloudinary_ok = bool(
        current_app.config.get("CLOUDINARY_CLOUD_NAME")
        and current_app.config.get("CLOUDINARY_API_KEY")
        and current_app.config.get("CLOUDINARY_API_SECRET")
    )
    email_provider = (
        "sendgrid"
        if (current_app.config.get("SENDGRID_API_KEY") or "").strip()
        else ("smtp" if (current_app.config.get("MAIL_SERVER") or "").strip() else "dry_run")
    )
    system_info = {
        "total_invoices": Invoice.objects.count(),
        "total_receipts": Receipt.objects.count(),
        "total_users": User.objects.count(),
        "cloudinary_configured": cloudinary_ok,
        "email_provider": email_provider,
        "db_connected": bool(current_app.config.get("DB_INITIALIZED")),
        "next_invoice_number": peek_next_invoice_number(),
    }
    active_tab = request.args.get("tab", "business")
    return render_template(
        "settings.html",
        user=current_user,
        system_info=system_info,
        settings_doc=settings_doc,
        active_tab=active_tab,
    )


# --------------------------------------------------------------------------
# Password Reset Request Management & 6-Digit One-Time Code Generation
# --------------------------------------------------------------------------
def _issue_six_digit_code(target_user: User) -> tuple[str, int]:
    """Generate and store a hashed 6-digit single-use reset code (5-min default TTL)."""
    code = f"{secrets.randbelow(900000) + 100000}"
    ttl_minutes = current_app.config.get("RESET_CODE_TTL_MINUTES", 5)
    expires_at = utcnow_aware() + timedelta(minutes=ttl_minutes)
    target_user.set_activation_code(code, expires_at, kind="reset")
    target_user.must_reset_password = True
    target_user.save()
    return code, ttl_minutes


@admin_bp.route("/generate-otp/<request_id>", methods=["POST"])
@login_required
@admin_required
def generate_otp(request_id):
    """Generate a 6-digit hashed one-time code for a requested password reset."""
    req = PasswordResetRequest.objects(id=request_id).first()
    if not req:
        flash("Password reset request not found.", "error")
        return redirect(url_for("admin.team_list", tab="requests"))

    target_user = User.objects(id=req.user_id).first()
    if not target_user or target_user.status == "deactivated":
        flash("Target employee account not found or deactivated.", "error")
        return redirect(url_for("admin.team_list", tab="requests"))

    code, ttl_minutes = _issue_six_digit_code(target_user)

    req.otp_code = None  # Never store plaintext code
    req.status = "approved"
    req.date_approved = utcnow_aware()
    req.save()

    AuditLog(
        actor_id=current_user.id,
        action="user.reset_code_issued",
        entity_type="user",
        entity_id=target_user.id,
        summary=f"Issued 6-digit reset code for {target_user.full_name} ({target_user.worker_id})",
    ).save()

    session["last_issued_code"] = {
        "full_name": target_user.full_name,
        "worker_id": target_user.worker_id,
        "code": code,
        "kind": "reset",
        "ttl_label": f"{ttl_minutes} minutes",
    }
    flash(
        f"One-Time Code for {target_user.full_name} ({target_user.worker_id}): {code}. Valid for {ttl_minutes} minutes and shown once."
    )
    return redirect(url_for("admin.team_list", tab="requests"))


@admin_bp.route("/generate-user-otp/<user_id>", methods=["POST"])
@login_required
@admin_required
def generate_user_otp(user_id):
    """Directly generate a 6-digit reset code for an employee."""
    target_user = User.objects(id=user_id).first()
    if not target_user or target_user.status == "deactivated":
        flash("User not found or deactivated.", "error")
        return redirect(request.referrer or url_for("admin.team_list"))

    code, ttl_minutes = _issue_six_digit_code(target_user)

    PasswordResetRequest.objects(user_id=target_user.id).delete()
    PasswordResetRequest(
        user_id=target_user.id,
        worker_id=target_user.worker_id,
        full_name=target_user.full_name,
        otp_code=None,
        status="approved",
        date_requested=utcnow_aware(),
        date_approved=utcnow_aware(),
    ).save()

    AuditLog(
        actor_id=current_user.id,
        action="user.reset_code_issued",
        entity_type="user",
        entity_id=target_user.id,
        summary=f"Issued 6-digit code for {target_user.full_name} ({target_user.worker_id})",
    ).save()

    session["last_issued_code"] = {
        "full_name": target_user.full_name,
        "worker_id": target_user.worker_id,
        "code": code,
        "kind": "reset",
        "ttl_label": f"{ttl_minutes} minutes",
    }
    flash(
        f"One-Time Code for {target_user.full_name} ({target_user.worker_id}): {code}. Valid for {ttl_minutes} minutes and shown once."
    )
    return redirect(request.referrer or url_for("admin.team_list"))


@admin_bp.route("/cancel-otp/<request_id>", methods=["POST"])
@login_required
@admin_required
def cancel_otp(request_id):
    """Cancel or dismiss an employee's password reset request (and revoke any active code)."""
    req = PasswordResetRequest.objects(id=request_id).first()
    if req:
        was_approved = req.status == "approved"
        target_user = User.objects(id=req.user_id).first()
        if target_user:
            target_user.clear_activation_code()
            target_user.must_reset_password = False
            target_user.save()
        req.delete()
        if was_approved:
            audit_log(
                current_user,
                "user.reset_code_revoked",
                "user",
                target_user.id if target_user else None,
                f"Revoked active reset code for {req.full_name or req.worker_id} ({req.worker_id})",
            )
            flash(f"Reset code for {req.full_name or req.worker_id} has been revoked and the request dismissed.")
        else:
            flash(f"Password reset request for {req.full_name or req.worker_id} has been dismissed.")

    return redirect(url_for("admin.team_list", tab="requests"))
