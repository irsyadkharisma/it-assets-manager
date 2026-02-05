import re
import requests
from datetime import datetime, timedelta
from flask import current_app
from flask_mail import Message

from . import mail, format_id_date
from .models import Asset, Config, db

EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

def normalize_email(value, required=True):
    if value is None:
        if required:
            raise ValueError("Email is required.")
        return None
    email = value.strip().lower()
    if not email:
        if required:
            raise ValueError("Email is required.")
        return None
    if not EMAIL_PATTERN.match(email):
        raise ValueError("Enter a valid email address.")
    return email

def send_telegram(token, chat_id, message):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    response = requests.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "Markdown"})
    if response.status_code >= 400:
        raise RuntimeError(response.json().get('description', response.text))

def _mail_overrides(config):
    if not config or not config.smtp_host:
        return {}
    return {
        'MAIL_SERVER': config.smtp_host,
        'MAIL_PORT': config.smtp_port or 25,
        'MAIL_USERNAME': config.smtp_username,
        'MAIL_PASSWORD': config.smtp_password,
        'MAIL_USE_TLS': bool(config.smtp_use_tls),
        'MAIL_USE_SSL': bool(config.smtp_use_ssl),
        'MAIL_DEFAULT_SENDER': config.from_email or current_app.config.get('MAIL_DEFAULT_SENDER'),
    }

def _send_email_via_smtp(config, recipients, subject, body):
    if not recipients:
        raise RuntimeError("Provide at least one recipient address.")

    app = current_app._get_current_object()
    overrides = _mail_overrides(config)
    previous = {}
    if overrides:
        for key, value in overrides.items():
            previous[key] = app.config.get(key)
            app.config[key] = value

    sender = app.config.get('MAIL_DEFAULT_SENDER')
    if not sender:
        raise RuntimeError("Set a sender email in notification settings or MAIL_DEFAULT_SENDER.")

    msg = Message(subject=subject, recipients=recipients, body=body, sender=sender)
    try:
        mail.send(msg)
    finally:
        if overrides:
            for key, value in previous.items():
                if value is None:
                    app.config.pop(key, None)
                else:
                    app.config[key] = value


def _send_email_via_mailtrap_api(config, recipients, subject, body):
    try:
        import mailtrap as mt
    except ImportError as exc:
        raise RuntimeError("Install the 'mailtrap' package to use Mailtrap API delivery.") from exc

    if not config.mailtrap_token:
        raise RuntimeError("Mailtrap API token is missing.")

    sender_email = config.from_email or current_app.config.get('MAIL_DEFAULT_SENDER')
    if not sender_email:
        raise RuntimeError("Set a sender email before sending notifications.")

    sender_name = config.brand_name or "DLI Assets"
    mail = mt.Mail(
        sender=mt.Address(email=sender_email, name=sender_name),
        to=[mt.Address(email=addr) for addr in recipients],
        subject=subject,
        text=body,
        category="Asset Notifications",
    )

    sandbox_mode = True if config.mailtrap_sandbox is None else bool(config.mailtrap_sandbox)
    client_kwargs = {"token": config.mailtrap_token, "sandbox": sandbox_mode}
    if sandbox_mode:
        if not config.mailtrap_inbox_id:
            raise RuntimeError("Mailtrap sandbox requires an inbox ID.")
        try:
            client_kwargs["inbox_id"] = int(str(config.mailtrap_inbox_id).strip())
        except ValueError:
            client_kwargs["inbox_id"] = config.mailtrap_inbox_id

    client = mt.MailtrapClient(**client_kwargs)
    response = client.send(mail)
    status = getattr(response, "status_code", None)
    if status and status >= 400:
        raise RuntimeError(f"Mailtrap API error ({status}): {getattr(response, 'text', response)}")


def send_email_message(config, recipients, subject, body):
    provider = (config.email_provider or 'smtp').lower()
    if provider == 'mailtrap_api':
        _send_email_via_mailtrap_api(config, recipients, subject, body)
        return
    _send_email_via_smtp(config, recipients, subject, body)

def _collect_recipients(*parts):
    recipients = []
    for part in parts:
        if not part:
            continue
        for addr in part.split(','):
            addr = addr.strip()
            if addr:
                recipients.append(addr)
    # Preserve order but ensure uniqueness
    deduped = []
    seen = set()
    for addr in recipients:
        if addr.lower() not in seen:
            deduped.append(addr)
            seen.add(addr.lower())
    return deduped

def format_rupiah(value):
    if value is None or value == '':
        return "-"
    try:
        return "Rp {:,.0f}".format(float(value)).replace(",", ".")
    except (ValueError, TypeError):
        return f"Rp {value}"

def markdown_escape(text):
    if text is None:
        return ""
    replacements = {
        '\\': '\\\\', '`': r'\`', '*': r'\*', '_': r'\_', '{': r'\{', '}': r'\}',
        '[': r'\[', ']': r'\]', '(': r'\(', ')': r'\)', '#': r'\#', '+': r'\+',
        '-': r'\-', '.': r'\.', '!': r'\!'
    }
    return ''.join(replacements.get(ch, ch) for ch in text)

def compose_telegram_message(asset, expiry_note=None):
    start = format_id_date(asset.start_date) if asset.start_date else '-'
    end = format_id_date(asset.expiry_date) if asset.expiry_date else '-'
    cost = format_rupiah(asset.annual_cost)
    lines = [
        f"*Platform:* {markdown_escape(asset.name) or '-'}",
        f"*Project:* {markdown_escape(asset.project_name) or '-'}",
        f"*Deputy:* {markdown_escape(asset.deputy) or '-'}",
        f"*Type:* {markdown_escape(asset.category) or '-'}",
        f"*Vendor:* {markdown_escape(asset.vendor) or '-'}",
        f"*Start:* {start}",
        f"*End:* {end}",
        f"*Cost:* {cost} ({markdown_escape(asset.billing_cycle) or 'n/a'})",
        f"*PIC IT:* {markdown_escape(asset.pic_it) or '-'}",
        f"*PIC Project:* {markdown_escape(asset.pic_project) or '-'}",
        f"*Notes:* {markdown_escape(asset.notes) or '-'}",
    ]
    if asset.tor_link:
        lines.append(f"*TOR:* [Open Link]({markdown_escape(asset.tor_link)})")
    if expiry_note:
        lines.append("")
        lines.append(markdown_escape(expiry_note))
    return "\n".join(lines)

def compose_email_body(asset, expiry_note=None):
    lines = [
        f"- Category: {asset.category or '-'}",
        f"- Project: {asset.project_name or '-'}",
        f"- Deputy: {asset.deputy or '-'}",
        f"- Vendor: {asset.vendor or '-'}",
        f"- Billing Cycle: {asset.billing_cycle or '-'}",
        f"- Cost: {format_rupiah(asset.annual_cost)}",
        f"- Start: {format_id_date(asset.start_date) if asset.start_date else '-'}",
        f"- End: {format_id_date(asset.expiry_date) if asset.expiry_date else '-'}",
        f"- PIC IT: {asset.pic_it or '-'}",
        f"- PIC Project: {asset.pic_project or '-'}",
        f"- Notes: {asset.notes or '-'}",
        f"- TOR Link: {asset.tor_link or '-'}",
    ]
    body = (
        f"Dear {asset.pic_project or 'PIC Project'},\n\n"
        f"The asset {asset.name or '-'} has:\n"
        f"{chr(10).join(lines)}\n\n"
    )
    if expiry_note:
        body += f"{expiry_note}\n\n"
    body += "Please inform: irsyad.kharisma@wri.org whether the project will be extended.\n\nBest\nAdmin\n\n*this email is sent automatically by system*"
    return body

def run_expiry_check(app):
    with app.app_context():
        config = Config.query.first()
        if not config:
            return

        limit = datetime.now() + timedelta(days=60)
        upcoming = Asset.query.filter(Asset.expiry_date <= limit, Asset.notified == False).all()

        for asset in upcoming:
            subject = f"Asset expiring soon: {asset.name}"
            days_left = None
            if asset.expiry_date:
                days_left = (asset.expiry_date.date() - datetime.now().date()).days
            expiry_text = format_id_date(asset.expiry_date) if asset.expiry_date else "-"
            expiry_text_dash = expiry_text.replace('/', '-') if expiry_text != "-" else "-"
            days_text = f"{max(days_left, 0)} days" if days_left is not None else "unknown days"
            expiry_line = f"Akan berakhir dalam {days_text} pada {expiry_text_dash}."

            recipients = _collect_recipients(config.global_emails, asset.emails)
            if recipients:
                try:
                    body = compose_email_body(asset, expiry_line)
                    send_email_message(config, recipients, subject, body)
                except Exception as exc:
                    current_app.logger.exception("Failed to send email notification: %s", exc)

            if config.tg_token and config.tg_chat_id:
                note = f"{asset.name or '-'} akan berakhir dalam {days_text} pada {expiry_text_dash}."
                message = compose_telegram_message(asset, expiry_note=note)
                try:
                    send_telegram(config.tg_token, config.tg_chat_id, message)
                except Exception as exc:
                    current_app.logger.exception("Failed to send telegram notification: %s", exc)

            asset.notified = True

        db.session.commit()
