"""
Service catalog and recurring invoice schedule routes.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import Customer, InvoiceItem, RecurringSchedule, ServiceItem
from app.services import recurring_service
from app.services.audit_service import log as audit_log
from app.utils.datetime_utils import utcnow_aware
from app.utils.money import from_minor, to_minor
from app.utils.permissions import roles_required

catalog_bp = Blueprint("catalog", __name__, url_prefix="/catalog")


@catalog_bp.route("", methods=["GET"])
@catalog_bp.route("/", methods=["GET"])
@login_required
def list_catalog():
    items = list(ServiceItem.objects().order_by("-active", "name"))
    schedules = list(RecurringSchedule.objects().order_by("-active", "next_run_date"))
    cust_ids = [s.customer_id for s in schedules if s.customer_id]
    customers_map = {str(c.id): c for c in Customer.objects(id__in=cust_ids)} if cust_ids else {}
    customers = list(Customer.objects(status="active").only("id", "display_name", "customer_number").order_by("display_name"))
    return render_template(
        "catalog/list.html",
        user=current_user,
        items=items,
        schedules=schedules,
        customers_map=customers_map,
        customers=customers,
        today_str=utcnow_aware().strftime("%Y-%m-%d"),
    )


@catalog_bp.route("/items.json", methods=["GET"])
@login_required
def items_json():
    items = list(ServiceItem.objects(active=True).order_by("name"))
    return jsonify({
        "items": [
            {
                "id": str(it.id),
                "name": it.name,
                "description": it.description or it.name,
                "unit_price": float(from_minor(it.default_unit_price_minor or 0)),
                "unit_price_minor": it.default_unit_price_minor or 0,
                "unit": it.unit or "item",
            }
            for it in items
        ]
    })


@catalog_bp.route("/new", methods=["POST"])
@login_required
@roles_required("admin")
def create_item():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Service name is required.", "error")
        return redirect(url_for("catalog.list_catalog"))
    try:
        price_minor = to_minor(request.form.get("unit_price") or 0)
    except ValueError:
        flash("Invalid unit price.", "error")
        return redirect(url_for("catalog.list_catalog"))

    item = ServiceItem(
        name=name[:120],
        description=(request.form.get("description") or "").strip()[:255] or None,
        default_unit_price_minor=max(0, price_minor),
        unit=(request.form.get("unit") or "item").strip()[:40] or "item",
        active=True,
        created_by=current_user.id,
    ).save()
    audit_log(current_user, "catalog.item_created", "catalog", item.id, f"Added service '{item.name}' to catalog")
    flash(f"Added '{item.name}' to services catalog.")
    return redirect(url_for("catalog.list_catalog"))


@catalog_bp.route("/<item_id>/toggle", methods=["POST"])
@login_required
@roles_required("admin")
def toggle_item(item_id):
    item = ServiceItem.objects(id=item_id).first()
    if item:
        item.active = not bool(item.active)
        item.updated_at = utcnow_aware()
        item.save()
        flash(f"{'Activated' if item.active else 'Archived'} service '{item.name}'.")
    return redirect(url_for("catalog.list_catalog"))


@catalog_bp.route("/recurring/new", methods=["POST"])
@login_required
@roles_required("admin")
def create_recurring():
    title = (request.form.get("title") or "").strip()
    customer_id = (request.form.get("customer_id") or "").strip()
    desc = (request.form.get("item_description") or "").strip()
    if not title or not customer_id or not desc:
        flash("Title, customer, and line item description are required.", "error")
        return redirect(url_for("catalog.list_catalog"))

    cust = Customer.objects(id=customer_id).first()
    if not cust:
        flash("Customer not found.", "error")
        return redirect(url_for("catalog.list_catalog"))

    try:
        qty = Decimal(str(request.form.get("item_quantity") or "1"))
        if qty <= 0:
            raise ValueError("Quantity must be positive")
        price_minor = to_minor(request.form.get("item_price") or 0)
        next_dt = datetime.strptime(request.form.get("next_run_date") or utcnow_aware().strftime("%Y-%m-%d"), "%Y-%m-%d")
    except (ValueError, InvalidOperation):
        flash("Invalid quantity, price, or date.", "error")
        return redirect(url_for("catalog.list_catalog"))

    freq = (request.form.get("frequency") or "monthly").strip().lower()
    if freq not in ("monthly", "yearly"):
        freq = "monthly"

    item = InvoiceItem(description=desc[:200], quantity=qty, unit_price_minor=price_minor)
    item.clean()

    sched = RecurringSchedule(
        title=title[:120],
        customer_id=cust.id,
        created_by=current_user.id,
        frequency=freq,
        next_run_date=next_dt,
        auto_send=(request.form.get("auto_send") == "1"),
        payment_plan=request.form.get("payment_plan") or "70/30",
        items=[item],
        active=True,
    ).save()
    audit_log(current_user, "recurring.created", "recurring", sched.id, f"Created {freq} recurring schedule '{sched.title}' for {cust.display_name}")
    flash(f"Recurring schedule '{sched.title}' created.")
    return redirect(url_for("catalog.list_catalog"))


@catalog_bp.route("/recurring/<sched_id>/toggle", methods=["POST"])
@login_required
@roles_required("admin")
def toggle_recurring(sched_id):
    sched = RecurringSchedule.objects(id=sched_id).first()
    if sched:
        sched.active = not bool(sched.active)
        sched.save()
        flash(f"{'Resumed' if sched.active else 'Paused'} recurring schedule '{sched.title}'.")
    return redirect(url_for("catalog.list_catalog"))


@catalog_bp.route("/recurring/<sched_id>/run", methods=["POST"])
@login_required
@roles_required("admin")
def run_recurring_now(sched_id):
    sched = RecurringSchedule.objects(id=sched_id).first()
    if not sched:
        flash("Schedule not found.", "error")
        return redirect(url_for("catalog.list_catalog"))
    inv = recurring_service.run_schedule_once(sched, actor=current_user)
    if inv:
        flash(f"Generated invoice {inv.invoice_number} from '{sched.title}'.")
        return redirect(url_for("invoices.view", invoice_id=inv.id))
    flash("Could not generate invoice for this schedule.", "error")
    return redirect(url_for("catalog.list_catalog"))
