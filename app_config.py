"""
Application configuration.

Environment-based config classes following the 12-factor app methodology.
Sensitive values are read exclusively from environment variables.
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

    # Appwrite (Self-Hosted or Cloud Storage & Backend Services)
    APPWRITE_ENDPOINT = os.environ.get("APPWRITE_ENDPOINT", "http://localhost/v1")
    APPWRITE_PROJECT_ID = os.environ.get("APPWRITE_PROJECT_ID", "")
    APPWRITE_API_KEY = os.environ.get("APPWRITE_API_KEY", "")
    APPWRITE_BUCKET_ID = os.environ.get("APPWRITE_BUCKET_ID", "opalpixel-storage")

    # Company & Payment Information
    COMPANY_DETAILS = {
        "name": "OpalPixel",
        "tagline": "Invoice Management System",
        "address": "4 Sapele Loop, Accra, Ghana",
        "phones": "0508748992 / 0597213211",
        "email": "opalpixel.gh@gmail.com",
        "bank_name": "UBA",
        "account_number": "00788320001572",
        "account_name": "Nicholas Dornyo & Lyzibond Adu-Gyamfi",
        "momo_number": "0508748992",
        "momo_name": "Nicholas Dornyo",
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

