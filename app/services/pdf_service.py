"""
Server-side PDF generation for Invoices and Payment Receipts using ReportLab.
Layout follows Blueprint W12: A4, 20 mm margins, black on white, opal accent rule.
"""

from __future__ import annotations

import io
import os
from functools import lru_cache

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.services.settings_service import get_company_context
from app.utils.money import fmt


OPAL_ACCENT = colors.HexColor("#0E8F83")
INK_900 = colors.HexColor("#0B0B0C")
INK_500 = colors.HexColor("#6B6E76")
INK_200 = colors.HexColor("#E2E4E9")


@lru_cache(maxsize=1)
def _resolve_fonts() -> tuple[str, str, bool]:
    """Register DejaVuSans (supports GH₵ glyph) if available; else Helvetica."""
    reg_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    if os.path.exists(reg_path) and os.path.exists(bold_path):
        try:
            if "OpalSans" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("OpalSans", reg_path))
                pdfmetrics.registerFont(TTFont("OpalSans-Bold", bold_path))
            return "OpalSans", "OpalSans-Bold", True
        except Exception:
            pass
    return "Helvetica", "Helvetica-Bold", False


def _money_text(minor: int | None, symbol: str, supports_unicode: bool) -> str:
    sym = symbol if supports_unicode else symbol.replace("₵", "GHS ").replace("GH₵", "GHS")
    return fmt(minor, symbol=sym, include_symbol=True)


def _draw_wrapped(c: canvas.Canvas, text: str, x: float, y: float, max_width: float, font: str, size: float, leading: float = 12) -> float:
    c.setFont(font, size)
    words = (text or "").split()
    line = ""
    cur_y = y
    for word in words:
        trial = f"{line} {word}".strip()
        if c.stringWidth(trial, font, size) <= max_width:
            line = trial
        else:
            c.drawString(x, cur_y, line)
            cur_y -= leading
            line = word
    if line:
        c.drawString(x, cur_y, line)
        cur_y -= leading
    return cur_y


def _draw_company_header(c: canvas.Canvas, doc_title: str, doc_number: str, date_label: str, company: dict, font_reg: str, font_bold: str) -> float:
    width, height = A4
    margin = 20 * mm
    top_y = height - margin

    # Company title
    c.setFillColor(INK_900)
    c.setFont(font_bold, 16)
    c.drawString(margin, top_y, company.get("name") or "OpalPixel")

    c.setFillColor(INK_500)
    c.setFont(font_reg, 9)
    sub_y = top_y - 13
    tagline = company.get("tagline") or "Creative Branding"
    c.drawString(margin, sub_y, tagline)
    sub_y -= 11
    for line in (company.get("address"), company.get("phones"), company.get("email")):
        if line:
            c.drawString(margin, sub_y, line)
            sub_y -= 11

    # Document label on right
    c.setFillColor(INK_900)
    c.setFont(font_bold, 20)
    c.drawRightString(width - margin, top_y, doc_title)
    c.setFont(font_bold, 10)
    c.setFillColor(OPAL_ACCENT)
    c.drawRightString(width - margin, top_y - 16, doc_number)
    c.setFont(font_reg, 9)
    c.setFillColor(INK_500)
    c.drawRightString(width - margin, top_y - 29, date_label)

    # Accent header rule
    rule_y = min(sub_y, top_y - 40) - 6
    c.setStrokeColor(OPAL_ACCENT)
    c.setLineWidth(1.5)
    c.line(margin, rule_y, width - margin, rule_y)
    return rule_y - 18


def _draw_footer(c: canvas.Canvas, company: dict, font_reg: str, font_bold: str, *, show_paid_watermark: bool = False) -> None:
    width, height = A4
    margin = 20 * mm

    if show_paid_watermark:
        c.saveState()
        c.translate(width / 2, height / 2)
        c.rotate(30)
        c.setFillColor(colors.Color(0.05, 0.48, 0.24, alpha=0.10))
        c.setFont(font_bold, 72)
        c.drawCentredString(0, 0, "PAID")
        c.restoreState()

    y = 58 * mm
    c.setStrokeColor(INK_200)
    c.setLineWidth(0.75)
    c.line(margin, y, width - margin, y)
    y -= 14

    col2_x = width / 2 + 6 * mm
    c.setFillColor(INK_900)
    c.setFont(font_bold, 8)
    c.drawString(margin, y, "PAYMENT ACCOUNTS")
    c.drawString(col2_x, y, "TERMS & CONDITIONS")
    y -= 11

    # Payment accounts
    py = y
    c.setFillColor(INK_500)
    c.setFont(font_reg, 8)
    accounts = company.get("payment_accounts") or []
    if accounts:
        for acct in accounts[:4]:
            label = acct.get("label") or acct.get("kind", "").upper()
            num = acct.get("number") or ""
            aname = acct.get("account_name") or ""
            c.drawString(margin, py, f"{label}: {num} ({aname})" if aname else f"{label}: {num}")
            py -= 10
    else:
        if company.get("bank_name") or company.get("account_number"):
            c.drawString(margin, py, f"Bank: {company.get('bank_name')} {company.get('account_number')}")
            py -= 10
        if company.get("momo_number"):
            c.drawString(margin, py, f"MoMo: {company.get('momo_number')} ({company.get('momo_name', '')})")
            py -= 10

    # Terms
    ty = y
    for idx, term in enumerate((company.get("terms") or [])[:4], start=1):
        ty = _draw_wrapped(c, f"{idx}. {term}", col2_x, ty, (width - margin) - col2_x, font_reg, 7.5, leading=9.5)

    c.setFont(font_reg, 8)
    c.setFillColor(INK_500)
    c.drawCentredString(width / 2, 16 * mm, f"Thank you for choosing {company.get('name', 'OpalPixel')}.")


def generate_invoice_pdf(invoice) -> bytes:
    """Render an Invoice document to PDF bytes."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    font_reg, font_bold, has_uni = _resolve_fonts()
    company = get_company_context()
    sym = company.get("currency_symbol", "GH₵")

    width, _ = A4
    margin = 20 * mm
    issue_dt = (invoice.issue_date or invoice.date_created)
    date_label = f"Issued: {issue_dt.strftime('%d %b %Y') if issue_dt else '—'}"

    y = _draw_company_header(
        c,
        "INVOICE",
        invoice.invoice_number or f"INV-{str(invoice.id)[:8]}",
        date_label,
        company,
        font_reg,
        font_bold,
    )

    # Bill to & summary
    bt = invoice.bill_to
    c.setFillColor(INK_500)
    c.setFont(font_bold, 8)
    c.drawString(margin, y, "BILL TO")
    c.drawRightString(width - margin, y, "BALANCE DUE")
    y -= 13

    left_y = y
    c.setFillColor(INK_900)
    c.setFont(font_bold, 11)
    c.drawString(margin, left_y, bt.get("name") or "Client")
    left_y -= 12
    c.setFont(font_reg, 9)
    c.setFillColor(INK_500)
    for line in (bt.get("company"), bt.get("email"), bt.get("phone"), bt.get("address"), f"TIN: {bt['tin']}" if bt.get("tin") else None):
        if line:
            c.drawString(margin, left_y, line)
            left_y -= 11

    right_y = y
    c.setFillColor(INK_900)
    c.setFont(font_bold, 15)
    c.drawRightString(width - margin, right_y, _money_text(invoice.balance_minor, sym, has_uni))
    right_y -= 14
    c.setFont(font_reg, 8.5)
    c.setFillColor(INK_500)
    due_txt = invoice.due_date.strftime("%d %b %Y") if invoice.due_date else "Upon receipt"
    c.drawRightString(width - margin, right_y, f"Due: {due_txt}")
    right_y -= 11
    status_label = "OVERDUE" if invoice.is_overdue else (invoice.status or "").upper()
    c.drawRightString(width - margin, right_y, f"Status: {status_label}")

    y = min(left_y, right_y) - 16

    # Items header
    c.setFillColor(INK_900)
    c.setFont(font_bold, 8)
    c.drawString(margin, y, "DESCRIPTION")
    c.drawRightString(width - margin - 72 * mm, y, "QTY")
    c.drawRightString(width - margin - 36 * mm, y, "UNIT PRICE")
    c.drawRightString(width - margin, y, "TOTAL")
    y -= 5
    c.setStrokeColor(INK_900)
    c.setLineWidth(0.8)
    c.line(margin, y, width - margin, y)
    y -= 14

    c.setFont(font_reg, 9)
    for item in invoice.items or []:
        c.setFillColor(INK_900)
        c.drawString(margin, y, (item.description or "")[:55])
        c.drawRightString(width - margin - 72 * mm, y, str(item.quantity))
        c.drawRightString(width - margin - 36 * mm, y, _money_text(item.unit_price_minor, sym, has_uni))
        c.drawRightString(width - margin, y, _money_text(item.line_total_minor, sym, has_uni))
        y -= 15
        c.setStrokeColor(INK_200)
        c.setLineWidth(0.4)
        c.line(margin, y + 6, width - margin, y + 6)
        if y < 95 * mm:
            c.showPage()
            y = A4[1] - margin

    y -= 10
    label_x = width - margin - 65 * mm
    c.setFont(font_reg, 9)
    c.setFillColor(INK_500)
    c.drawString(label_x, y, "Subtotal")
    c.setFillColor(INK_900)
    c.drawRightString(width - margin, y, _money_text(invoice.subtotal_minor, sym, has_uni))
    y -= 13

    if invoice.discount_minor:
        c.setFillColor(INK_500)
        c.drawString(label_x, y, "Discount")
        c.setFillColor(INK_900)
        c.drawRightString(width - margin, y, f"-{_money_text(invoice.discount_minor, sym, has_uni)}")
        y -= 13

    c.setFillColor(INK_500)
    c.drawString(label_x, y, f"Tax ({invoice.tax_rate:.1f}%)")
    c.setFillColor(INK_900)
    c.drawRightString(width - margin, y, _money_text(invoice.tax_amount_minor, sym, has_uni))
    y -= 14

    c.setFont(font_bold, 11)
    c.drawString(label_x, y, "Total")
    c.drawRightString(width - margin, y, _money_text(invoice.total_minor, sym, has_uni))
    y -= 14

    if invoice.payment_plan == "70/30" and invoice.balance_minor > 0:
        c.setFont(font_reg, 8.5)
        c.setFillColor(INK_500)
        c.drawString(label_x, y, "Deposit (70%)")
        c.drawRightString(width - margin, y, _money_text(invoice.deposit_minor, sym, has_uni))
        y -= 12
        c.drawString(label_x, y, "Paid to date")
        c.drawRightString(width - margin, y, _money_text(invoice.paid_minor, sym, has_uni))
        y -= 12
        c.setFont(font_bold, 9)
        c.setFillColor(INK_900)
        c.drawString(label_x, y, "Balance due")
        c.drawRightString(width - margin, y, _money_text(invoice.balance_minor, sym, has_uni))

    _draw_footer(
        c,
        company,
        font_reg,
        font_bold,
        show_paid_watermark=(invoice.balance_minor == 0 and (invoice.status or "").lower() == "paid"),
    )
    c.showPage()
    c.save()
    return buf.getvalue()


def generate_receipt_pdf(receipt, invoice=None) -> bytes:
    """Render a Payment Receipt document to PDF bytes."""
    inv = invoice or receipt.invoice
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    font_reg, font_bold, has_uni = _resolve_fonts()
    company = get_company_context()
    sym = company.get("currency_symbol", "GH₵")

    width, _ = A4
    margin = 20 * mm
    pay_dt = receipt.payment_date
    date_label = f"Date: {pay_dt.strftime('%d %b %Y') if pay_dt else '—'}"

    y = _draw_company_header(
        c,
        "RECEIPT",
        receipt.receipt_number,
        date_label,
        company,
        font_reg,
        font_bold,
    )

    bt = inv.bill_to if inv else {}
    c.setFillColor(INK_500)
    c.setFont(font_bold, 8)
    c.drawString(margin, y, "RECEIVED FROM")
    c.drawRightString(width - margin, y, "FOR INVOICE")
    y -= 13

    c.setFillColor(INK_900)
    c.setFont(font_bold, 11)
    c.drawString(margin, y, bt.get("name") or "Client")
    c.setFont(font_bold, 10)
    c.drawRightString(width - margin, y, inv.invoice_number if inv else "—")
    y -= 13

    c.setFont(font_reg, 9)
    c.setFillColor(INK_500)
    for line in (bt.get("email"), bt.get("phone"), bt.get("address")):
        if line:
            c.drawString(margin, y, line)
            y -= 11

    y -= 16
    # Summary box
    box_h = 54 * mm
    c.setFillColor(colors.HexColor("#FAFAF9"))
    c.setStrokeColor(INK_200)
    c.roundRect(margin, y - box_h, width - 2 * margin, box_h, 6, fill=1, stroke=1)

    by = y - 18
    c.setFillColor(INK_500)
    c.setFont(font_bold, 8.5)
    c.drawString(margin + 14, by, "AMOUNT RECEIVED")
    c.setFillColor(INK_900)
    c.setFont(font_bold, 18)
    c.drawRightString(width - margin - 14, by - 2, _money_text(receipt.amount_minor, sym, has_uni))

    by -= 22
    c.setFont(font_reg, 9)
    c.setFillColor(INK_500)
    c.drawString(margin + 14, by, f"Method: {(receipt.method or 'momo').upper()}")
    c.drawRightString(width - margin - 14, by, f"Reference: {receipt.reference or '—'}")

    if inv:
        by -= 18
        c.setStrokeColor(INK_200)
        c.line(margin + 14, by + 10, width - margin - 14, by + 10)
        c.drawString(margin + 14, by, f"Invoice total: {_money_text(inv.total_minor, sym, has_uni)}")
        c.drawCentredString(width / 2, by, f"Paid to date: {_money_text(inv.paid_minor, sym, has_uni)}")
        c.setFont(font_bold, 9)
        c.setFillColor(INK_900)
        c.drawRightString(width - margin - 14, by, f"Balance: {_money_text(inv.balance_minor, sym, has_uni)}")

    show_paid = bool(inv and inv.balance_minor == 0)
    _draw_footer(c, company, font_reg, font_bold, show_paid_watermark=show_paid)
    c.showPage()
    c.save()
    return buf.getvalue()
