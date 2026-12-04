"""
Authentication routes — Worker ID + password sign-in, 2-step activation,
password reset requests, and worker invitation.
"""

from datetime import timedelta
import re
import secrets

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_limiter.util import get_remote_address
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import limiter, login_manager
from app.models import AuditLog, PasswordResetRequest, User
from app.utils.datetime_utils import ensure_aware, utcnow_aware
from app.utils.helpers import generate_worker_id

auth_bp = Blueprint("auth", __name__)

# Precomputed dummy hash for constant-time unknown-user checks
_DUMMY_PASSWORD_HASH = generate_password_hash("opalpixel-timing-guard-placeholder")
_INVALID_LOGIN_MSG = "Worker ID or password is incorrect."


def _activation_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"])


def _validate_password_strength(password: str) -> str | None:
    """Return an error message if password violates policy, else None."""
    if len(password) < 10:
        return "Password must be at least 10 characters long."
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_letter and has_digit):
        return "Password must include both letters and numbers."
    return None


def _login_worker_key() -> str:
    wid = (request.form.get("worker_id") or "").strip().upper()
    return f"login_wid:{wid or 'empty'}"


@login_manager.user_loader
def load_user(user_id: str):
    """Callback used by Flask-Login to reload the user from the session."""
    try:
        user = User.objects(id=user_id).first()
        if user and user.status == "active":
            return user
        return None
    except Exception:
        return None


# --------------------------------------------------------------------------
# Login / Logout
# --------------------------------------------------------------------------
@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit(
    "5 per 15 minutes",
    key_func=get_remote_address,
    deduct_when=lambda response: getattr(g, "login_failed", False),
    methods=["POST"],
)
@limiter.limit(
    "5 per 15 minutes",
    key_func=_login_worker_key,
    deduct_when=lambda response: getattr(g, "login_failed", False),
    methods=["POST"],
)
def login():
    if current_user.is_authenticated:
        return redirect(
            url_for("admin.dashboard" if current_user.role == "admin" else "worker.dashboard")
        )

    if request.method == "POST":
        worker_id = (request.form.get("worker_id") or "").strip().upper()
        password = (request.form.get("password") or "").strip()
        remember = bool(request.form.get("remember"))

        user = User.objects(worker_id=worker_id).first() if worker_id else None

        valid = False
        if user and user.status == "active" and user.password_hash and password:
            valid = user.check_password(password)
        else:
            # Constant-time guard so unknown IDs / unactivated users do not leak via timing
            check_password_hash(_DUMMY_PASSWORD_HASH, password or "dummy")

        if not valid:
            g.login_failed = True
            flash(_INVALID_LOGIN_MSG, "error")
            return render_template("login.html")

        user.last_login_at = utcnow_aware()
        user.save()

        login_user(user, remember=remember)

        if user.must_reset_password:
            session["force_password_reset"] = True
            flash("Please set a new password for your account.")
            return redirect(url_for("auth.reset_password"))

        if user.role == "admin":
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("worker.dashboard"))

    return render_template("login.html")


# --------------------------------------------------------------------------
# Two-Step Account Activation (/activate -> /activate/password)
# --------------------------------------------------------------------------
@auth_bp.route("/reset-code", methods=["GET"])
def reset_code_redirect():
    """Convenience alias directing workers to the one-time code entry form."""
    return redirect(url_for("auth.activate"))


@auth_bp.route("/activate", methods=["GET", "POST"])
@limiter.limit(
    "15 per 15 minutes",
    key_func=get_remote_address,
    deduct_when=lambda response: getattr(g, "activation_failed", False),
    methods=["POST"],
)
def activate():
    if current_user.is_authenticated:
        return redirect(
            url_for("admin.dashboard" if current_user.role == "admin" else "worker.dashboard")
        )

    if request.method == "POST":
        worker_id = re.sub(r"\s+", "", request.form.get("worker_id") or "").upper()
        code = re.sub(r"[\s-]+", "", request.form.get("code") or "")

        if not worker_id or not code:
            g.activation_failed = True
            flash("Worker ID and 6-digit one-time code are required.", "error")
            return render_template("activate_account.html")

        user = User.objects(worker_id=worker_id).first()
        if not user or user.status == "deactivated" or not user.activation_code_hash:
            check_password_hash(_DUMMY_PASSWORD_HASH, code)
            g.activation_failed = True
            flash("Invalid or expired code. Ask your admin for a new one.", "error")
            return render_template("activate_account.html")

        now = utcnow_aware()
        expires_at = ensure_aware(user.activation_expires_at)
        if not expires_at or expires_at < now:
            user.clear_activation_code()
            user.save()
            PasswordResetRequest.objects(user_id=user.id, status="approved").delete()
            g.activation_failed = True
            flash("This code has expired. Ask your admin for a new one.", "error")
            return render_template("activate_account.html")

        max_attempts = current_app.config.get("ACTIVATION_MAX_ATTEMPTS", 5)
        if (user.activation_attempts or 0) >= max_attempts:
            g.activation_failed = True
            flash("Too many incorrect attempts. Ask your admin for a new code.", "error")
            return render_template("activate_account.html")

        if not user.check_activation_code(code):
            user.activation_attempts = (user.activation_attempts or 0) + 1
            user.save()
            g.activation_failed = True
            if user.activation_attempts >= max_attempts:
                flash("Too many incorrect attempts. Ask your admin for a new code.", "error")
            else:
                flash("Invalid or expired code. Ask your admin for a new one.", "error")
            return render_template("activate_account.html")

        # Code verified within its TTL; open a Step 2 grace window so finishing
        # password setup does not fail if the 5-minute entry window ticks past.
        max_age = current_app.config.get("ACTIVATION_TOKEN_MAX_AGE", 900)
        user.activation_verified_until = now + timedelta(seconds=max_age)
        user.save()

        token = _activation_serializer().dumps(
            {"uid": str(user.id), "nonce": user.activation_code_hash[-12:]},
            salt="activate-account",
        )
        session["activation_token"] = token
        return redirect(url_for("auth.activate_password", token=token))

    return render_template("activate_account.html")


@auth_bp.route("/activate/password", methods=["GET", "POST"])
def activate_password():
    token = (
        request.form.get("token")
        or request.args.get("token")
        or session.get("activation_token")
        or ""
    )
    if not token:
        flash("Please enter your Worker ID and one-time code first.", "error")
        return redirect(url_for("auth.activate"))

    max_age = current_app.config.get("ACTIVATION_TOKEN_MAX_AGE", 900)
    try:
        payload = _activation_serializer().loads(token, salt="activate-account", max_age=max_age)
    except (BadSignature, SignatureExpired):
        session.pop("activation_token", None)
        flash("Session expired. Please enter your one-time code again.", "error")
        return redirect(url_for("auth.activate"))

    user = User.objects(id=payload.get("uid")).first()
    if (
        not user
        or user.status == "deactivated"
        or not user.activation_code_hash
        or user.activation_code_hash[-12:] != payload.get("nonce")
    ):
        session.pop("activation_token", None)
        flash("This code is no longer valid. Ask your admin for a new one.", "error")
        return redirect(url_for("auth.activate"))

    now = utcnow_aware()
    expires_at = ensure_aware(user.activation_expires_at)
    verified_until = ensure_aware(getattr(user, "activation_verified_until", None))
    step2_valid = (verified_until is not None and verified_until >= now) or (
        expires_at is not None and expires_at >= now
    )
    if not step2_valid:
        user.clear_activation_code()
        user.save()
        PasswordResetRequest.objects(user_id=user.id, status="approved").delete()
        session.pop("activation_token", None)
        flash("This code has expired. Ask your admin for a new one.", "error")
        return redirect(url_for("auth.activate"))

    if request.method == "POST":
        new_password = (request.form.get("new_password") or "").strip()
        confirm_password = (request.form.get("confirm_password") or "").strip()

        if not new_password or not confirm_password:
            flash("Both password fields are required.", "error")
            return render_template("set_password.html", target_user=user, token=token)

        if new_password != confirm_password:
            flash("Passwords do not match.", "error")
            return render_template("set_password.html", target_user=user, token=token)

        policy_error = _validate_password_strength(new_password)
        if policy_error:
            flash(policy_error, "error")
            return render_template("set_password.html", target_user=user, token=token)

        user.set_password(new_password)
        user.clear_activation_code()
        user.status = "active"
        user.must_reset_password = False
        user.last_login_at = utcnow_aware()
        user.save()

        # Remove any pending/approved reset requests so the admin never sees a used code again
        PasswordResetRequest.objects(user_id=user.id).delete()

        AuditLog(
            actor_id=user.id,
            action="user.activated",
            entity_type="user",
            entity_id=user.id,
            summary=f"{user.full_name} ({user.worker_id}) activated account",
        ).save()

        session.pop("activation_token", None)
        session.pop("force_password_reset", None)
        login_user(user)
        flash("Your account is active. Welcome to OpalPixel!")
        return redirect(
            url_for("admin.dashboard" if user.role == "admin" else "worker.dashboard")
        )

    return render_template("set_password.html", target_user=user, token=token)


# --------------------------------------------------------------------------
# Forgot Password Request (Worker ID only)
# --------------------------------------------------------------------------
@auth_bp.route("/request-password-reset", methods=["POST"])
def request_password_reset():
    worker_id = re.sub(r"\s+", "", request.form.get("worker_id") or "").upper()

    if not worker_id:
        flash("Worker ID is required to request a reset.", "error")
        return redirect(url_for("auth.login"))

    user = User.objects(worker_id=worker_id).first()
    if user and user.status != "deactivated":
        now = utcnow_aware()
        exp = ensure_aware(user.activation_expires_at)
        if not user.activation_code_hash or not exp or exp < now:
            if user.activation_code_hash:
                user.clear_activation_code()
                user.save()
            PasswordResetRequest.objects(user_id=user.id, status="approved").delete()

        pending = PasswordResetRequest.objects(
            user_id=user.id, status__in=["pending", "approved"]
        ).first()
        if not pending:
            PasswordResetRequest(
                user_id=user.id,
                worker_id=user.worker_id,
                full_name=user.full_name,
                status="pending",
                date_requested=now,
            ).save()

    flash("If that Worker ID exists, a reset request has been sent to your admin.")
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------
# Forced password reset (for logged-in users with must_reset_password=True)
# --------------------------------------------------------------------------
@auth_bp.route("/reset-password", methods=["GET", "POST"])
@login_required
def reset_password():
    if request.method == "POST":
        new_password = (request.form.get("new_password") or "").strip()
        confirm_password = (request.form.get("confirm_password") or "").strip()

        if not new_password or not confirm_password:
            flash("Both password fields are required.", "error")
            return render_template("reset_password.html", user=current_user)

        if new_password != confirm_password:
            flash("Passwords do not match. Please re-enter.", "error")
            return render_template("reset_password.html", user=current_user)

        policy_error = _validate_password_strength(new_password)
        if policy_error:
            flash(policy_error, "error")
            return render_template("reset_password.html", user=current_user)

        current_user.set_password(new_password)
        current_user.must_reset_password = False
        current_user.clear_activation_code()
        current_user.save()

        session.pop("force_password_reset", None)
        flash("Your password has been updated successfully!")

        if current_user.role == "admin":
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("worker.dashboard"))

    return render_template("reset_password.html", user=current_user)


@auth_bp.route("/login-split")
def login_split():
    return redirect(url_for("auth.login"))


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------
# Worker creation / invitation (admin only)
# --------------------------------------------------------------------------
@auth_bp.route("/create-worker", methods=["POST"])
@login_required
def create_worker():
    if current_user.role != "admin":
        return redirect(url_for("worker.dashboard"))

    full_name = (request.form.get("full_name") or "").strip()
    if not full_name:
        flash("Full name is required.", "error")
        return redirect(request.referrer or url_for("admin.user_management"))

    position = (request.form.get("position") or "").strip() or None
    nationality = (request.form.get("nationality") or "").strip() or None
    location = (request.form.get("location") or "").strip() or None
    address = (request.form.get("address") or "").strip() or None
    role = (
        request.form.get("role", "worker")
        if request.form.get("role") in ("admin", "worker")
        else "worker"
    )
    wid = generate_worker_id()

    image_path = None
    image_file_id = None
    photo = request.files.get("photo") or request.files.get("image")
    if photo and photo.filename:
        from app.services.storage_service import upload_profile_image
        image_path, image_file_id = upload_profile_image(photo, wid)

    code = f"{secrets.randbelow(900000) + 100000}"
    ttl_hours = current_app.config.get("ACTIVATION_CODE_TTL_HOURS", 48)
    expires_at = utcnow_aware() + timedelta(hours=ttl_hours)

    new_worker = User(
        full_name=full_name,
        worker_id=wid,
        position=position,
        nationality=nationality,
        location=location,
        address=address,
        image_path=image_path,
        image_file_id=image_file_id,
        role=role,
        status="invited",
    )
    new_worker.set_activation_code(code, expires_at, kind="activation")
    new_worker.save()

    AuditLog(
        actor_id=current_user.id,
        action="user.invited",
        entity_type="user",
        entity_id=new_worker.id,
        summary=f"Invited {full_name} ({wid}) as {role}",
    ).save()

    session["last_issued_code"] = {
        "full_name": full_name,
        "worker_id": wid,
        "code": code,
        "kind": "activation",
        "ttl_label": f"{ttl_hours} hours",
    }
    flash(
        f"Invited {full_name}. Worker ID: {wid} | One-time activation code: {code} (valid {ttl_hours} hours, shown once)."
    )

    return redirect(request.referrer or url_for("admin.user_management"))
