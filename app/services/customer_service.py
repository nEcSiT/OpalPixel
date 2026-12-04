"""
CRM service layer — customer CRUD, duplicate detection, phone normalization,
search, merge, stats aggregation, CSV import, and legacy invoice migration.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from typing import Any, Optional

from bson import ObjectId

from app.models.customer import (
    Customer,
    CustomerContact,
    CustomerNote,
    normalize_name,
    normalize_phone,
)
from app.models.invoice import CustomerSnapshot, Invoice
from app.services.audit_service import log as audit_log
from app.services.numbering import next_customer_number
from app.services.settings_service import get_company_context
from app.utils.datetime_utils import utcnow_aware


class CustomerValidationError(ValueError):
    """Raised when customer input fails validation."""


def find_duplicates(
    *,
    display_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    exclude_id: Any = None,
    limit: int = 3,
) -> list[dict]:
    """
    Find potential duplicate active customers ordered by confidence:
    1) exact normalized email
    2) exact normalized phone_e164
    3) exact normalized_name
    """
    matches: list[dict] = []
    seen_ids: set[str] = set()

    def _add(cust: Customer, reason: str) -> None:
        cid = str(cust.id)
        if exclude_id and cid == str(exclude_id):
            return
        if cid in seen_ids:
            return
        seen_ids.add(cid)
        matches.append({"customer": cust, "reason": reason})

    norm_email = (email or "").strip().lower()
    if norm_email:
        for c in Customer.objects(email=norm_email, status="active")[:limit]:
            _add(c, "same email")

    norm_phone = normalize_phone(phone)
    if norm_phone and len(matches) < limit:
        for c in Customer.objects(phone_e164=norm_phone, status="active")[:limit]:
            _add(c, "same phone")

    norm_nm = normalize_name(display_name)
    if norm_nm and len(matches) < limit:
        for c in Customer.objects(normalized_name=norm_nm, status="active")[:limit]:
            _add(c, "same name")

    return matches[:limit]


def _parse_optional_int(val: Any) -> int | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _parse_optional_bp(val: Any) -> int | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return max(0, int(round(float(val) * 100)))
    except (ValueError, TypeError):
        return None


def _parse_tags(raw: Any) -> list[str]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = raw.split(",")
    else:
        items = []
    return sorted({t.strip().lower() for t in items if t and t.strip()})


def create_customer(data: dict, actor, *, ignore_duplicates: bool = True) -> Customer:
    """Validate and persist a new Customer document."""
    display_name = (data.get("display_name") or "").strip()
    if not display_name:
        raise CustomerValidationError("Customer name is required.")

    email = (data.get("email") or "").strip().lower() or None
    phone = (data.get("phone") or "").strip() or None

    require_contact = get_company_context().get("require_customer_contact", True)
    if require_contact and not email and not phone:
        raise CustomerValidationError("Please provide at least a phone number or email address.")

    if not ignore_duplicates:
        dups = find_duplicates(display_name=display_name, email=email, phone=phone)
        if dups:
            raise CustomerValidationError(
                f"Possible duplicate customer: {dups[0]['customer'].display_name} ({dups[0]['reason']})."
            )

    kind = data.get("kind") if data.get("kind") in ("business", "individual") else "business"
    whatsapp = (data.get("whatsapp") or "").strip() or None
    if data.get("whatsapp_same_as_phone") and phone:
        whatsapp = phone

    default_tax_bp = data.get("default_tax_rate_bp")
    if default_tax_bp is None and "default_tax_pct" in data:
        default_tax_bp = _parse_optional_bp(data.get("default_tax_pct"))

    cust = Customer(
        customer_number=next_customer_number(),
        kind=kind,
        display_name=display_name,
        company_name=(data.get("company_name") or "").strip() or None,
        contact_person=(data.get("contact_person") or "").strip() or None,
        email=email,
        phone=phone,
        whatsapp=whatsapp,
        address_line=(data.get("address_line") or "").strip() or None,
        city=(data.get("city") or "").strip() or None,
        region=(data.get("region") or "").strip() or None,
        country=(data.get("country") or "Ghana").strip() or "Ghana",
        tin=(data.get("tin") or "").strip() or None,
        tags=_parse_tags(data.get("tags")),
        default_tax_rate_bp=default_tax_bp,
        default_payment_plan=(data.get("default_payment_plan") or "").strip() or None,
        default_due_in_days=_parse_optional_int(data.get("default_due_in_days")),
        status="active",
        created_by=actor.id,
    )

    initial_note = (data.get("note") or data.get("notes_text") or "").strip()
    if initial_note:
        cust.notes.append(
            CustomerNote(
                text=initial_note,
                author_id=actor.id,
                author_name=actor.full_name,
                created_at=utcnow_aware(),
            )
        )

    cust.save()
    audit_log(
        actor,
        "customer.created",
        "customer",
        cust.id,
        f"Created customer {cust.customer_number} ({cust.display_name})",
    )
    return cust


def update_customer(customer: Customer, data: dict, actor) -> Customer:
    """Update an existing Customer document."""
    if "display_name" in data:
        dn = (data.get("display_name") or "").strip()
        if not dn:
            raise CustomerValidationError("Customer name is required.")
        customer.display_name = dn

    if "kind" in data and data["kind"] in ("business", "individual"):
        customer.kind = data["kind"]

    for field in (
        "company_name",
        "contact_person",
        "phone",
        "whatsapp",
        "address_line",
        "city",
        "region",
        "tin",
    ):
        if field in data:
            setattr(customer, field, (data.get(field) or "").strip() or None)

    if data.get("whatsapp_same_as_phone") and customer.phone:
        customer.whatsapp = customer.phone

    if "country" in data:
        customer.country = (data.get("country") or "Ghana").strip() or "Ghana"

    if "email" in data:
        customer.email = (data.get("email") or "").strip().lower() or None

    require_contact = get_company_context().get("require_customer_contact", True)
    if require_contact and not customer.email and not customer.phone:
        raise CustomerValidationError("Please provide at least a phone number or email address.")

    if "tags" in data:
        customer.tags = _parse_tags(data.get("tags"))

    if "default_tax_rate_bp" in data:
        customer.default_tax_rate_bp = _parse_optional_int(data.get("default_tax_rate_bp"))
    elif "default_tax_pct" in data:
        customer.default_tax_rate_bp = _parse_optional_bp(data.get("default_tax_pct"))

    if "default_payment_plan" in data:
        customer.default_payment_plan = (data.get("default_payment_plan") or "").strip() or None
    if "default_due_in_days" in data:
        customer.default_due_in_days = _parse_optional_int(data.get("default_due_in_days"))

    customer.save()
    audit_log(
        actor,
        "customer.updated",
        "customer",
        customer.id,
        f"Updated customer {customer.customer_number} ({customer.display_name})",
    )
    return customer


def add_note(customer: Customer, text: str, actor) -> CustomerNote:
    """Append a dated note to a customer."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise CustomerValidationError("Note cannot be empty.")
    note = CustomerNote(
        text=cleaned,
        author_id=actor.id,
        author_name=actor.full_name,
        created_at=utcnow_aware(),
    )
    customer.notes.append(note)
    customer.save()
    audit_log(
        actor,
        "customer.note_added",
        "customer",
        customer.id,
        f"Added note on {customer.customer_number}",
    )
    return note


def archive_customer(customer: Customer, actor) -> Customer:
    customer.status = "archived"
    customer.save()
    audit_log(
        actor,
        "customer.archived",
        "customer",
        customer.id,
        f"Archived customer {customer.customer_number} ({customer.display_name})",
    )
    return customer


def restore_customer(customer: Customer, actor) -> Customer:
    customer.status = "active"
    customer.merged_into = None
    customer.save()
    audit_log(
        actor,
        "customer.restored",
        "customer",
        customer.id,
        f"Restored customer {customer.customer_number} ({customer.display_name})",
    )
    return customer


def merge_customers(
    keep: Customer,
    drop: Customer,
    field_choices: dict | None,
    actor,
) -> tuple[Customer, int]:
    """
    Merge *drop* into *keep*:
    - Reassign Invoice.customer_id from drop -> keep (snapshots stay untouched!).
    - Apply any field_choices where value == 'drop'.
    - Union tags, notes, contacts.
    - Mark drop.status = 'archived', drop.merged_into = keep.
    """
    if str(keep.id) == str(drop.id):
        raise CustomerValidationError("Cannot merge a customer with itself.")

    choices = field_choices or {}
    for attr in ("display_name", "company_name", "contact_person", "email", "phone", "address_line", "city", "region", "tin"):
        if choices.get(attr) == "drop" and getattr(drop, attr):
            setattr(keep, attr, getattr(drop, attr))

    keep.tags = sorted(set(keep.tags or []) | set(drop.tags or []))
    existing_note_keys = {(n.text, str(n.created_at)) for n in (keep.notes or [])}
    for note in drop.notes or []:
        if (note.text, str(note.created_at)) not in existing_note_keys:
            keep.notes.append(note)

    existing_contact_names = {(c.name or "").lower() for c in (keep.contacts or [])}
    for contact in drop.contacts or []:
        if (contact.name or "").lower() not in existing_contact_names:
            keep.contacts.append(contact)

    keep.save()

    # Re-point invoices without altering their frozen customer_snapshot!
    moved_invoices = Invoice.objects(customer_id=drop.id).update(set__customer_id=keep.id)

    drop.status = "archived"
    drop.merged_into = keep
    drop.save()

    audit_log(
        actor,
        "customer.merged",
        "customer",
        keep.id,
        f"Merged {drop.customer_number} ({drop.display_name}) into {keep.customer_number} ({keep.display_name}); moved {moved_invoices} invoice(s)",
    )
    return keep, moved_invoices


def search_customers(q: str, limit: int = 8) -> list[Customer]:
    """Search active customers by name, company, email, phone, or customer_number."""
    cleaned = (q or "").strip()
    if not cleaned:
        return list(Customer.objects(status="active").order_by("-updated_at")[:limit])

    escaped = re.escape(cleaned)
    query = Customer.objects(status="active").filter(
        __raw__={
            "$or": [
                {"display_name": {"$regex": escaped, "$options": "i"}},
                {"company_name": {"$regex": escaped, "$options": "i"}},
                {"email": {"$regex": escaped, "$options": "i"}},
                {"phone": {"$regex": escaped, "$options": "i"}},
                {"phone_e164": {"$regex": escaped, "$options": "i"}},
                {"customer_number": {"$regex": escaped, "$options": "i"}},
            ]
        }
    ).order_by("display_name")
    return list(query[:limit])


def find_or_create_for_legacy_payload(
    *,
    name: str,
    email: str | None = None,
    phone: str | None = None,
    address: str | None = None,
    actor=None,
) -> Customer:
    """
    Match an existing active Customer by duplicate rules, or create one when a
    legacy API/form payload submits `client_*` without `customer_id`.
    """
    dups = find_duplicates(display_name=name, email=email, phone=phone, limit=1)
    if dups:
        return dups[0]["customer"]

    kind = "business"
    cust = Customer(
        customer_number=next_customer_number(),
        kind=kind,
        display_name=(name or "").strip() or "Unnamed Customer",
        email=(email or "").strip().lower() or None,
        phone=(phone or "").strip() or None,
        address_line=(address or "").strip() or None,
        status="active",
        created_by=actor.id if actor else ObjectId(),
    )
    cust.save()
    if actor:
        audit_log(
            actor,
            "customer.created",
            "customer",
            cust.id,
            f"Created customer {cust.customer_number} ({cust.display_name}) from invoice",
        )
    return cust


def get_customer_stats(customer_ids: list[ObjectId] | None = None) -> dict[str, dict]:
    """Compute billed, paid, owing, invoice_count, and last_invoice_date per customer."""
    inv_query = Invoice.objects(customer_id__ne=None)
    if customer_ids is not None:
        if not customer_ids:
            return {}
        inv_query = inv_query.filter(customer_id__in=customer_ids)

    stats: dict[str, dict] = defaultdict(
        lambda: {
            "invoice_count": 0,
            "billed": 0.0,
            "paid": 0.0,
            "owing": 0.0,
            "last_invoice_date": None,
        }
    )
    for inv in inv_query:
        status = (inv.status or "").lower()
        if status == "void":
            continue
        cid = str(inv.customer_id)
        entry = stats[cid]
        entry["invoice_count"] += 1

        # Support both Phase 1-2 float `amount` and Phase 3 `total_minor`/`paid_minor`
        total_minor = getattr(inv, "total_minor", None)
        if total_minor is not None and total_minor > 0:
            total_val = total_minor / 100.0
        else:
            total_val = float(inv.amount or 0.0)

        paid_minor = getattr(inv, "paid_minor", None)
        if paid_minor is not None and paid_minor > 0:
            paid_val = paid_minor / 100.0
        elif status == "paid":
            paid_val = total_val
        else:
            paid_val = 0.0

        entry["billed"] += total_val
        entry["paid"] += paid_val
        entry["owing"] += max(0.0, total_val - paid_val)

        if inv.date_created:
            if entry["last_invoice_date"] is None or inv.date_created > entry["last_invoice_date"]:
                entry["last_invoice_date"] = inv.date_created

    return dict(stats)


def find_duplicate_pair(customers: list[Customer]) -> tuple[Customer, Customer, str] | None:
    """Return the first suspected duplicate pair in *customers* for the list banner."""
    by_email: dict[str, Customer] = {}
    by_phone: dict[str, Customer] = {}
    by_name: dict[str, Customer] = {}
    for c in customers:
        if c.status != "active":
            continue
        if c.email:
            if c.email in by_email:
                return (by_email[c.email], c, "share an email address")
            by_email[c.email] = c
        if c.phone_e164:
            if c.phone_e164 in by_phone:
                return (by_phone[c.phone_e164], c, "share a phone number")
            by_phone[c.phone_e164] = c
        if c.normalized_name:
            if c.normalized_name in by_name:
                return (by_name[c.normalized_name], c, "share the same name")
            by_name[c.normalized_name] = c
    return None


def migrate_customers_from_invoices(
    *,
    commit: bool = False,
    report_path: str | None = None,
) -> dict:
    """
    Idempotently create Customer records from legacy invoices lacking `customer_id`,
    link invoices, and freeze `customer_snapshot` from each invoice's original `client_*`.
    """
    invoices = list(Invoice.objects(customer_id=None).order_by("date_created"))
    if not invoices:
        return {"customers_created": 0, "invoices_linked": 0, "ambiguous_groups": 0, "committed": commit}

    groups: dict[str, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        em = (inv.client_email or "").strip().lower()
        ph = normalize_phone(inv.client_phone)
        nm = normalize_name(inv.client_name)
        key = f"email:{em}" if em else (f"phone:{ph}" if ph else f"name:{nm or str(inv.id)}")
        groups[key].append(inv)

    customers_created = 0
    invoices_linked = 0
    ambiguous_rows: list[list[str]] = []

    for key, inv_list in groups.items():
        # Detect ambiguity (same group key with differing phones/emails/names)
        names = {normalize_name(i.client_name) for i in inv_list if i.client_name}
        phones = {normalize_phone(i.client_phone) for i in inv_list if normalize_phone(i.client_phone)}
        emails = {(i.client_email or "").strip().lower() for i in inv_list if (i.client_email or "").strip()}
        if len(names) > 1 or len(phones) > 1 or len(emails) > 1:
            ambiguous_rows.append([
                key,
                " | ".join(sorted(names)),
                " | ".join(sorted(emails)),
                " | ".join(sorted(phones)),
                str(len(inv_list)),
            ])

        # Latest non-empty fields
        latest_name = next((i.client_name.strip() for i in reversed(inv_list) if i.client_name and i.client_name.strip()), "Customer")
        latest_email = next((i.client_email.strip().lower() for i in reversed(inv_list) if i.client_email and i.client_email.strip()), None)
        latest_phone = next((i.client_phone.strip() for i in reversed(inv_list) if i.client_phone and i.client_phone.strip()), None)
        latest_addr = next((i.client_address.strip() for i in reversed(inv_list) if i.client_address and i.client_address.strip()), None)

        # Check if a matching active customer already exists in DB
        dups = find_duplicates(display_name=latest_name, email=latest_email, phone=latest_phone, limit=1)
        if dups:
            cust = dups[0]["customer"]
        else:
            customers_created += 1
            cust = Customer(
                customer_number=next_customer_number() if commit else f"CUS-DRY-{customers_created:04d}",
                kind="business",
                display_name=latest_name,
                email=latest_email,
                phone=latest_phone,
                address_line=latest_addr,
                status="active",
                created_by=inv_list[0].user_id,
            )
            if commit:
                cust.save()

        for inv in inv_list:
            invoices_linked += 1
            if commit:
                inv.customer_id = cust.id
                if not inv.customer_snapshot:
                    inv.customer_snapshot = CustomerSnapshot(
                        name=inv.client_name or latest_name,
                        company="",
                        email=inv.client_email or "",
                        phone=inv.client_phone or "",
                        address=inv.client_address or "",
                        tin="",
                    )
                inv.save()

    if report_path and ambiguous_rows:
        with open(report_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Group Key", "Names", "Emails", "Phones", "Invoice Count"])
            w.writerows(ambiguous_rows)

    return {
        "customers_created": customers_created,
        "invoices_linked": invoices_linked,
        "ambiguous_groups": len(ambiguous_rows),
        "committed": commit,
    }


def parse_import_csv(raw_text: str) -> list[dict]:
    """Parse uploaded CSV text into normalized preview rows with duplicate hints."""
    reader = csv.DictReader(io.StringIO(raw_text))
    preview_rows: list[dict] = []
    for idx, row in enumerate(reader, start=1):
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        display_name = norm.get("name") or norm.get("display_name") or norm.get("client name") or norm.get("customer") or ""
        email = norm.get("email") or ""
        phone = norm.get("phone") or norm.get("telephone") or ""
        address = norm.get("address") or norm.get("address_line") or ""
        company = norm.get("company") or norm.get("company_name") or ""
        tin = norm.get("tin") or ""
        tags = norm.get("tags") or ""

        dups = find_duplicates(display_name=display_name, email=email, phone=phone, limit=1)
        error = None
        if not display_name:
            error = "Missing name"
        elif not email and not phone:
            error = "Missing email and phone"

        preview_rows.append({
            "row_num": idx,
            "display_name": display_name,
            "company_name": company,
            "email": email,
            "phone": phone,
            "address_line": address,
            "tin": tin,
            "tags": tags,
            "duplicate": dups[0] if dups else None,
            "error": error,
        })
    return preview_rows
