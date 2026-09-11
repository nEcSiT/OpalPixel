"""
OpalPixel — Application package.

Uses the *application factory* pattern so the app can be created with
different configurations (development, testing, production).
"""

import os

import cloudinary
from flask import Flask, render_template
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
    from app.extensions import init_db, login_manager, csrf

    init_db(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    # -- Blueprints --------------------------------------------------------
    from app.auth import auth_bp
    from app.admin import admin_bp
    from app.worker import worker_bp
    from app.invoices import invoices_bp
    from app.exports import exports_bp
    from app.api import api_bp

    csrf.exempt(api_bp)

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(worker_bp)
    app.register_blueprint(invoices_bp)
    app.register_blueprint(exports_bp)
    app.register_blueprint(api_bp)

    # -- Template Context Processors --------------------------------------
    @app.context_processor
    def inject_globals():
        pending_resets = []
        try:
            from flask_login import current_user
            if current_user.is_authenticated and current_user.role == "admin":
                from app.models import PasswordResetRequest
                pending_resets = list(
                    PasswordResetRequest.objects(status__in=["pending", "approved"]).order_by("-date_requested")[:10]
                )
        except Exception:
            pass

        return {
            "company": app.config.get("COMPANY_DETAILS", {}),
            "pending_resets": pending_resets,
            "pending_reset_count": sum(1 for r in pending_resets if r.status == "pending"),
        }

    # -- Force Password Reset Hook ----------------------------------------
    @app.before_request
    def check_force_password_reset():
        from flask import request, redirect, url_for, session
        from flask_login import current_user
        if current_user.is_authenticated and session.get("force_password_reset"):
            allowed = {"auth.reset_password", "auth.logout", "static"}
            if request.endpoint and request.endpoint not in allowed:
                return redirect(url_for("auth.reset_password"))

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

    return app


def _seed_admin() -> None:
    """Create the default admin account if none exists."""
    from app.models import User

    try:
        if not User.objects(role="admin").first():
            admin = User(
                full_name="OpalPixel",
                worker_id="OPL-0508748992",
                position="System Admin",
                role="admin",
            )
            admin.set_password("admin123")
            admin.save()
            print("Default admin created: OPL-0508748992")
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

