# OpalPixel Development Log & Roadmap

**Current Status:** Active & Fully Tested (All 29 automated tests passing)  
**Last Updated:** September 2026  
**Repository:** OpalPixel

---

## 1. Executive Summary & Terminal Resume

### Architecture Decisions & Scope
- **Database:** MongoDB (MongoDB Atlas / local MongoEngine) remains the authoritative database for all documents: `User`, `Invoice`, `Receipt`, and `PasswordResetRequest`.
- **File & Image Storage:** Cloudinary Image CDN is integrated for worker profile photos, with zero-config local disk storage fallback (`app/static/uploads/`). Appwrite has been completely decommissioned and removed from the codebase.
- **Hosting & Deployment:** Render.com native web service configuration via [`render.yaml`](file:///home/nicholas/OpalPixel/render.yaml) using Python 3.11, Gunicorn WSGI runner (`wsgi:app`), auto-generated secrets, and MongoDB Atlas database connectivity.
- **Verification:** Automated test suite runs via `./venv/bin/pytest` with **29/29 tests passing**.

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

## 3. Pending Tasks / Next Steps

The following tasks represent the next phase of development enhancements:

### High Priority
- [ ] **1. PDF Generation Service:**
  - Add server-side PDF generation for invoices and receipts (e.g., using WeasyPrint, pdfkit, or ReportLab) to enable one-click PDF downloading in addition to print styling.
- [ ] **2. Production Environment Validation:**
  - Provide health check endpoint (`/healthz`) to verify MongoDB Atlas connection latency and Cloudinary storage health.
- [ ] **3. Email Notifications:**
  - Implement email delivery (via SendGrid / SMTP) to send invoice receipts and payment reminder notices directly to `client_email`.

### Medium Priority
- [ ] **4. Client Token View (Public Portal):**
  - Allow clients to view a read-only invoice receipt link using a secure HMAC token (e.g. `/view/invoice/<token>`) without requiring an account.
- [ ] **5. Audit Logging:**
  - Introduce an explicit `ActivityLog` collection tracking sensitive events (user role modification, invoice status overrides, deletion).

---

## 4. How to Run & Verify

### Running the App Locally
```bash
source venv/bin/activate
python3 run.py
# or via WSGI:
python3 wsgi.py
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
*Expected: 29 passed.*
