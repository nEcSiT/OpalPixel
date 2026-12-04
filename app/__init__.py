"""
OpalPixel — Application package.

Uses the *application factory* pattern so the app can be created with
different configurations (development, testing, production).
"""

import os
import secrets

import cloudinary
import mongoengine
from flask import Flask, jsonify, render_template, request, flash, redirect, url_for
from flask_login import current_user

from config import config_by_name


def create_app(config_name: str | None = None) -> Flask:
    """Build and return a fully configured Flask application."""
    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development")

    app = Flask(__name__)
    app.config.from_object(config_by_name[config_name])

    # Ensure upload directory exists
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # -- Cloudinary --------------------------------------------------------
    cloudinary.config(
        cloud_name=app.config["CLOUDINARY_CLOUD_NAME"],
        api_key=app.config["CLOUDINARY_API_KEY"],
        api_secret=app.config["CLOUDINARY_API_SECRET"],
        secure=True,
    )

    # -- Extensions --------------------------------------------------------
    from app.extensions import init_db, login_manager, csrf, limiter
    from app.utils.money import register_money_filters

    init_db(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    register_money_filters(app)

    # -- Blueprints --------------------------------------------------------
    from app.auth import auth_bp
    from app.admin import admin_bp
    from app.worker import worker_bp
    from app.invoices import invoices_bp
    from app.customers import customers_bp
    from app.catalog import catalog_bp
    from app.exports import exports_bp
    from app.api import api_bp

    csrf.exempt(api_bp)

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(worker_bp)
    app.register_blueprint(invoices_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(catalog_bp)
    app.register_blueprint(exports_bp)
    app.register_blueprint(api_bp)

    # -- Template Context Processors --------------------------------------
    @app.context_processor
    def inject_globals():
        pending_resets = []
        try:
            if current_user.is_authenticated and current_user.role == "admin":
                from app.models import PasswordResetRequest
                pending_resets = list(
                    PasswordResetRequest.objects(status__in=["pending", "approved"]).order_by("-date_requested")[:10]
                )
        except Exception:
            pass

        from app.services.settings_service import get_company_context

        return {
            "company": get_company_context(),
            "pending_resets": pending_resets,
            "pending_reset_count": sum(1 for r in pending_resets if r.status == "pending"),
            "view_endpoints": set(app.view_functions.keys()),
        }

    # -- Force Password Reset Hook ----------------------------------------
    @app.before_request
    def check_force_password_reset():
        from flask import session
        if current_user.is_authenticated and session.get("force_password_reset"):
            allowed = {
                "auth.reset_password",
                "auth.logout",
                "auth.activate",
                "auth.activate_password",
                "healthz",
                "static",
            }
            if request.endpoint and request.endpoint not in allowed:
                return redirect(url_for("auth.reset_password"))

    # -- Rate limit error handler ------------------------------------------
    @app.errorhandler(429)
    def handle_rate_limit(e):
        msg = "Too many failed sign-in attempts. Please wait 15 minutes and try again."
        if request.path.startswith("/api/"):
            return jsonify({"error": msg}), 429
        flash(msg, "error")
        if request.endpoint == "auth.activate":
            return render_template("activate_account.html"), 429
        return render_template("login.html"), 429

    # -- Health check ------------------------------------------------------
    @app.route("/healthz", methods=["GET"])
    def healthz():
        db_ok = False
        try:
            if app.config.get("DB_INITIALIZED"):
                db = mongoengine.get_db()
                res = db.command("ping")
                db_ok = bool(res and res.get("ok") == 1)
        except Exception:
            db_ok = False

        cloudinary_ok = bool(
            app.config.get("CLOUDINARY_CLOUD_NAME")
            and app.config.get("CLOUDINARY_API_KEY")
            and app.config.get("CLOUDINARY_API_SECRET")
        )
        payload = {
            "status": "ok" if db_ok else "degraded",
            "db": db_ok,
            "cloudinary_configured": cloudinary_ok,
        }
        return jsonify(payload), (200 if db_ok else 503)

    # -- Root landing page ------------------------------------------------
    @app.route("/")
    def index():
        return render_template("landing.html")

    # -- Database bootstrap ------------------------------------------------
    # Avoid duplicate seeding only in the Werkzeug reloader parent process
    is_reloader_parent = (
        os.environ.get("WERKZEUG_RUN_MAIN") is None
        and os.environ.get("FLASK_RUN_FROM_CLI") == "true"
    )
    if not is_reloader_parent and app.config.get("DB_INITIALIZED"):
        with app.app_context():
            _seed_admin()

    @app.cli.command("run-recurring")
    def run_recurring_cli():
        """Generate invoices for all active recurring schedules due today."""
        from app.services.recurring_service import run_due_schedules

        created = run_due_schedules()
        print(f"Generated {len(created)} recurring invoice(s).")

    return app


def _seed_admin() -> None:
    """Create the bootstrap admin account from environment variables if none exists."""
    from app.models import User

    try:
        if not User.objects(role="admin").first():
            worker_id = (os.environ.get("ADMIN_BOOTSTRAP_ID") or "OPL-00000001").strip().upper()
            raw_password = (os.environ.get("ADMIN_BOOTSTRAP_PASSWORD") or "").strip()
            generated = False
            if not raw_password:
                raw_password = secrets.token_urlsafe(12)
                generated = True

            admin = User(
                full_name="OpalPixel",
                worker_id=worker_id,
                position="System Admin",
                role="admin",
                status="active",
                must_reset_password=generated,
            )
            admin.set_password(raw_password)
            admin.save()
            if generated:
                print(f"Bootstrap admin created: {worker_id} | temporary password: {raw_password}")
            else:
                print(f"Bootstrap admin created: {worker_id}")
    except Exception as e:
        print(f"Could not seed admin: {e}")


def __getattr__(name: str):
    """
    Lazy attribute loader (PEP 562).
    Allows WSGI servers (e.g. Render running 'gunicorn app:app') to load
    the application cleanly without executing create_app() on module imports.
    """
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["create_app", "app"]
