"""
API v1 — Customer CRM endpoints.
"""

from flask import jsonify, request

from app.api import api_bp
from app.api.auth import token_required
from app.api.schemas import serialize_customer
from app.models import Customer
from app.services import customer_service
from app.services.customer_service import CustomerValidationError


@api_bp.route("/customers", methods=["GET"])
@token_required
def api_list_customers(current_user):
    try:
        page = max(int(request.args.get("page", 1)), 1)
        per_page = min(max(int(request.args.get("per_page", 25)), 1), 100)
    except (ValueError, TypeError):
        page, per_page = 1, 25

    status = request.args.get("status", "active")
    query = Customer.objects()
    if status in ("active", "archived"):
        query = query.filter(status=status)

    total = query.count()
    items = list(query.order_by("-updated_at").skip((page - 1) * per_page).limit(per_page))
    pages = max(1, (total + per_page - 1) // per_page)
    return jsonify({
        "customers": [serialize_customer(c) for c in items],
        "total": total,
        "page": page,
        "pages": pages,
    })


@api_bp.route("/customers/search", methods=["GET"])
@token_required
def api_search_customers(current_user):
    q = (request.args.get("q") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit", 8)), 1), 25)
    except (ValueError, TypeError):
        limit = 8
    matches = customer_service.search_customers(q, limit=limit)
    return jsonify({"customers": [serialize_customer(c) for c in matches]})


@api_bp.route("/customers", methods=["POST"])
@token_required
def api_create_customer(current_user):
    data = request.get_json(silent=True) or {}
    try:
        cust = customer_service.create_customer(
            data,
            current_user,
            ignore_duplicates=bool(data.get("ignore_duplicates", True)),
        )
    except CustomerValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(serialize_customer(cust)), 201


@api_bp.route("/customers/<customer_id>", methods=["GET"])
@token_required
def api_get_customer(current_user, customer_id):
    try:
        cust = Customer.objects(id=customer_id).first()
    except Exception:
        cust = None
    if not cust:
        return jsonify({"error": "Customer not found"}), 404
    return jsonify(serialize_customer(cust))


@api_bp.route("/customers/<customer_id>", methods=["PATCH", "PUT"])
@token_required
def api_update_customer(current_user, customer_id):
    try:
        cust = Customer.objects(id=customer_id).first()
    except Exception:
        cust = None
    if not cust:
        return jsonify({"error": "Customer not found"}), 404

    data = request.get_json(silent=True) or {}
    try:
        cust = customer_service.update_customer(cust, data, current_user)
    except CustomerValidationError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(serialize_customer(cust))
