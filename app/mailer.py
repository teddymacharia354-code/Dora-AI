"""Transactional email (verification links and organization invitations).

Sending is optional. When SMTP is not configured the caller gets ``sent=False, configured=False`` and the product
says so, instead of pretending an email was delivered. The raw link is never stored server-side; only its hash.
"""
import html
import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import settings

log = logging.getLogger("dora.mailer")


def configured() -> bool:
    if not settings.smtp_host.strip() or not settings.smtp_from.strip():
        return False
    has_user, has_password = bool(settings.smtp_user.strip()), bool(settings.smtp_password)
    if settings.smtp_host.strip().lower() == "smtp.gmail.com":
        return has_user and has_password
    return has_user == has_password


def send(to: str, subject: str, text: str, html_body: str | None = None) -> dict:
    if not configured():
        log.warning("email not sent (SMTP not configured): %s", subject)
        return {"sent": False, "configured": False, "error": "email_not_configured"}
    try:
        msg = EmailMessage()
        msg["From"] = settings.smtp_from
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(text)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        tls = ssl.create_default_context()
        if settings.smtp_tls == "ssl":
            server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20, context=tls)
        else:
            server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
        with server:
            if settings.smtp_tls == "starttls":
                server.starttls(context=tls)
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        return {"sent": True, "configured": True, "error": None}
    except Exception as e:  # never leak credentials or SMTP internals to the caller
        log.error("email delivery failed: %s", type(e).__name__)
        return {"sent": False, "configured": True, "error": "email_delivery_failed"}


def _layout(title: str, body: str, cta: str | None = None, link: str | None = None) -> tuple[str, str]:
    text = f"{title}\n\n{body}\n"
    if cta and link:
        text += f"\n{cta}: {link}\n"
    text += "\n— Dora, your AI cloud engineer\n"
    button = (f'<p><a href="{html.escape(link)}" style="background:#6d5ef0;color:#fff;padding:11px 18px;'
              f'border-radius:10px;text-decoration:none">{html.escape(cta)}</a></p>' if cta and link else "")
    h = (f'<div style="font-family:Inter,system-ui,sans-serif;max-width:560px;color:#0f1b2d">'
         f'<h2 style="font-size:20px">{html.escape(title)}</h2>'
         f'<p style="line-height:1.6">{html.escape(body)}</p>{button}'
         f'<p style="color:#5b6b80;font-size:13px">If you did not expect this email you can ignore it.</p>'
         f'<p style="color:#5b6b80;font-size:13px">— Dora, your AI cloud engineer</p></div>')
    return text, h


def send_verification(to: str, link: str) -> dict:
    text, h = _layout("Verify your email for Dora",
                      "Confirm this address to connect cloud accounts, join organizations and approve changes.",
                      "Verify my email", link)
    return send(to, "Verify your email for Dora", text, h)


def send_invitation(to: str, org_name: str, inviter: str, role: str, link: str) -> dict:
    text, h = _layout(f"Join {org_name} on Dora",
                      f"{inviter} invited you to {org_name} as {role}. This invitation expires in 7 days.",
                      "Accept invitation", link)
    return send(to, f"{inviter} invited you to {org_name} on Dora", text, h)
