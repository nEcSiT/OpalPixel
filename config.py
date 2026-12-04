"""
Application configuration.

Environment-based config classes following the 12-factor app methodology.
Sensitive values (credentials, bank/MoMo account numbers, personal phones)
must never be committed here — they live in environment variables or the
admin-editable Settings document in MongoDB.
"""

import os
from dotenv import load_dotenv

basedir = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(basedir, ".env"))


class Config:
    """Base configuration shared by all environments."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

    # MongoDB
    MONGODB_URI = os.environ.get(
        "MONGODB_URI", "mongodb://localhost:27017/opalpixel"
    ).strip("\"'")

    # File uploads
    UPLOAD_FOLDER = os.path.join(basedir, "app", "static", "uploads")
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024  # 8 MB upload limit

    # Cloudinary (image CDN fallback)
    CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME", "")
    CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY", "")
    CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET", "")

    # Auth & Security
    ACTIVATION_CODE_TTL_HOURS = int(os.environ.get("ACTIVATION_CODE_TTL_HOURS", 48))
    RESET_CODE_TTL_MINUTES = int(os.environ.get("RESET_CODE_TTL_MINUTES", 5))
    ACTIVATION_MAX_ATTEMPTS = int(os.environ.get("ACTIVATION_MAX_ATTEMPTS", 5))
    ACTIVATION_TOKEN_MAX_AGE = 900  # 15 minutes between step 1 and step 2
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True

    # Product defaults (non-sensitive; business/payment details live in DB Settings)
    CUSTOMERS_SHARED = True
    REQUIRE_CUSTOMER_CONTACT = True

    # Email delivery (SMTP or SendGrid; optional in dev)
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() in ("1", "true", "yes")
    MAIL_FROM = os.environ.get("MAIL_FROM", "")
    SENDGRID_API_KEY = os.environ.get("SENDGRID_API_KEY", "")

    # Non-sensitive fallback company defaults until Settings doc is configured
    COMPANY_DETAILS = {
        "name": "OpalPixel",
        "tagline": "Creative Branding",
        "address": "",
        "phones": "",
        "email": "",
        "bank_name": "",
        "account_number": "",
        "account_name": "",
        "momo_number": "",
        "momo_name": "",
        "currency_symbol": "GH₵",
        "invoice_prefix": "OPL",
        "default_payment_plan": "70/30",
        "default_due_in_days": 14,
        "default_tax_rate_bp": 0,
        "terms": [
            "70% upfront payment required to commence work.",
            "30% balance due before final delivery.",
            "All payments are non-refundable.",
            "Late payments attract a 10% fee.",
            "Work and final files may be withheld until full payment is received.",
        ],
    }


class DevelopmentConfig(Config):
    """Local development — debug on."""

    DEBUG = True


class ProductionConfig(Config):
    """Production — expects MONGODB_URI and SECRET_KEY in env."""

    DEBUG = False


class TestingConfig(Config):
    """Automated tests — separate test database."""

    TESTING = True
    WTF_CSRF_ENABLED = False
    MONGODB_URI = os.environ.get(
        "MONGODB_URI", "mongodb://localhost:27017/opalpixel_test"
    )


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}
