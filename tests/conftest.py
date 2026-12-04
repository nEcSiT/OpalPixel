"""
Pytest configuration and shared fixtures for OpalPixel test suite.
"""

import pytest
from app import create_app
from app.extensions import limiter
from app.models import (
    AuditLog,
    Counter,
    Customer,
    Invoice,
    PasswordResetRequest,
    Receipt,
    RecurringSchedule,
    ServiceItem,
    Settings,
    User,
)


@pytest.fixture(scope="session")
def app():
    """Create a Flask test application instance."""
    app = create_app("testing")
    app.config.update({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SERVER_NAME": "localhost",
    })
    yield app


@pytest.fixture(autouse=True)
def clean_db(app):
    """Clean all collections and reset rate limiters before and after every test."""
    with app.app_context():
        User.objects.delete()
        Customer.objects.delete()
        Invoice.objects.delete()
        Receipt.objects.delete()
        PasswordResetRequest.objects.delete()
        AuditLog.objects.delete()
        Counter.objects.delete()
        Settings.objects.delete()
        ServiceItem.objects.delete()
        RecurringSchedule.objects.delete()
        limiter.reset()
    yield
    with app.app_context():
        User.objects.delete()
        Customer.objects.delete()
        Invoice.objects.delete()
        Receipt.objects.delete()
        PasswordResetRequest.objects.delete()
        AuditLog.objects.delete()
        Counter.objects.delete()
        Settings.objects.delete()
        ServiceItem.objects.delete()
        RecurringSchedule.objects.delete()
        limiter.reset()


@pytest.fixture
def client(app):
    """Test HTTP client."""
    return app.test_client()


@pytest.fixture
def admin_user(app):
    """Create a test administrator user."""
    with app.app_context():
        admin = User(
            full_name="Admin Boss",
            worker_id="ADM-001",
            position="Director",
            role="admin",
            status="active",
        )
        admin.set_password("AdminPass123")
        admin.save()
        return admin


@pytest.fixture
def worker_user(app):
    """Create a test worker user with password."""
    with app.app_context():
        worker = User(
            full_name="Worker John",
            worker_id="WRK-001",
            position="Technician",
            role="worker",
            status="active",
        )
        worker.set_password("WorkerPass123")
        worker.save()
        return worker


@pytest.fixture
def legacy_worker(app):
    """Create a legacy/invited worker without a password."""
    with app.app_context():
        legacy = User(
            full_name="Legacy Worker",
            worker_id="LEG-001",
            position="Operator",
            role="worker",
            status="invited",
        )
        legacy.save()
        return legacy
