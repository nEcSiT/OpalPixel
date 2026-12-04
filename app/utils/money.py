"""
Integer-minor-unit (pesewas) money helpers and Jinja formatting filters.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Union

NumberLike = Union[int, float, str, Decimal, None]


def to_minor(value: NumberLike) -> int:
    """Convert a major-unit value (e.g. '2,400.50' or Decimal('10.25')) to integer minor units."""
    if value is None or value == "":
        return 0
    if isinstance(value, int) and not isinstance(value, bool):
        return value * 100
    cleaned = str(value).strip().replace(",", "")
    if not cleaned:
        return 0
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid money amount: {value!r}") from exc
    return int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_minor(minor: int | None) -> Decimal:
    """Convert integer minor units to major-unit Decimal with 2 decimal places."""
    val = Decimal(minor or 0) / Decimal(100)
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def fmt(minor: int | None, symbol: str = "GH₵", include_symbol: bool = True) -> str:
    """Format integer minor units as e.g. 'GH₵ 2,400.00' or '2,400.00'."""
    major = from_minor(minor)
    formatted = f"{major:,.2f}"
    if include_symbol and symbol:
        return f"{symbol} {formatted}"
    return formatted


def fmt_major(value: NumberLike, symbol: str = "GH₵", include_symbol: bool = True) -> str:
    """Format a major-unit number/Decimal without floating-point drift."""
    if value is None or value == "":
        return fmt(0, symbol=symbol, include_symbol=include_symbol)
    try:
        dec = Decimal(str(value).replace(",", "").strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return fmt(0, symbol=symbol, include_symbol=include_symbol)
    formatted = f"{dec:,.2f}"
    if include_symbol and symbol:
        return f"{symbol} {formatted}"
    return formatted


def register_money_filters(app) -> None:
    """Register `|money` and `|money_plain` Jinja template filters."""

    def _get_symbol() -> str:
        try:
            from app.services.settings_service import get_company_context
            return get_company_context().get("currency_symbol", "GH₵")
        except Exception:
            return "GH₵"

    @app.template_filter("money")
    def money_filter(minor_or_val, is_minor: bool = True):
        sym = _get_symbol()
        if is_minor and isinstance(minor_or_val, int):
            return fmt(minor_or_val, symbol=sym, include_symbol=True)
        return fmt_major(minor_or_val, symbol=sym, include_symbol=True)

    @app.template_filter("money_plain")
    def money_plain_filter(minor_or_val, is_minor: bool = True):
        if is_minor and isinstance(minor_or_val, int):
            return fmt(minor_or_val, symbol="", include_symbol=False)
        return fmt_major(minor_or_val, symbol="", include_symbol=False)
