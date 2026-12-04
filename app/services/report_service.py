"""
Aggregation-powered dashboard and reporting service (O(1) queries regardless of scale).
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

from app.models import Customer, Invoice, Receipt, User
from app.utils.datetime_utils import ensure_aware, utcnow_aware


OPEN_STATUSES = ["sent", "partial", "Pending"]


def _naive_utc(dt: datetime) -> datetime:
    """Return naive UTC datetime for consistent MongoDB / mongomock comparisons."""
    if dt.tzinfo is not None:
        return dt.replace(tzinfo=None)
    return dt


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) + delta
    return idx // 12, (idx % 12) + 1


def _inv_total_expr() -> dict:
    """Use total_minor when > 0, else convert legacy float amount to minor units."""
    return {
        "$cond": [
            {"$gt": [{"$ifNull": ["$total_minor", 0]}, 0]},
            {"$ifNull": ["$total_minor", 0]},
            {"$round": [{"$multiply": [{"$ifNull": ["$amount", 0]}, 100]}, 0]},
        ]
    }


def _rec_amount_expr() -> dict:
    """Use amount_minor when > 0, else convert legacy float amount_paid to minor units."""
    return {
        "$cond": [
            {"$gt": [{"$ifNull": ["$amount_minor", 0]}, 0]},
            {"$ifNull": ["$amount_minor", 0]},
            {"$round": [{"$multiply": [{"$ifNull": ["$amount_paid", 0]}, 100]}, 0]},
        ]
    }


def _batch_customers(customer_ids) -> dict[str, Customer]:
    ids = [cid for cid in customer_ids if cid]
    if not ids:
        return {}
    return {str(c.id): c for c in Customer.objects(id__in=ids)}


def _batch_users(user_ids) -> dict[str, User]:
    ids = [uid for uid in user_ids if uid]
    if not ids:
        return {}
    return {str(u.id): u for u in User.objects(id__in=ids)}


def get_dashboard_data(user_id=None) -> dict:
    """
    Compute W2 dashboard KPIs, 12-month chart, needs-attention queue,
    recent invoices, and (for admin) top customers in O(1) database queries.
    """
    now = _naive_utc(utcnow_aware())
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cur_month_start = start_of_today.replace(day=1)
    prev_y, prev_m = _shift_month(now.year, now.month, -1)
    prev_month_start = datetime(prev_y, prev_m, 1)
    chart_start_y, chart_start_m = _shift_month(now.year, now.month, -11)
    chart_start = datetime(chart_start_y, chart_start_m, 1)

    inv_coll = Invoice.objects._collection
    rec_coll = Receipt.objects._collection

    base_inv_match: dict = {}
    worker_inv_ids = None
    if user_id is not None:
        base_inv_match["user_id"] = user_id
        worker_inv_ids = [i.id for i in Invoice.objects(user_id=user_id).only("id")]

    # 1. Open invoices KPI aggregation (outstanding, overdue, deposits due)
    open_match = {**base_inv_match, "status": {"$in": OPEN_STATUSES}}
    tot_expr = _inv_total_expr()
    bal_expr = {"$subtract": [tot_expr, {"$ifNull": ["$paid_minor", 0]}]}
    dep_target_expr = {
        "$cond": [
            {"$eq": ["$payment_plan", "full"]},
            tot_expr,
            {"$multiply": [tot_expr, 0.7]},
        ]
    }
    dep_due_expr = {"$subtract": [dep_target_expr, {"$ifNull": ["$paid_minor", 0]}]}
    overdue_cond = {"$and": [{"$ne": ["$due_date", None]}, {"$lt": ["$due_date", start_of_today]}]}

    open_agg = list(
        inv_coll.aggregate([
            {"$match": open_match},
            {
                "$group": {
                    "_id": None,
                    "outstanding_minor": {"$sum": {"$cond": [{"$gt": [bal_expr, 0]}, bal_expr, 0]}},
                    "outstanding_count": {"$sum": 1},
                    "overdue_minor": {"$sum": {"$cond": [overdue_cond, {"$cond": [{"$gt": [bal_expr, 0]}, bal_expr, 0]}, 0]}},
                    "overdue_count": {"$sum": {"$cond": [overdue_cond, 1, 0]}},
                    "deposits_due_minor": {"$sum": {"$cond": [{"$gt": [dep_due_expr, 0]}, dep_due_expr, 0]}},
                    "deposits_due_count": {"$sum": {"$cond": [{"$gt": [dep_due_expr, 0]}, 1, 0]}},
                }
            },
        ])
    )
    kpi_row = open_agg[0] if open_agg else {}
    outstanding_minor = int(kpi_row.get("outstanding_minor") or 0)
    outstanding_count = int(kpi_row.get("outstanding_count") or 0)
    overdue_minor = int(kpi_row.get("overdue_minor") or 0)
    overdue_count = int(kpi_row.get("overdue_count") or 0)
    deposits_due_minor = int(round(kpi_row.get("deposits_due_minor") or 0))
    deposits_due_count = int(kpi_row.get("deposits_due_count") or 0)

    # 2. Receipts collected by month for last 12 months (covers this month + prev month too)
    rec_match: dict = {"payment_date": {"$gte": chart_start}}
    if worker_inv_ids is not None:
        rec_match["invoice_id"] = {"$in": worker_inv_ids}

    rec_monthly_rows = list(
        rec_coll.aggregate([
            {"$match": rec_match},
            {
                "$group": {
                    "_id": {"y": {"$year": "$payment_date"}, "m": {"$month": "$payment_date"}},
                    "total_minor": {"$sum": {"$ifNull": ["$amount_minor", 0]}},
                }
            },
        ])
    )
    collected_by_ym = {
        (r["_id"]["y"], r["_id"]["m"]): int(r["total_minor"] or 0)
        for r in rec_monthly_rows
        if r.get("_id")
    }
    paid_month_minor = collected_by_ym.get((now.year, now.month), 0)
    paid_prev_month_minor = collected_by_ym.get((prev_y, prev_m), 0)
    if paid_prev_month_minor > 0:
        paid_month_pct = round(((paid_month_minor - paid_prev_month_minor) / paid_prev_month_minor) * 100, 1)
    else:
        paid_month_pct = None

    # 3. 12-month Invoiced series
    inv_chart_match = {
        **base_inv_match,
        "status": {"$nin": ["void", "Void"]},
        "date_created": {"$gte": chart_start},
    }
    inv_monthly_rows = list(
        inv_coll.aggregate([
            {"$match": inv_chart_match},
            {
                "$group": {
                    "_id": {"y": {"$year": "$date_created"}, "m": {"$month": "$date_created"}},
                    "total_minor": {"$sum": {"$ifNull": ["$total_minor", 0]}},
                }
            },
        ])
    )
    invoiced_by_ym = {
        (r["_id"]["y"], r["_id"]["m"]): int(r["total_minor"] or 0)
        for r in inv_monthly_rows
        if r.get("_id")
    }

    chart_labels: list[str] = []
    chart_collected: list[float] = []
    chart_invoiced: list[float] = []
    for offset in range(-11, 1):
        yy, mm = _shift_month(now.year, now.month, offset)
        chart_labels.append(datetime(yy, mm, 1).strftime("%b %y"))
        chart_collected.append(round(collected_by_ym.get((yy, mm), 0) / 100.0, 2))
        chart_invoiced.append(round(invoiced_by_ym.get((yy, mm), 0) / 100.0, 2))

    # 4. Needs attention + Draft count + Recent 5
    draft_q = Invoice.objects(status="draft")
    if user_id is not None:
        draft_q = draft_q.filter(user_id=user_id)
    drafts_count = draft_q.count()

    overdue_q = Invoice.objects(status__in=OPEN_STATUSES, due_date__lt=start_of_today)
    if user_id is not None:
        overdue_q = overdue_q.filter(user_id=user_id)
    overdue_invoices = list(overdue_q.order_by("due_date").limit(4))

    deposit_q = Invoice.objects(status__in=OPEN_STATUSES)
    if user_id is not None:
        deposit_q = deposit_q.filter(user_id=user_id)
    deposit_candidates = list(deposit_q.order_by("-date_created").limit(12))
    overdue_ids = {str(i.id) for i in overdue_invoices}
    deposit_invoices = [
        i for i in deposit_candidates
        if str(i.id) not in overdue_ids and i.deposit_due_minor > 0
    ][:3]

    recent_q = Invoice.objects()
    if user_id is not None:
        recent_q = recent_q.filter(user_id=user_id)
    recent_invoices = list(recent_q.order_by("-date_created").limit(5))

    # 5. Top customers this year (admin only)
    top_customers: list[dict] = []
    if user_id is None:
        year_start = datetime(now.year, 1, 1)
        top_cust_rows = list(
            inv_coll.aggregate([
                {
                    "$match": {
                        "status": {"$nin": ["void", "Void"]},
                        "customer_id": {"$ne": None},
                        "date_created": {"$gte": year_start},
                    }
                },
                {
                    "$group": {
                        "_id": "$customer_id",
                        "billed_minor": {"$sum": {"$ifNull": ["$total_minor", 0]}},
                        "paid_minor": {"$sum": {"$ifNull": ["$paid_minor", 0]}},
                        "count": {"$sum": 1},
                    }
                },
                {"$sort": {"billed_minor": -1}},
                {"$limit": 5},
            ])
        )
        cust_map = _batch_customers([r["_id"] for r in top_cust_rows])
        for r in top_cust_rows:
            c = cust_map.get(str(r["_id"]))
            if c:
                top_customers.append({
                    "customer": c,
                    "billed_minor": int(r["billed_minor"] or 0),
                    "paid_minor": int(r["paid_minor"] or 0),
                    "count": int(r["count"] or 0),
                })

    return {
        "kpis": {
            "outstanding_minor": outstanding_minor,
            "outstanding_count": outstanding_count,
            "overdue_minor": overdue_minor,
            "overdue_count": overdue_count,
            "paid_month_minor": paid_month_minor,
            "paid_prev_month_minor": paid_prev_month_minor,
            "paid_month_pct": paid_month_pct,
            "deposits_due_minor": deposits_due_minor,
            "deposits_due_count": deposits_due_count,
            "drafts_count": drafts_count,
        },
        "chart": {
            "labels": chart_labels,
            "collected": chart_collected,
            "invoiced": chart_invoiced,
        },
        "attention": {
            "overdue": [
                {
                    "invoice": inv,
                    "days_overdue": max(1, (start_of_today.date() - ensure_aware(inv.due_date).date()).days) if inv.due_date else 0,
                }
                for inv in overdue_invoices
            ],
            "deposits": deposit_invoices,
            "drafts_count": drafts_count,
        },
        "recent_invoices": recent_invoices,
        "top_customers": top_customers,
        "today_date": start_of_today.date(),
    }


def get_reports_data(selected_year: int, selected_month: int | None = None) -> dict:
    """
    Compute W13 financial analytics, receivables ageing, top customers,
    and revenue by staff member using aggregation pipelines.
    """
    now = _naive_utc(utcnow_aware())
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    inv_coll = Invoice.objects._collection
    rec_coll = Receipt.objects._collection
    cust_coll = Customer.objects._collection

    # Available years from Invoice
    year_rows = list(
        inv_coll.aggregate([
            {"$match": {"date_created": {"$ne": None}}},
            {"$group": {"_id": {"$year": "$date_created"}}},
            {"$sort": {"_id": -1}},
        ])
    )
    available_years = [int(r["_id"]) for r in year_rows if r.get("_id")] or [now.year]
    if selected_year not in available_years:
        available_years = sorted(set(available_years + [selected_year]), reverse=True)

    # Date window for selected year / month
    if selected_month:
        dim = calendar.monthrange(selected_year, selected_month)[1]
        period_start = datetime(selected_year, selected_month, 1)
        period_end = datetime(selected_year, selected_month, dim, 23, 59, 59, 999999)
    else:
        period_start = datetime(selected_year, 1, 1)
        period_end = datetime(selected_year, 12, 31, 23, 59, 59, 999999)

    year_start = datetime(selected_year, 1, 1)
    year_end = datetime(selected_year, 12, 31, 23, 59, 59, 999999)
    prev_year_start = datetime(selected_year - 1, 1, 1)
    prev_year_end = datetime(selected_year - 1, 12, 31, 23, 59, 59, 999999)

    # 1. Period KPI summary (Invoiced, Outstanding, Avg invoice, counts)
    period_inv_match = {
        "status": {"$nin": ["void", "Void"]},
        "date_created": {"$gte": period_start, "$lte": period_end},
    }
    period_agg = list(
        inv_coll.aggregate([
            {"$match": period_inv_match},
            {
                "$project": {
                    "total": {"$ifNull": ["$total_minor", 0]},
                    "paid": {"$ifNull": ["$paid_minor", 0]},
                    "balance": {
                        "$max": [
                            0,
                            {"$subtract": [{"$ifNull": ["$total_minor", 0]}, {"$ifNull": ["$paid_minor", 0]}]},
                        ]
                    },
                    "status_lower": {"$toLower": {"$ifNull": ["$status", ""]}},
                    "is_overdue": {
                        "$cond": [
                            {
                                "$and": [
                                    {"$in": ["$status", OPEN_STATUSES]},
                                    {"$ne": ["$due_date", None]},
                                    {"$lt": ["$due_date", start_of_today]},
                                ]
                            },
                            1,
                            0,
                        ]
                    },
                }
            },
            {
                "$group": {
                    "_id": None,
                    "invoiced_minor": {"$sum": "$total"},
                    "invoice_paid_minor": {"$sum": "$paid"},
                    "outstanding_minor": {
                        "$sum": {"$cond": [{"$in": ["$status_lower", ["sent", "partial", "pending"]]}, "$balance", 0]}
                    },
                    "invoice_count": {"$sum": 1},
                    "paid_count": {"$sum": {"$cond": [{"$eq": ["$status_lower", "paid"]}, 1, 0]}},
                    "open_count": {
                        "$sum": {"$cond": [{"$in": ["$status_lower", ["sent", "partial", "pending"]]}, 1, 0]}
                    },
                    "draft_count": {"$sum": {"$cond": [{"$eq": ["$status_lower", "draft"]}, 1, 0]}},
                    "overdue_count": {"$sum": "$is_overdue"},
                }
            },
        ])
    )
    p_row = period_agg[0] if period_agg else {}
    invoiced_minor = int(p_row.get("invoiced_minor") or 0)
    outstanding_minor = int(p_row.get("outstanding_minor") or 0)
    invoice_count = int(p_row.get("invoice_count") or 0)
    paid_count = int(p_row.get("paid_count") or 0)
    open_count = int(p_row.get("open_count") or 0)
    overdue_count = int(p_row.get("overdue_count") or 0)
    avg_invoice_minor = int(round(invoiced_minor / invoice_count)) if invoice_count else 0

    # Collected in period from Receipt
    rec_period_agg = list(
        rec_coll.aggregate([
            {"$match": {"payment_date": {"$gte": period_start, "$lte": period_end}}},
            {"$group": {"_id": None, "collected_minor": {"$sum": {"$ifNull": ["$amount_minor", 0]}}, "count": {"$sum": 1}}},
        ])
    )
    collected_minor = int(rec_period_agg[0]["collected_minor"]) if rec_period_agg else 0
    receipt_count = int(rec_period_agg[0]["count"]) if rec_period_agg else 0

    # New customers in period
    new_customers_count = cust_coll.count_documents({"created_at": {"$gte": period_start, "$lte": period_end}})

    # YoY collected growth
    yr_rec_rows = list(
        rec_coll.aggregate([
            {"$match": {"payment_date": {"$gte": prev_year_start, "$lte": year_end}}},
            {
                "$group": {
                    "_id": {"$year": "$payment_date"},
                    "collected_minor": {"$sum": {"$ifNull": ["$amount_minor", 0]}},
                }
            },
        ])
    )
    yr_rec_map = {int(r["_id"]): int(r["collected_minor"] or 0) for r in yr_rec_rows if r.get("_id")}
    cur_yr_col = yr_rec_map.get(selected_year, 0)
    prev_yr_col = yr_rec_map.get(selected_year - 1, 0)
    revenue_growth = round(((cur_yr_col - prev_yr_col) / prev_yr_col) * 100, 1) if prev_yr_col > 0 else 0.0

    # 2. Monthly Invoiced vs Collected for selected_year
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    m_inv_rows = list(
        inv_coll.aggregate([
            {"$match": {"status": {"$nin": ["void", "Void"]}, "date_created": {"$gte": year_start, "$lte": year_end}}},
            {
                "$group": {
                    "_id": {"$month": "$date_created"},
                    "invoiced": {"$sum": {"$ifNull": ["$total_minor", 0]}},
                }
            },
        ])
    )
    m_rec_rows = list(
        rec_coll.aggregate([
            {"$match": {"payment_date": {"$gte": year_start, "$lte": year_end}}},
            {
                "$group": {
                    "_id": {"$month": "$payment_date"},
                    "collected": {"$sum": {"$ifNull": ["$amount_minor", 0]}},
                }
            },
        ])
    )
    m_inv_map = {int(r["_id"]): round(int(r["invoiced"] or 0) / 100.0, 2) for r in m_inv_rows if r.get("_id")}
    m_rec_map = {int(r["_id"]): round(int(r["collected"] or 0) / 100.0, 2) for r in m_rec_rows if r.get("_id")}
    monthly_invoiced = [m_inv_map.get(m, 0.0) for m in range(1, 13)]
    monthly_collected = [m_rec_map.get(m, 0.0) for m in range(1, 13)]

    # 3. Receivables ageing (all currently open invoices)
    d30 = start_of_today - timedelta(days=30)
    d60 = start_of_today - timedelta(days=60)
    ageing_rows = list(
        inv_coll.aggregate([
            {"$match": {"status": {"$in": OPEN_STATUSES}}},
            {
                "$project": {
                    "balance": {
                        "$max": [0, {"$subtract": [{"$ifNull": ["$total_minor", 0]}, {"$ifNull": ["$paid_minor", 0]}]}]
                    },
                    "bucket": {
                        "$cond": [
                            {"$or": [{"$eq": ["$due_date", None]}, {"$gte": ["$due_date", start_of_today]}]},
                            "current",
                            {
                                "$cond": [
                                    {"$gte": ["$due_date", d30]},
                                    "1_30",
                                    {
                                        "$cond": [
                                            {"$gte": ["$due_date", d60]},
                                            "31_60",
                                            "60_plus",
                                        ]
                                    },
                                ]
                            },
                        ]
                    },
                }
            },
            {"$group": {"_id": "$bucket", "amount_minor": {"$sum": "$balance"}, "count": {"$sum": 1}}},
        ])
    )
    ageing_map = {r["_id"]: {"minor": int(r["amount_minor"] or 0), "count": int(r["count"] or 0)} for r in ageing_rows}
    ageing = {
        "current": ageing_map.get("current", {"minor": 0, "count": 0}),
        "1_30": ageing_map.get("1_30", {"minor": 0, "count": 0}),
        "31_60": ageing_map.get("31_60", {"minor": 0, "count": 0}),
        "60_plus": ageing_map.get("60_plus", {"minor": 0, "count": 0}),
    }

    # 4. Top customers (period)
    top_cust_rows = list(
        inv_coll.aggregate([
            {"$match": {**period_inv_match, "customer_id": {"$ne": None}}},
            {
                "$group": {
                    "_id": "$customer_id",
                    "billed_minor": {"$sum": {"$ifNull": ["$total_minor", 0]}},
                    "paid_minor": {"$sum": {"$ifNull": ["$paid_minor", 0]}},
                    "count": {"$sum": 1},
                }
            },
            {"$sort": {"billed_minor": -1}},
            {"$limit": 10},
        ])
    )
    cust_map = _batch_customers([r["_id"] for r in top_cust_rows])
    top_customers = []
    for r in top_cust_rows:
        c = cust_map.get(str(r["_id"]))
        billed_m = int(r["billed_minor"] or 0)
        paid_m = int(r["paid_minor"] or 0)
        if c:
            top_customers.append({
                "customer": c,
                "count": int(r["count"] or 0),
                "billed_minor": billed_m,
                "paid_minor": paid_m,
                "owing_minor": max(0, billed_m - paid_m),
            })

    # 5. Revenue by staff member (period)
    staff_rows = list(
        inv_coll.aggregate([
            {"$match": period_inv_match},
            {
                "$group": {
                    "_id": "$user_id",
                    "invoiced_minor": {"$sum": {"$ifNull": ["$total_minor", 0]}},
                    "collected_minor": {"$sum": {"$ifNull": ["$paid_minor", 0]}},
                    "invoice_count": {"$sum": 1},
                }
            },
            {"$sort": {"collected_minor": -1, "invoiced_minor": -1}},
        ])
    )
    user_map = _batch_users([r["_id"] for r in staff_rows])
    staff_stats = []
    for r in staff_rows:
        u = user_map.get(str(r["_id"]))
        if u:
            staff_stats.append({
                "user": u,
                "full_name": u.full_name,
                "image_path": u.image_path,
                "invoiced_minor": int(r["invoiced_minor"] or 0),
                "collected_minor": int(r["collected_minor"] or 0),
                "invoice_count": int(r["invoice_count"] or 0),
            })

    return {
        "available_years": available_years,
        "selected_year": str(selected_year),
        "selected_month": str(selected_month) if selected_month else "",
        "kpis": {
            "invoiced_minor": invoiced_minor,
            "collected_minor": collected_minor,
            "outstanding_minor": outstanding_minor,
            "avg_invoice_minor": avg_invoice_minor,
            "new_customers": new_customers_count,
            "invoice_count": invoice_count,
            "paid_count": paid_count,
            "open_count": open_count,
            "overdue_count": overdue_count,
            "receipt_count": receipt_count,
            "revenue_growth": revenue_growth,
        },
        "charts": {
            "month_names": month_names,
            "monthly_invoiced": monthly_invoiced,
            "monthly_collected": monthly_collected,
            "ageing_labels": ["Current", "1–30 days", "31–60 days", "60+ days"],
            "ageing_values": [
                round(ageing["current"]["minor"] / 100.0, 2),
                round(ageing["1_30"]["minor"] / 100.0, 2),
                round(ageing["31_60"]["minor"] / 100.0, 2),
                round(ageing["60_plus"]["minor"] / 100.0, 2),
            ],
        },
        "ageing": ageing,
        "top_customers": top_customers,
        "staff_stats": staff_stats,
    }


def get_user_invoice_stats() -> dict[str, dict]:
    """Aggregate invoice count and collected minor units per user_id in a single query."""
    rows = list(
        Invoice.objects._collection.aggregate([
            {"$match": {"status": {"$nin": ["void", "Void"]}}},
            {
                "$group": {
                    "_id": "$user_id",
                    "invoice_count": {"$sum": 1},
                    "revenue_minor": {"$sum": {"$ifNull": ["$paid_minor", 0]}},
                }
            },
        ])
    )
    return {
        str(r["_id"]): {
            "invoice_count": int(r.get("invoice_count") or 0),
            "revenue_minor": int(r.get("revenue_minor") or 0),
        }
        for r in rows
        if r.get("_id")
    }


def query_invoices_page(
    user,
    *,
    q: str = "",
    status: str = "all",
    customer_id: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 25,
) -> dict:
    """Paginated, searchable, filterable invoice list with O(1) chip counts."""
    import re
    from mongoengine.queryset.visitor import Q

    now = _naive_utc(utcnow_aware())
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    is_admin = getattr(user, "role", None) == "admin"

    base_q = Invoice.objects()
    base_match: dict = {}
    if not is_admin:
        base_q = base_q.filter(user_id=user.id)
        base_match["user_id"] = user.id

    # Chip counts via 1 aggregation over base scope
    count_rows = list(
        Invoice.objects._collection.aggregate([
            {"$match": base_match},
            {
                "$project": {
                    "s": {"$toLower": {"$ifNull": ["$status", ""]}},
                    "overdue": {
                        "$cond": [
                            {
                                "$and": [
                                    {"$in": ["$status", OPEN_STATUSES]},
                                    {"$ne": ["$due_date", None]},
                                    {"$lt": ["$due_date", start_of_today]},
                                ]
                            },
                            1,
                            0,
                        ]
                    },
                }
            },
            {
                "$group": {
                    "_id": None,
                    "all": {"$sum": 1},
                    "draft": {"$sum": {"$cond": [{"$eq": ["$s", "draft"]}, 1, 0]}},
                    "sent": {"$sum": {"$cond": [{"$in": ["$s", ["sent", "pending"]]}, 1, 0]}},
                    "partial": {"$sum": {"$cond": [{"$eq": ["$s", "partial"]}, 1, 0]}},
                    "paid": {"$sum": {"$cond": [{"$eq": ["$s", "paid"]}, 1, 0]}},
                    "void": {"$sum": {"$cond": [{"$eq": ["$s", "void"]}, 1, 0]}},
                    "overdue": {"$sum": "$overdue"},
                }
            },
        ])
    )
    cr = count_rows[0] if count_rows else {}
    counts = {
        "all": int(cr.get("all") or 0),
        "draft": int(cr.get("draft") or 0),
        "sent": int(cr.get("sent") or 0),
        "partial": int(cr.get("partial") or 0),
        "paid": int(cr.get("paid") or 0),
        "overdue": int(cr.get("overdue") or 0),
        "void": int(cr.get("void") or 0),
    }

    filt = base_q
    clean_q = (q or "").strip()
    if clean_q:
        pat = re.compile(re.escape(clean_q), re.IGNORECASE)
        filt = filt.filter(
            Q(invoice_number=pat)
            | Q(client_name=pat)
            | Q(client_phone=pat)
            | Q(client_email=pat)
        )

    clean_status = (status or "all").strip().lower()
    if clean_status == "overdue":
        filt = filt.filter(status__in=OPEN_STATUSES, due_date__lt=start_of_today)
    elif clean_status == "sent":
        filt = filt.filter(status__in=["sent", "Pending"])
    elif clean_status in ("draft", "partial", "paid", "void"):
        filt = filt.filter(status=clean_status)

    if customer_id:
        try:
            filt = filt.filter(customer_id=customer_id)
        except Exception:
            pass

    if date_from:
        try:
            df = datetime.strptime(date_from, "%Y-%m-%d")
            filt = filt.filter(date_created__gte=df)
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.strptime(date_to, "%Y-%m-%d").replace(hour=23, minute=59, second=59, microsecond=999999)
            filt = filt.filter(date_created__lte=dt)
        except ValueError:
            pass

    total = filt.count()
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    items = list(filt.order_by("-date_created").skip((page - 1) * per_page).limit(per_page))
    customers_map = _batch_customers([i.customer_id for i in items])

    return {
        "invoices": items,
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "counts": counts,
        "customers_map": customers_map,
    }


def query_payments_page(
    user,
    *,
    q: str = "",
    method: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 25,
) -> dict:
    """Paginated, searchable, filterable payments (receipts) list with batch lookups."""
    import re
    from mongoengine.queryset.visitor import Q

    is_admin = getattr(user, "role", None) == "admin"
    filt = Receipt.objects()

    if not is_admin:
        my_inv_ids = [i.id for i in Invoice.objects(user_id=user.id).only("id")]
        filt = filt.filter(invoice_id__in=my_inv_ids)

    clean_method = (method or "").strip().lower()
    if clean_method in ("momo", "bank", "cash", "other"):
        filt = filt.filter(method=clean_method)

    if date_from:
        try:
            df = datetime.strptime(date_from, "%Y-%m-%d")
            filt = filt.filter(payment_date__gte=df)
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.strptime(date_to, "%Y-%m-%d").replace(hour=23, minute=59, second=59, microsecond=999999)
            filt = filt.filter(payment_date__lte=dt)
        except ValueError:
            pass

    clean_q = (q or "").strip()
    if clean_q:
        pat = re.compile(re.escape(clean_q), re.IGNORECASE)
        inv_match_q = Invoice.objects(Q(invoice_number=pat) | Q(client_name=pat))
        if not is_admin:
            inv_match_q = inv_match_q.filter(user_id=user.id)
        matched_inv_ids = [i.id for i in inv_match_q.only("id").limit(200)]
        filt = filt.filter(
            Q(receipt_number=pat)
            | Q(reference=pat)
            | Q(invoice_id__in=matched_inv_ids)
        )

    total = filt.count()
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    items = list(filt.order_by("-payment_date").skip((page - 1) * per_page).limit(per_page))

    inv_ids = [r.invoice_id for r in items if r.invoice_id]
    invoices_map = {str(i.id): i for i in Invoice.objects(id__in=inv_ids)} if inv_ids else {}
    cust_ids = [r.customer_id or (invoices_map.get(str(r.invoice_id)).customer_id if invoices_map.get(str(r.invoice_id)) else None) for r in items]
    customers_map = _batch_customers(cust_ids)

    return {
        "receipts": items,
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "invoices_map": invoices_map,
        "customers_map": customers_map,
    }


def query_activity_page(
    *,
    actor_id: str = "",
    action_type: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    per_page: int = 25,
) -> dict:
    """Paginated AuditLog query with batch actor resolution."""
    from app.models import AuditLog

    filt = AuditLog.objects()
    if actor_id:
        try:
            filt = filt.filter(actor_id=actor_id)
        except Exception:
            pass
    if action_type:
        filt = filt.filter(action__startswith=action_type)
    if date_from:
        try:
            df = datetime.strptime(date_from, "%Y-%m-%d")
            filt = filt.filter(created_at__gte=df)
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.strptime(date_to, "%Y-%m-%d").replace(hour=23, minute=59, second=59, microsecond=999999)
            filt = filt.filter(created_at__lte=dt)
        except ValueError:
            pass

    total = filt.count()
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    logs = list(filt.order_by("-created_at").skip((page - 1) * per_page).limit(per_page))
    users_map = _batch_users([entry.actor_id for entry in logs])
    return {
        "logs": logs,
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "users_map": users_map,
    }
