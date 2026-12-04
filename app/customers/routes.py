"""
CRM customer routes — list, search picker, drawer create/edit, 360° profile,
notes, archive/restore, merge wizard, CSV import, legacy migration trigger.
"""

import json
import re
from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app.models import Customer, Invoice, Receipt
from app.services import customer_service
from app.services.customer_service import CustomerValidationError
from app.utils.permissions import roles_required

customers_bp = Blueprint("customers", __name__, url_prefix="/customers")


def _get_customer(customer_id):
    try:
        return Customer.objects(id=customer_id).first()
    except Exception:
        return None


# --------------------------------------------------------------------------
# List
# --------------------------------------------------------------------------
@customers_bp.route("", methods=["GET"])
@login_required
def list_customers():
    q = (request.args.get("q") or "").strip()
    tag = (request.args.get("tag") or "").strip().lower()
    status = (request.args.get("status") or "active").strip().lower()
    owing_only = request.args.get("owing") == "1"
    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (ValueError, TypeError):
        page = 1
    per_page = 25

    query = Customer.objects()
    if status in ("active", "archived"):
        query = query.filter(status=status)
    if tag:
        query = query.filter(tags=tag)
    if q:
        escaped = re.escape(q)
        query = query.filter(
            __raw__={
                "$or": [
                    {"display_name": {"$regex": escaped, "$options": "i"}},
                    {"company_name": {"$regex": escaped, "$options": "i"}},
                    {"email": {"$regex": escaped, "$options": "i"}},
                    {"phone": {"$regex": escaped, "$options": "i"}},
                    {"customer_number": {"$regex": escaped, "$options": "i"}},
                ]
            }
        )

    all_matching = list(query.order_by("-updated_at"))
    stats_map = customer_service.get_customer_stats([c.id for c in all_matching])

    if owing_only:
        all_matching = [c for c in all_matching if stats_map.get(str(c.id), {}).get("owing", 0) > 0]

    total = len(all_matching)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    customers = all_matching[(page - 1) * per_page : page * per_page]

    all_tags = sorted({t for c in Customer.objects(status="active").only("tags") for t in (c.tags or [])})
    dup_pair = customer_service.find_duplicate_pair(all_matching)
    has_unlinked_invoices = Invoice.objects(customer_id=None).count() > 0

    return render_template(
        "customers/list.html",
        customers=customers,
        stats_map=stats_map,
        all_tags=all_tags,
        dup_pair=dup_pair,
        has_unlinked_invoices=has_unlinked_invoices,
        q=q,
        current_tag=tag,
        current_status=status,
        owing_only=owing_only,
        page=page,
        total_pages=total_pages,
        total=total,
        open_new=request.args.get("new") == "1",
    )


# --------------------------------------------------------------------------
# HTMX Picker Search
# --------------------------------------------------------------------------
@customers_bp.route("/search", methods=["GET"])
@login_required
def search():
    q = (request.args.get("q") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit", 8)), 1), 25)
    except (ValueError, TypeError):
        limit = 8

    matches = customer_service.search_customers(q, limit=limit)
    return render_template("customers/_picker_results.html", customers=matches, q=q)


# --------------------------------------------------------------------------
# HTMX Duplicate Warning Check
# --------------------------------------------------------------------------
@customers_bp.route("/check-duplicate", methods=["GET"])
@login_required
def check_duplicate():
    display_name = (request.args.get("display_name") or "").strip()
    email = (request.args.get("email") or "").strip()
    phone = (request.args.get("phone") or "").strip()
    exclude_id = (request.args.get("exclude_id") or "").strip() or None

    dups = customer_service.find_duplicates(
        display_name=display_name,
        email=email,
        phone=phone,
        exclude_id=exclude_id,
        limit=3,
    )
    return render_template("customers/_duplicate_warning.html", duplicates=dups)


# --------------------------------------------------------------------------
# Create Customer (drawer or full form)
# --------------------------------------------------------------------------
@customers_bp.route("/new", methods=["GET", "POST"])
@login_required
def create_customer():
    if request.method == "GET":
        prefill_name = (request.args.get("name") or "").strip()
        return render_template(
            "customers/_drawer.html",
            customer=None,
            prefill_name=prefill_name,
            from_picker=request.args.get("picker") == "1",
        )

    is_json_or_htmx = request.is_json or request.headers.get("HX-Request") == "true" or request.args.get("format") == "json"
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()

    try:
        cust = customer_service.create_customer(data, current_user, ignore_duplicates=True)
    except CustomerValidationError as exc:
        if is_json_or_htmx:
            return jsonify({"error": str(exc)}), 400
        flash(str(exc), "error")
        return redirect(url_for("customers.list_customers"))

    if request.is_json or request.args.get("format") == "json":
        return jsonify({
            "id": str(cust.id),
            "customer_number": cust.customer_number,
            "display_name": cust.display_name,
            "email": cust.email or "",
            "phone": cust.phone or "",
            "address": cust.full_address,
            "tin": cust.tin or "",
            "default_tax_rate_bp": cust.default_tax_rate_bp,
            "default_payment_plan": cust.default_payment_plan or "",
            "default_due_in_days": cust.default_due_in_days,
        }), 201

    flash(f"Customer {cust.display_name} ({cust.customer_number}) added.")
    return redirect(url_for("customers.profile", customer_id=cust.id))


# --------------------------------------------------------------------------
# Customer 360° Profile
# --------------------------------------------------------------------------
@customers_bp.route("/<customer_id>", methods=["GET"])
@login_required
def profile(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        flash("Customer not found.", "error")
        return redirect(url_for("customers.list_customers"))

    inv_query = Invoice.objects(customer_id=cust.id).order_by("-date_created")
    if current_user.role != "admin":
        inv_query = inv_query.filter(user_id=current_user.id)
    invoices = list(inv_query)

    inv_ids = [i.id for i in invoices]
    payments = list(Receipt.objects(invoice_id__in=inv_ids).order_by("-payment_date")) if inv_ids else []
    inv_by_id = {str(i.id): i for i in invoices}

    stats_map = customer_service.get_customer_stats([cust.id])
    stats = stats_map.get(str(cust.id), {"invoice_count": 0, "billed": 0.0, "paid": 0.0, "owing": 0.0})
    active_tab = request.args.get("tab", "invoices")

    return render_template(
        "customers/profile.html",
        customer=cust,
        invoices=invoices,
        payments=payments,
        inv_by_id=inv_by_id,
        stats=stats,
        active_tab=active_tab,
    )


# --------------------------------------------------------------------------
# JSON / Builder helpers
# --------------------------------------------------------------------------
@customers_bp.route("/<customer_id>/info", methods=["GET"])
@login_required
def customer_info(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        return jsonify({"error": "Customer not found"}), 404
    last_inv = Invoice.objects(customer_id=cust.id, status__ne="void").order_by("-date_created").first()
    open_count = Invoice.objects(customer_id=cust.id, status__in=["Pending", "draft", "sent", "partial"]).count()
    return jsonify({
        "id": str(cust.id),
        "customer_number": cust.customer_number,
        "display_name": cust.display_name,
        "company_name": cust.company_name or "",
        "email": cust.email or "",
        "phone": cust.phone or "",
        "address": cust.full_address,
        "tin": cust.tin or "",
        "default_tax_rate_bp": cust.default_tax_rate_bp,
        "default_payment_plan": cust.default_payment_plan or "",
        "default_due_in_days": cust.default_due_in_days,
        "last_invoice_date": last_inv.date_created.strftime("%d %b %Y") if last_inv and last_inv.date_created else None,
        "open_count": open_count,
    })


@customers_bp.route("/<customer_id>/last-items", methods=["GET"])
@login_required
def last_invoice_items(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        return jsonify({"items": []}), 404
    last_inv = (
        Invoice.objects(customer_id=cust.id, status__nin=["void", "Void"])
        .order_by("-date_created")
        .first()
    )
    if not last_inv:
        return jsonify({"items": []})

    items = []
    for item in last_inv.items or []:
        unit_price = getattr(item, "unit_price_minor", None)
        if unit_price is not None:
            price_val = round(unit_price / 100.0, 2)
        else:
            price_val = float(item.unit_price or 0.0)
        items.append({
            "description": item.description,
            "quantity": float(item.quantity),
            "unit_price": price_val,
        })
    return jsonify({"items": items, "invoice_number": last_inv.invoice_number})


# --------------------------------------------------------------------------
# Edit Customer
# --------------------------------------------------------------------------
@customers_bp.route("/<customer_id>/edit", methods=["GET", "POST"])
@login_required
def edit_customer(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        flash("Customer not found.", "error")
        return redirect(url_for("customers.list_customers"))

    if request.method == "GET":
        return render_template(
            "customers/_drawer.html",
            customer=cust,
            prefill_name="",
            from_picker=request.args.get("picker") == "1",
        )

    is_json_resp = request.is_json or request.args.get("format") == "json"
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    try:
        customer_service.update_customer(cust, data, current_user)
    except CustomerValidationError as exc:
        if is_json_resp:
            return jsonify({"error": str(exc)}), 400
        flash(str(exc), "error")
        return redirect(url_for("customers.profile", customer_id=cust.id))

    if is_json_resp:
        return jsonify({
            "id": str(cust.id),
            "customer_number": cust.customer_number,
            "display_name": cust.display_name,
            "email": cust.email or "",
            "phone": cust.phone or "",
            "address": cust.full_address,
            "tin": cust.tin or "",
            "default_tax_rate_bp": cust.default_tax_rate_bp,
            "default_payment_plan": cust.default_payment_plan or "",
            "default_due_in_days": cust.default_due_in_days,
        })
    flash("Customer updated.")
    return redirect(url_for("customers.profile", customer_id=cust.id))


# --------------------------------------------------------------------------
# Add Note
# --------------------------------------------------------------------------
@customers_bp.route("/<customer_id>/notes", methods=["POST"])
@login_required
def add_note(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        flash("Customer not found.", "error")
        return redirect(url_for("customers.list_customers"))

    text = request.form.get("text") or ""
    try:
        customer_service.add_note(cust, text, current_user)
        flash("Note added.")
    except CustomerValidationError as exc:
        flash(str(exc), "error")

    return redirect(url_for("customers.profile", customer_id=cust.id, tab="notes"))


# --------------------------------------------------------------------------
# Archive / Restore (Admin only -> 403 for workers)
# --------------------------------------------------------------------------
@customers_bp.route("/<customer_id>/archive", methods=["POST"])
@login_required
@roles_required("admin")
def archive_customer(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        flash("Customer not found.", "error")
        return redirect(url_for("customers.list_customers"))

    customer_service.archive_customer(cust, current_user)
    flash(f"Archived {cust.display_name}.")
    return redirect(url_for("customers.list_customers"))


@customers_bp.route("/<customer_id>/restore", methods=["POST"])
@login_required
@roles_required("admin")
def restore_customer(customer_id):
    cust = _get_customer(customer_id)
    if not cust:
        flash("Customer not found.", "error")
        return redirect(url_for("customers.list_customers"))

    customer_service.restore_customer(cust, current_user)
    flash(f"Restored {cust.display_name}.")
    return redirect(url_for("customers.profile", customer_id=cust.id))


# --------------------------------------------------------------------------
# Merge Wizard (Admin only -> 403 for workers)
# --------------------------------------------------------------------------
@customers_bp.route("/merge", methods=["GET", "POST"])
@login_required
@roles_required("admin")
def merge():
    if request.method == "POST":
        keep_id = request.form.get("keep_id")
        drop_id = request.form.get("drop_id")
        keep = _get_customer(keep_id)
        drop = _get_customer(drop_id)
        if not keep or not drop:
            flash("Please select two valid customers to merge.", "error")
            return redirect(url_for("customers.merge"))

        field_choices = {
            "display_name": request.form.get("choice_display_name", "keep"),
            "email": request.form.get("choice_email", "keep"),
            "phone": request.form.get("choice_phone", "keep"),
            "address_line": request.form.get("choice_address", "keep"),
            "tin": request.form.get("choice_tin", "keep"),
        }
        try:
            _, moved = customer_service.merge_customers(keep, drop, field_choices, current_user)
            flash(f"Merged {drop.display_name} into {keep.display_name} ({moved} invoices moved).")
            return redirect(url_for("customers.profile", customer_id=keep.id))
        except CustomerValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("customers.merge"))

    active_customers = list(Customer.objects(status="active").order_by("display_name"))
    keep_id = request.args.get("keep") or (str(active_customers[0].id) if len(active_customers) > 0 else "")
    drop_id = request.args.get("drop") or (str(active_customers[1].id) if len(active_customers) > 1 else "")
    keep_c = _get_customer(keep_id) if keep_id else None
    drop_c = _get_customer(drop_id) if drop_id else None
    drop_invoice_count = Invoice.objects(customer_id=drop_c.id).count() if drop_c else 0

    return render_template(
        "customers/merge.html",
        customers=active_customers,
        keep_c=keep_c,
        drop_c=drop_c,
        drop_invoice_count=drop_invoice_count,
    )


# --------------------------------------------------------------------------
# CSV Import (Admin only -> 403 for workers)
# --------------------------------------------------------------------------
@customers_bp.route("/import", methods=["GET", "POST"])
@login_required
@roles_required("admin")
def import_csv():
    if request.method == "POST":
        action = request.form.get("action") or "preview"
        if action == "commit":
            rows_json = request.form.get("rows_json") or "[]"
            rows = json.loads(rows_json)
            created = 0
            skipped = 0
            for idx, r in enumerate(rows):
                if r.get("error"):
                    skipped += 1
                    continue
                if request.form.get(f"skip_row_{idx}") == "1":
                    skipped += 1
                    continue
                try:
                    customer_service.create_customer(r, current_user, ignore_duplicates=True)
                    created += 1
                except CustomerValidationError:
                    skipped += 1
            flash(f"Imported {created} customer(s); skipped {skipped}.")
            return redirect(url_for("customers.list_customers"))

        file = request.files.get("csv_file")
        if not file or not file.filename:
            flash("Please choose a CSV file to upload.", "error")
            return render_template("customers/import.html", preview_rows=None)

        raw_text = file.read().decode("utf-8-sig", errors="replace")
        preview_rows = customer_service.parse_import_csv(raw_text)
        return render_template(
            "customers/import.html",
            preview_rows=preview_rows,
            rows_json=json.dumps([
                {
                    "display_name": r["display_name"],
                    "company_name": r["company_name"],
                    "email": r["email"],
                    "phone": r["phone"],
                    "address_line": r["address_line"],
                    "tin": r["tin"],
                    "tags": r["tags"],
                    "error": r["error"],
                }
                for r in preview_rows
            ]),
        )

    return render_template("customers/import.html", preview_rows=None)


# --------------------------------------------------------------------------
# Build from existing invoices (Admin only)
# --------------------------------------------------------------------------
@customers_bp.route("/migrate-from-invoices", methods=["POST"])
@login_required
@roles_required("admin")
def migrate_from_invoices():
    summary = customer_service.migrate_customers_from_invoices(commit=True)
    flash(
        f"Built {summary['customers_created']} customer(s) and linked {summary['invoices_linked']} invoice(s)."
    )
    return redirect(url_for("customers.list_customers"))
