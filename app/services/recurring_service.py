"""
Recurring invoice schedule execution service.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

from app.models import Customer, RecurringSchedule, User
from app.services import invoice_service
from app.services.audit_service import log as audit_log
from app.services.settings_service import get_company_context
from app.utils.datetime_utils import ensure_aware, utcnow_aware


def advance_schedule_date(dt: datetime, frequency: str) -> datetime:
    """Advance *dt* by one month or one year, clamping day-of-month cleanly."""
    dt = ensure_aware(dt)
    if frequency == "yearly":
        new_year = dt.year + 1
        max_day = calendar.monthrange(new_year, dt.month)[1]
        return dt.replace(year=new_year, day=min(dt.day, max_day))

    # monthly
    month = dt.month + 1
    year = dt.year
    if month > 12:
        month = 1
        year += 1
    max_day = calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, max_day))


def run_schedule_once(sched: RecurringSchedule, actor: User | None = None, *, run_date: datetime | None = None):
    """Execute a single recurring schedule, creating a draft or sent invoice."""
    now = run_date or utcnow_aware()
    cust = Customer.objects(id=sched.customer_id).first()
    if not cust:
        return None

    owner = actor or User.objects(id=sched.created_by).first() or User.objects(role="admin").first()
    if not owner:
        return None

    company = get_company_context()
    due_days = cust.default_due_in_days or company.get("default_due_in_days") or 14
    due_dt = now + timedelta(days=int(due_days))

    items_payload = [
        {
            "description": it.description,
            "quantity": str(it.quantity),
            "unit_price_minor": it.unit_price_minor,
        }
        for it in (sched.items or [])
    ]
    if not items_payload:
        return None

    inv = invoice_service.build_invoice(
        {
            "customer_id": str(cust.id),
            "issue_date": now.strftime("%Y-%m-%d"),
            "due_date": due_dt.strftime("%Y-%m-%d"),
            "tax_rate_bp": sched.tax_rate_bp or 0,
            "discount_minor": sched.discount_minor or 0,
            "payment_plan": sched.payment_plan or "70/30",
            "notes": sched.notes or "",
            "items": items_payload,
        },
        owner,
        issue=bool(sched.auto_send),
    )

    sched.last_run_at = now
    sched.next_run_date = advance_schedule_date(sched.next_run_date or now, sched.frequency or "monthly")
    sched.save()

    audit_log(
        owner,
        "invoice.recurring_created",
        "invoice",
        inv.id,
        f"Recurring schedule '{sched.title}' generated {inv.status} invoice {inv.invoice_number}",
        meta={"schedule_id": str(sched.id), "frequency": sched.frequency},
    )
    return inv


def run_due_schedules(as_of: datetime | None = None) -> list:
    """Run all active recurring schedules whose next_run_date <= as_of (default: end of today)."""
    now = as_of or utcnow_aware()
    cutoff = now.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=None)
    due_schedules = list(
        RecurringSchedule.objects(active=True, next_run_date__lte=cutoff).order_by("next_run_date")
    )
    created = []
    for sched in due_schedules:
        inv = run_schedule_once(sched, run_date=now)
        if inv:
            created.append(inv)
    return created
