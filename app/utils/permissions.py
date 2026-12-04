"""
Centralised RBAC and object-level permission helpers.
"""

from functools import wraps

from flask import abort, flash, jsonify, redirect, request, url_for
from flask_login import current_user


def is_admin(user) -> bool:
    return bool(user and getattr(user, "is_authenticated", False) and getattr(user, "role", None) == "admin")


def can_view_invoice(user, invoice) -> bool:
    if not user or not getattr(user, "is_authenticated", False) or not invoice:
        return False
    return is_admin(user) or str(invoice.user_id) == str(user.id)


def can_edit_invoice(user, invoice) -> bool:
    if not can_view_invoice(user, invoice):
        return False
    status = (getattr(invoice, "status", "") or "").lower()
    paid_minor = getattr(invoice, "paid_minor", 0) or 0
    if status in ("paid", "partial", "void") or paid_minor > 0:
        return False
    return True


def can_record_payment(user, invoice) -> bool:
    if not can_view_invoice(user, invoice):
        return False
    status = (getattr(invoice, "status", "") or "").lower()
    return status not in ("paid", "void")


def can_delete_invoice(user, invoice) -> bool:
    if not can_view_invoice(user, invoice):
        return False
    status = (getattr(invoice, "status", "") or "").lower()
    paid_minor = getattr(invoice, "paid_minor", 0) or 0
    if status in ("paid", "partial") or paid_minor > 0:
        return False
    return True


def can_void_invoice(user, invoice) -> bool:
    if not is_admin(user) or not invoice:
        return False
    status = (getattr(invoice, "status", "") or "").lower()
    return status != "void"


def can_manage_customers_admin(user) -> bool:
    """Archive, merge, import, export customers are admin-only."""
    return is_admin(user)


def roles_required(*roles):
    """Restrict a Flask route to users whose role is in *roles*."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required"}), 401
                return redirect(url_for("auth.login"))
            if current_user.role not in roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Access denied"}), 403
                flash("You do not have permission to access this resource.", "error")
                return abort(403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator
