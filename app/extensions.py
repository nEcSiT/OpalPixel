"""
Flask extension instances.

Extensions are instantiated here (without an app) and bound to the
application inside the factory function ``create_app``.
"""

import os
import mongoengine
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect


def init_db(app):
    """Connect MongoEngine to the MongoDB instance configured in the app."""
    if app.config.get("TESTING"):
        try:
            import mongomock
            mongoengine.disconnect()
            mongoengine.connect(
                "opalpixel_test",
                host="mongodb://localhost",
                mongo_client_class=mongomock.MongoClient,
                uuidRepresentation="standard",
            )
            return
        except ImportError:
            pass

    mongodb_uri = app.config.get(
        "MONGODB_URI", "mongodb://localhost:27017/opalpixel"
    )
    is_dev = app.config.get("DEBUG", False) or os.environ.get("FLASK_ENV") == "development"

    try:
        conn = mongoengine.connect(
            host=mongodb_uri,
            serverSelectionTimeoutMS=2000,
            connectTimeoutMS=2000,
            uuidRepresentation="standard",
        )
        # Test connection readiness
        conn.admin.command("ping")
    except Exception as e:
        if is_dev:
            try:
                import mongomock
                mongoengine.disconnect()
                mongoengine.connect(
                    "opalpixel_dev",
                    host="mongodb://localhost",
                    mongo_client_class=mongomock.MongoClient,
                    uuidRepresentation="standard",
                )
                print(
                    f"[Notice] MongoDB connection to {mongodb_uri} failed ({e}).\n"
                    "--> Falling back to in-memory mongomock database for local preview/development."
                )
                return
            except ImportError:
                pass
        app.logger.warning(f"MongoDB connection failed: {e}. Running in database-less mode.")


login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message_category = "warning"

csrf = CSRFProtect()

