"""
Flask extension instances.

Extensions are instantiated here (without an app) and bound to the
application inside the factory function ``create_app``.
"""

import os
import mongoengine
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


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
            app.config["DB_INITIALIZED"] = True
            return
        except ImportError:
            pass

    mongodb_uri = str(
        app.config.get("MONGODB_URI", "mongodb://localhost:27017/opalpixel")
    ).strip("\"'")
    is_dev = app.config.get("DEBUG", False) or os.environ.get("FLASK_ENV") == "development"
    is_remote = "mongodb+srv" in mongodb_uri or ("localhost" not in mongodb_uri and "127.0.0.1" not in mongodb_uri)
    timeout_ms = 8000 if (is_remote or not is_dev) else 2000

    try:
        conn = mongoengine.connect(
            host=mongodb_uri,
            serverSelectionTimeoutMS=timeout_ms,
            connectTimeoutMS=timeout_ms,
            uuidRepresentation="standard",
        )
        # Test connection readiness
        conn.admin.command("ping")
        app.config["DB_INITIALIZED"] = True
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
                app.config["DB_INITIALIZED"] = True
                return
            except ImportError:
                pass
        app.logger.warning(f"MongoDB connection failed: {e}. Running in database-less mode.")


login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message_category = "warning"

csrf = CSRFProtect()
limiter = Limiter(key_func=get_remote_address, storage_uri="memory://")
