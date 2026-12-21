"""Email delivery for expiring, single-use password reset links."""

import logging
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlencode, urlsplit

import db


def configured() -> bool:
    try:
        base = urlsplit(os.getenv("APP_BASE_URL", "").strip())
        hostname = base.hostname
    except ValueError:
        return False
    valid_url = bool(hostname and not base.username and not base.password and not base.query and not base.fragment
                     and (base.scheme == "https" or (base.scheme == "http" and hostname in {"localhost", "127.0.0.1"})))
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError:
        return False
    username, password = os.getenv("SMTP_USERNAME", ""), os.getenv("SMTP_PASSWORD", "")
    return bool(valid_url and 1 <= port <= 65535 and os.getenv("SMTP_HOST", "").strip()
                and os.getenv("SMTP_FROM", "").strip() and bool(username) == bool(password))


def request_reset(email: str) -> None:
    """Send when possible. Callers always show the same response for any email."""
    if not configured():
        return
    user = db.get_user(email)
    if not user:
        return
    token = secrets.token_urlsafe(32)
    if not db.create_password_reset(int(user["id"]), token):
        return
    try:
        url = os.environ["APP_BASE_URL"].strip().rstrip("/") + "?" + urlencode({"reset_token": token})
        message = EmailMessage()
        message["From"] = os.environ["SMTP_FROM"]
        message["To"] = user["email"]
        message["Subject"] = "Reset your Support Bot password"
        message.set_content(f"Use this link to reset your password. It expires in 30 minutes and can be used once.\n\n{url}\n\nIf you did not request this, you can ignore this email.")
        host = os.environ["SMTP_HOST"]
        port = int(os.getenv("SMTP_PORT", "587"))
        context = ssl.create_default_context()
        if port == 465:
            client = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=15)
        with client:
            if port != 465:
                client.starttls(context=context)
            if os.getenv("SMTP_USERNAME"):
                client.login(os.environ["SMTP_USERNAME"], os.environ["SMTP_PASSWORD"])
            client.send_message(message)
    except Exception as exc:
        db.discard_password_reset(token)
        logging.error("Password reset email delivery failed (%s).", type(exc).__name__)
