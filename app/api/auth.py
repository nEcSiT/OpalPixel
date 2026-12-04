"""
API authentication — token generation and verification.

Tokens are signed with the app's SECRET_KEY using itsdangerous
(bundled with Flask) and expire after 24 hours by default.
"""

from __future__ import annotations

from functools import wraps

from flask import current_app, g, jsonify, request
from flask_limiter.util import get_remote_address
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from app.api import api_bp
from app.api.schemas import serialize_user
from app.extensions import limiter
from app.models import User
from app.utils.datetime_utils import utcnow_aware

# Token lifetime in seconds (24 hours)
TOKEN_MAX_AGE = 86400
_DUMMY_HASH = generate_password_hash("opalpixel-api-timing-guard")


def _get_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"])


def generate_token(user: User) -> str:
    """Create a signed token encoding the user id."""
    s = _get_serializer()
    return s.dumps({"uid": str(user.id)})


def verify_token(token: str) -> User | None:
    """Return the User for a valid active token, or None."""
    s = _get_serializer()
    try:
        data = s.loads(token, max_age=TOKEN_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    try:
        user = User.objects(id=data.get("uid")).first()
        if user and user.status == "active":
            return user
        return None
    except Exception:
        return None


def _api_worker_key() -> str:
    data = request.get_json(silent=True) or {}
    wid = (data.get("worker_id") or "").strip().upper()
    return f"api_login_wid:{wid or 'empty'}"


# ---------------------------------------------------------------------------
# Decorator — require a valid Bearer token
# ---------------------------------------------------------------------------
def token_required(f):
    """Decorator that enforces a valid ``Authorization: Bearer <token>`` header."""

    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid Authorization header"}), 401

        token = auth_header[7:]
        user = verify_token(token)
        if user is None:
            return jsonify({"error": "Invalid or expired token"}), 401

        # Inject the authenticated user into kwargs
        kwargs["current_user"] = user
        return f(*args, **kwargs)

    return decorated


def admin_token_required(f):
    """Like token_required, but also enforces admin role."""

    @wraps(f)
    @token_required
    def decorated(*args, **kwargs):
        user: User = kwargs["current_user"]
        if user.role != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return f(*args, **kwargs)

    return decorated


# ---------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@api_bp.route("/auth/login", methods=["POST"])
@limiter.limit(
    "5 per 15 minutes",
    key_func=get_remote_address,
    deduct_when=lambda response: getattr(g, "api_login_failed", False),
    methods=["POST"],
)
@limiter.limit(
    "5 per 15 minutes",
    key_func=_api_worker_key,
    deduct_when=lambda response: getattr(g, "api_login_failed", False),
    methods=["POST"],
)
def api_login():
    """
    Authenticate and receive a Bearer token.

    JSON body: { "worker_id": "...", "password": "..." }
    """
    data = request.get_json(silent=True) or {}

    worker_id = (data.get("worker_id") or "").strip().upper()
    password = (data.get("password") or "").strip()

    if not worker_id or not password:
        return jsonify({"error": "worker_id and password are required"}), 400

    user = User.objects(worker_id=worker_id).first()

    valid = False
    if user and user.status == "active" and user.password_hash:
        valid = user.check_password(password)
    else:
        check_password_hash(_DUMMY_HASH, password)

    if not valid:
        g.api_login_failed = True
        return jsonify({"error": "Worker ID or password is incorrect"}), 401

    user.last_login_at = utcnow_aware()
    user.save()

    token = generate_token(user)
    return jsonify({
        "token": token,
        "user": serialize_user(user),
    }), 200


@api_bp.route("/auth/me")
@token_required
def api_me(current_user: User):
    """Return the profile of the currently authenticated user."""
    return jsonify(serialize_user(current_user))
