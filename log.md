# OpalPixel Development Log & Roadmap

**Current Status:** Active & Fully Tested (Phases 0–5 Complete)  
**Last Updated:** December 2026  
**Repository:** OpalPixel

---

## 1. Executive Summary & Terminal Resume

### Architecture Decisions & Scope
- **Database:** MongoDB (MongoDB Atlas / local MongoEngine) with atomic `Counter` sequences, `Customer` CRM, `ServiceItem` catalog, `RecurringSchedule`, `Settings`, `AuditLog`, `Invoice`, `Receipt`, `User`, and `PasswordResetRequest`.
- **Money & Quantities:** Integer minor units (`total_minor`, `unit_price_minor`, `amount_minor`, `paid_minor`, `tax_rate_bp`) and `Decimal` quantities formatted via `app/utils/money.py` (`|money` Jinja filter).
- **File & Image Storage:** Cloudinary Image CDN for worker profile photos and company logo, with automatic local disk fallback (`app/static/uploads/`).
- **PDF & Email Delivery:** Server-side PDF generation (`app/services/pdf_service.py` via ReportLab) for invoices and receipts; email delivery (`app/services/email_service.py`) supporting SendGrid API, SMTP, and safe dev dry-run logging.
- **Frontend:** Unified `base.html` shell, compiled Tailwind CSS (`app/static/css/app.css`), HTMX (`app/static/vendor/htmx.min.js`), Alpine.js, Chart.js, and modular JS (`app/static/js/`).
- **Hosting & Deployment:** Render.com native web service + daily recurring-invoice cron job (`scripts/run_recurring.py`) configured in [`render.yaml`](file:///home/nicholas/OpalPixel/render.yaml).
- **Verification:** Automated test suite runs via `./venv/bin/pytest`.

---

## 2. Development Progress (Completed Work)

### Phase 1: Bug Fixes & Immediate Stability (Completed)
- [x] **ObjectId JavaScript Quoting:** Quoted all Jinja document/user IDs in client-side script handlers across `user_management.html`, `document_logs.html`, `edit_user.html`, and `invoice_detail.html`.
- [x] **Document Logs Filter Sync:** Aligned template query parameter names in `document_logs.html` with `app/admin/routes.py`.
- [x] **Receipt Model Relationship:** Added `@property def invoice` to the `Receipt` model in `app/models.py`.
- [x] **Worker Photo Input Binding:** Corrected file input attributes (`name="photo"`) in `user_management.html`.
- [x] **Gunicorn/Render Admin Seeding:** Refactored `_seed_admin()` in `app/__init__.py` for production WSGI runners.

---

### Phase 2: Security & Authentication (Completed)
- [x] **Password Hashing:** Integrated `werkzeug.security` password hashing on the `User` model.
- [x] **Secure Login Flow & Atlas Compatibility:** Legacy accounts without password hash log in seamlessly with Name and Worker ID, setting a password upon first login.
- [x] **CSRF Protection:** Configured `Flask-WTF` `CSRFProtect` globally while exempting the REST API blueprint (`/api/*`).
- [x] **Role-Based Access Control (RBAC):** Hardened the `admin_required` decorator to redirect unauthenticated visitors to `/login`.

---

### Phase 3: UX & Layouts (Completed)
- [x] **Landing Page Navigation:** Added explicit "Sign In" and navigation action buttons in `app/templates/landing.html`.
- [x] **Role-Adaptive Shared Templates:** Dynamic inheritance from `base_admin.html` or `base_worker.html` depending on role.
- [x] **Centralized Company & Payment Configuration:** Centralized details in `config.py` via template context processor.
- [x] **Legacy Endpoint Cleanup:** Cleaned up unused routes and redirected legacy URLs.

---

### Phase 4: Features, Reliability & Dev Experience (Completed)
- [x] **Collision-Free Invoice Generation:** Implemented sequence inspection logic in `app/services/invoice_service.py`.
- [x] **User Deletion Route:** Added admin-only `POST /delete-user/<user_id>` with self-deletion safeguards.
- [x] **Invoice Deletion Route:** Added `POST /delete/<invoice_id>` with role validation.
- [x] **Zero-Config Local Dev Experience:** Automatic fallback to `mongomock` in development mode when local MongoDB is not running.
- [x] **MongoDB Inspector Tool:** Created [`read_db.py`](file:///home/nicholas/OpalPixel/read_db.py) to inspect Atlas collections.

---

### Phase 5: In-App Password Recovery & 4-Digit One-Time Code (Completed)
- [x] **Password Reset Request Modal:** In-app reset request button and modal in `login.html` and `login_split.html` (`POST /request-password-reset`).
- [x] **Admin In-App Notifications:** Header notification dropdown and sidebar badge displaying pending employee requests in `base_admin.html`.
- [x] **Admin Reset Management (`/password-requests`):** Admin route to approve requests, generate 4-digit codes, or cancel requests. Added direct code generation from `user_management.html`.
- [x] **Single-Use 4-Digit OTP Login & Forced Reset:** Immediate clearing of `reset_otp` upon login and forced redirection to `/reset-password`.
- [x] **Password Visibility Toggle:** Added visibility eye icon across all password inputs.

---

### Phase 6: Appwrite Decommissioning & Render Deployment Preparation (Completed)
- [x] **Complete Appwrite Removal:**
  - Removed `appwrite/` directory (`docker-compose.yml`, `.env.example`, `README.md`).
  - Removed `init_appwrite.py` diagnostics tool.
  - Removed `appwrite` dependency from `requirements.txt`.
  - Removed Appwrite settings from `config.py`, `.env`, `.env.example`, and `render.yaml`.
- [x] **Streamlined Storage Service (`app/services/storage_service.py`):**
  - Uses Cloudinary for cloud photo delivery with automatic fallback to local storage (`app/static/uploads/`).
  - Removed Appwrite SDK imports and credentials management.
- [x] **Updated Storage Test Suite (`tests/test_storage.py`):**
  - Tested Cloudinary upload success, Cloudinary network error local fallback, disallowed extensions, empty file uploads, and local directory fallback.
  - Test suite passes with 29/29 tests.
- [x] **Render.com Deployment Configuration:**
  - Configured [render.yaml](file:///home/nicholas/OpalPixel/render.yaml) blueprint specification for native Render Web Service hosting with Python 3.11, Gunicorn (`wsgi:app`), auto-generated secret keys, and MongoDB Atlas configuration.
  - Verified WSGI configuration compatibility with `gunicorn --check-config wsgi:app`.

---

### Blueprint Redesign & CRM Phases (Phases 0–5 Completed)

#### Phase 0 — Security & Bootstrap Safety
- [x] Env-driven admin bootstrap (`ADMIN_BOOTSTRAP_PASSWORD`, `ADMIN_BOOTSTRAP_ID`) with random generated fallback and forced password reset (`app/__init__.py`).
- [x] Worker ID + password sign-in (`app/auth/routes.py`), 2-step `/activate` flow with hashed 6-digit single-use codes (48 h expiry, 5-attempt cap), and Flask-Limiter throttling.
- [x] Pinned `requirements.txt` and added unauthenticated `/healthz` endpoint.

#### Phase 1 — Foundation & Unified Design System
- [x] Split models into `app/models/` package with `Counter`, `Settings`, `AuditLog`, and timezone-aware datetimes (`app/utils/datetime_utils.py`).
- [x] Centralized RBAC helpers in `app/utils/permissions.py` and money helpers/filter in `app/utils/money.py`.
- [x] Unified `app/templates/base.html`, `app/templates/components/ui.html`, compiled Tailwind CSS (`app/static/css/app.css`), and vendored HTMX/Alpine/Chart.js.
- [x] Admin-editable `Settings` collection (`app/services/settings_service.py`) replacing hard-coded bank/MoMo/company details.

#### Phase 2 — Customer CRM
- [x] `Customer` model (`CUS-0001` via `Counter`), phone normalization (`+233`), duplicate detection, merge wizard, archive/restore, notes, CSV import/export (`app/customers/routes.py`, `app/services/customer_service.py`).
- [x] HTMX customer picker component (`app/templates/customers/_picker.html`, `GET /customers/search`), invoice snapshot freezing on issue (`Invoice.customer_snapshot`), and "Repeat items from last invoice".
- [x] Idempotent migration script `scripts/migrate_customers.py` (`--dry-run` / `--commit`) and API `/api/v1/customers`.

#### Phase 3 — Partial Payments, Statuses & PDFs
- [x] Minor-unit money migration (`scripts/migrate_money.py`) and status migration (`scripts/migrate_status.py`).
- [x] Shared `invoice_service.build_invoice()`, `issue_invoice()`, `record_payment()`, and `void_invoice()` supporting `draft`, `sent`, `partial`, `paid`, `void`, and computed `overdue`.
- [x] Payment plans (`70/30` default), multiple receipts per invoice (`REC-0001-26`), edit lock after payment, and ReportLab PDF generation (`app/services/pdf_service.py`).

#### Phase 4 — Paginated Lists, Aggregation Dashboard & Reports
- [x] O(1)-query MongoDB aggregation pipelines for dashboard KPIs, 12-month revenue chart, top customers, receivables ageing, and staff breakdown (`app/services/report_service.py`).
- [x] 25/page pagination and filtering for invoices, payments, customers, and `AuditLog`-backed `/activity` (with redirects from `/document-logs` and `/logs`).
- [x] Merged `/team` tabs (Members + Reset requests) with user deactivation preserving document ownership.

#### Phase 5 — Reuse & Delivery
- [x] **Duplicate Invoice:** `POST /invoices/<id>/duplicate` clones items, customer, tax, discount, and plan into a fresh draft.
- [x] **Service Catalog:** `ServiceItem` model and `/catalog` blueprint with `/catalog/items.json` and builder dropdown integration.
- [x] **Recurring Invoices:** `RecurringSchedule` model, `app/services/recurring_service.py`, `scripts/run_recurring.py` CLI, and Render cron entry in `render.yaml`.
- [x] **Email Delivery:** `app/services/email_service.py` (SendGrid / SMTP / dry-run) for emailing invoices, payment reminders, and receipts (including from Record Payment modal) with `AuditLog` tracking.
- [x] **Public Read-Only Links:** Revocable HMAC-signed `/p/<token>` and `/p/<token>/pdf` routes.

---

## 3. How to Run & Verify

### Running the App Locally
```bash
source venv/bin/activate
python3 run.py
# or via WSGI:
python3 wsgi.py
```

### Running Recurring Invoices CLI
```bash
./venv/bin/python scripts/run_recurring.py
```

### Running Migration Scripts (Dry-Run First)
```bash
./venv/bin/python scripts/migrate_activation.py --dry-run
./venv/bin/python scripts/migrate_money.py --dry-run
./venv/bin/python scripts/migrate_status.py --dry-run
./venv/bin/python scripts/migrate_customers.py --dry-run
```

### Running with Gunicorn (Production Mode)
```bash
source venv/bin/activate
gunicorn wsgi:app
```

### Running the Automated Test Suite
```bash
./venv/bin/pytest
```
