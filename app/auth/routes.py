"""
Authentication routes — login, logout, worker creation.
"""

from datetime import datetime
import os
import uuid

from flask import Blueprint, render_template, redirect, url_for, request, flash, current_app, session
from flask_login import login_user, login_required, logout_user, current_user
from werkzeug.utils import secure_filename

from app.extensions import login_manager
from app.models import User, PasswordResetRequest
from app.utils.helpers import generate_worker_id

auth_bp = Blueprint("auth", __name__)


@login_manager.user_loader
def load_user(user_id: str):
    """Callback used by Flask-Login to reload the user from the session."""
    try:
        return User.objects(id=user_id).first()
    except Exception:
        return None


# --------------------------------------------------------------------------
# Login / Logout
# --------------------------------------------------------------------------
@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("admin.dashboard" if current_user.role == "admin" else "worker.dashboard"))

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        worker_id = (request.form.get("worker_id") or "").strip()
        password = (request.form.get("password") or "").strip()
        remember = bool(request.form.get("remember"))

        if not full_name or not worker_id:
            flash("Full name and Worker ID are required")
            return render_template("login.html")

        user = User.objects(worker_id=worker_id.upper()).first()

        if user and user.full_name.strip().casefold() == full_name.casefold():
            # 1. One-time 4-digit code (OTP) verification
            if user.reset_otp and password and user.reset_otp == password:
                # Valid OTP! Clear it immediately so it can never be reused
                user.reset_otp = None
                user.must_reset_password = True
                user.save()

                req = PasswordResetRequest.objects(user_id=user.id, status__in=["pending", "approved"]).order_by("-date_requested").first()
                if req:
                    req.status = "used"
                    req.date_used = datetime.utcnow()
                    req.save()

                login_user(user, remember=False)
                session["force_password_reset"] = True
                flash("One-time code verified! Please set your new password now.")
                return redirect(url_for("auth.reset_password"))

            # 2. Regular password verification if account has a password set
            if user.password_hash:
                if not password or not user.check_password(password):
                    flash("Invalid Password")
                    return render_template("login.html")
            elif password:
                # If account had no password and user supplied one, save it now
                user.set_password(password)
                user.save()
                flash("Password successfully saved for your account.")

            if user.must_reset_password:
                login_user(user, remember=remember)
                session["force_password_reset"] = True
                flash("Please set a new password for your account.")
                return redirect(url_for("auth.reset_password"))

            login_user(user, remember=remember)
            if user.role == "admin":
                return redirect(url_for("admin.dashboard"))
            return redirect(url_for("worker.dashboard"))

        flash("Invalid Name or Worker ID")

    return render_template("login.html")


@auth_bp.route("/request-password-reset", methods=["POST"])
def request_password_reset():
    full_name = (request.form.get("full_name") or "").strip()
    worker_id = (request.form.get("worker_id") or "").strip()

    if not full_name or not worker_id:
        flash("Full name and Worker ID are required to request a reset.")
        return redirect(url_for("auth.login"))

    user = User.objects(worker_id=worker_id.upper()).first()
    if not user or user.full_name.strip().casefold() != full_name.casefold():
        flash("No matching account found with that Full Name and Worker ID.")
        return redirect(url_for("auth.login"))

    # Check for existing pending request
    pending = PasswordResetRequest.objects(user_id=user.id, status="pending").first()
    if pending:
        flash("A reset request is already pending with the Admin. Please contact your Admin for your 4-digit code.")
        return redirect(url_for("auth.login"))

    req = PasswordResetRequest(
        user_id=user.id,
        worker_id=user.worker_id,
        full_name=user.full_name,
        status="pending",
        date_requested=datetime.utcnow(),
    )
    req.save()

    flash("Password reset request sent directly to System Admin! Contact your Admin to get your 4-digit one-time code.")
    return redirect(url_for("auth.login"))


@auth_bp.route("/reset-password", methods=["GET", "POST"])
@login_required
def reset_password():
    if request.method == "POST":
        new_password = (request.form.get("new_password") or "").strip()
        confirm_password = (request.form.get("confirm_password") or "").strip()

        if not new_password or not confirm_password:
            flash("Both password fields are required.")
            return render_template("reset_password.html", user=current_user)

        if len(new_password) < 4:
            flash("Password must be at least 4 characters long.")
            return render_template("reset_password.html", user=current_user)

        if new_password != confirm_password:
            flash("Passwords do not match. Please re-enter.")
            return render_template("reset_password.html", user=current_user)

        current_user.set_password(new_password)
        current_user.must_reset_password = False
        current_user.reset_otp = None
        current_user.save()

        session.pop("force_password_reset", None)
        flash("Your password has been reset successfully!")

        if current_user.role == "admin":
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("worker.dashboard"))

    return render_template("reset_password.html", user=current_user)



@auth_bp.route("/login-split")
def login_split():
    return render_template("login_split.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------
# Worker creation (admin only)
# --------------------------------------------------------------------------
@auth_bp.route("/create-worker", methods=["POST"])
@login_required
def create_worker():
    if current_user.role != "admin":
        return redirect(url_for("worker.dashboard"))

    full_name = (request.form.get("full_name") or "").strip()
    position = (request.form.get("position") or "").strip() or None
    nationality = (request.form.get("nationality") or "").strip() or None
    location = (request.form.get("location") or "").strip() or None
    address = (request.form.get("address") or "").strip() or None
    role = request.form.get("role", "worker") if request.form.get("role") in ("admin", "worker") else "worker"
    wid = generate_worker_id()

    image_path = None
    image_file_id = None
    photo = request.files.get("photo") or request.files.get("image")
    if photo and photo.filename:
        from app.services.storage_service import upload_profile_image
        image_path, image_file_id = upload_profile_image(photo, wid)

    password = (request.form.get("password") or "").strip()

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
    )
    if password:
        new_worker.set_password(password)
    new_worker.save()
    flash(f"New {role} added successfully. ASSIGNED ID: {wid}")

    return redirect(request.referrer or url_for("admin.dashboard"))
