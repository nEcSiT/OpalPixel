"""
Email delivery service — SMTP / SendGrid with safe dev fallback and AuditLog recording.
"""

from __future__ import annotations

import base64
import json
import smtplib
import urllib.request
from email.message import EmailMessage

from flask import current_app

from app.services.audit_service import log as audit_log
from app.services.pdf_service import generate_invoice_pdf, generate_receipt_pdf
from app.services.settings_service import get_company_context
from app.utils.money import fmt


class EmailDeliveryError(ValueError):
    """Raised when an email cannot be sent (e.g. missing recipient address)."""


def send_email(
    to_email: str,
    subject: str,
    body_text: str,
    *,
    attachment_bytes: bytes | None = None,
    attachment_name: str | None = None,
) -> dict:
    """
    Send an email via SendGrid API (if SENDGRID_API_KEY configured), SMTP
    (if MAIL_SERVER configured), or log in dev/test mode without failing.
    """
    recipient = (to_email or "").strip()
    if not recipient:
        raise EmailDeliveryError("Customer email address is required to send email.")

    cfg = current_app.config
    company = get_company_context()
    from_addr = (cfg.get("MAIL_FROM") or company.get("email") or "no-reply@opalpixel.local").strip()

    sg_key = (cfg.get("SENDGRID_API_KEY") or "").strip()
    if sg_key:
        payload: dict = {
            "personalizations": [{"to": [{"email": recipient}]}],
            "from": {"email": from_addr, "name": company.get("name") or "OpalPixel"},
            "subject": subject,
            "content": [{"type": "text/plain", "value": body_text}],
        }
        if attachment_bytes and attachment_name:
            payload["attachments"] = [{
                "content": base64.b64encode(attachment_bytes).decode("ascii"),
                "type": "application/pdf",
                "filename": attachment_name,
                "disposition": "attachment",
            }]
        req = urllib.request.Request(
            "https://api.sendgrid.com/v3/mail/send",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {sg_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return {"delivered": 200 <= resp.status < 300, "provider": "sendgrid", "to": recipient}

    mail_server = (cfg.get("MAIL_SERVER") or "").strip()
    if mail_server:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = recipient
        msg.set_content(body_text)
        if attachment_bytes and attachment_name:
            msg.add_attachment(
                attachment_bytes,
                maintype="application",
                subtype="pdf",
                filename=attachment_name,
            )
        port = int(cfg.get("MAIL_PORT") or 587)
        with smtplib.SMTP(mail_server, port, timeout=15) as smtp:
            if cfg.get("MAIL_USE_TLS", True):
                smtp.starttls()
            username = cfg.get("MAIL_USERNAME") or ""
            password = cfg.get("MAIL_PASSWORD") or ""
            if username and password:
                smtp.login(username, password)
            smtp.send_message(msg)
        return {"delivered": True, "provider": "smtp", "to": recipient}

    # Dev / unconfigured fallback — log cleanly
    current_app.logger.info("[Email dry-run] To=%s Subject=%s", recipient, subject)
    return {"delivered": False, "provider": "dry_run", "to": recipient}


def send_invoice_email(invoice, actor, *, recipient: str | None = None, public_url: str | None = None) -> dict:
    bt = invoice.bill_to
    to_email = (recipient or bt.get("email") or "").strip()
    company = get_company_context()
    symbol = company.get("currency_symbol") or "GH₵"
    subject = f"Invoice {invoice.invoice_number} from {company.get('name') or 'OpalPixel'}"
    lines = [
        f"Hello {bt.get('name') or 'Customer'},",
        "",
        f"Please find attached invoice {invoice.invoice_number} for {fmt(invoice.total_minor, symbol=symbol)}.",
        f"Balance due: {fmt(invoice.balance_minor, symbol=symbol)}.",
    ]
    if invoice.due_date:
        lines.append(f"Due date: {invoice.due_date.strftime('%d %b %Y')}.")
    if public_url:
        lines.extend(["", f"View invoice online: {public_url}"])
    lines.extend(["", f"Thank you,", company.get("name") or "OpalPixel"])

    pdf_bytes = generate_invoice_pdf(invoice)
    result = send_email(
        to_email,
        subject,
        "\n".join(lines),
        attachment_bytes=pdf_bytes,
        attachment_name=f"{invoice.invoice_number}.pdf",
    )
    audit_log(
        actor,
        "invoice.emailed",
        "invoice",
        invoice.id,
        f"Emailed invoice {invoice.invoice_number} to {to_email} ({result['provider']})",
        meta={"to": to_email, "provider": result["provider"]},
    )
    return result


def send_receipt_email(receipt, invoice, actor, *, recipient: str | None = None) -> dict:
    bt = invoice.bill_to
    to_email = (recipient or bt.get("email") or "").strip()
    company = get_company_context()
    symbol = company.get("currency_symbol") or "GH₵"
    subject = f"Payment Receipt {receipt.receipt_number} — {invoice.invoice_number}"
    lines = [
        f"Hello {bt.get('name') or 'Customer'},",
        "",
        f"Thank you for your payment of {fmt(receipt.amount_minor, symbol=symbol)} towards invoice {invoice.invoice_number}.",
        f"Receipt number: {receipt.receipt_number}",
        f"Remaining balance: {fmt(invoice.balance_minor, symbol=symbol)}",
        "",
        f"Thank you,",
        company.get("name") or "OpalPixel",
    ]
    pdf_bytes = generate_receipt_pdf(receipt, invoice=invoice)
    result = send_email(
        to_email,
        subject,
        "\n".join(lines),
        attachment_bytes=pdf_bytes,
        attachment_name=f"{receipt.receipt_number}.pdf",
    )
    audit_log(
        actor,
        "receipt.emailed",
        "invoice",
        invoice.id,
        f"Emailed receipt {receipt.receipt_number} to {to_email} ({result['provider']})",
        meta={"receipt_id": str(receipt.id), "to": to_email, "provider": result["provider"]},
    )
    return result


def send_overdue_reminder(invoice, actor, *, recipient: str | None = None, public_url: str | None = None) -> dict:
    bt = invoice.bill_to
    to_email = (recipient or bt.get("email") or "").strip()
    company = get_company_context()
    symbol = company.get("currency_symbol") or "GH₵"
    subject = f"Payment Reminder: Invoice {invoice.invoice_number}"
    lines = [
        f"Hello {bt.get('name') or 'Customer'},",
        "",
        f"This is a friendly reminder regarding invoice {invoice.invoice_number}.",
        f"Outstanding balance: {fmt(invoice.balance_minor, symbol=symbol)}.",
    ]
    if invoice.due_date:
        lines.append(f"Due date: {invoice.due_date.strftime('%d %b %Y')}.")
    if public_url:
        lines.extend(["", f"View invoice online: {public_url}"])
    lines.extend(["", f"Thank you,", company.get("name") or "OpalPixel"])

    pdf_bytes = generate_invoice_pdf(invoice)
    result = send_email(
        to_email,
        subject,
        "\n".join(lines),
        attachment_bytes=pdf_bytes,
        attachment_name=f"{invoice.invoice_number}.pdf",
    )
    audit_log(
        actor,
        "invoice.reminded",
        "invoice",
        invoice.id,
        f"Sent payment reminder for {invoice.invoice_number} to {to_email} ({result['provider']})",
        meta={"to": to_email, "provider": result["provider"]},
    )
    return result
