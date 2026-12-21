"""Password hashing and authentication helpers."""

import bcrypt
import re
import secrets
import sqlite3

import db


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 bytes when encoded as UTF-8.")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def signup(name: str, email: str, password: str) -> int:
    name = " ".join(name.split())
    if not name:
        raise ValueError("Enter your name.")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email.strip()):
        raise ValueError("Enter a valid email address.")
    password_hash = hash_password(password)
    try:
        return db.create_user(name, email, password_hash)
    except Exception as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise ValueError("An account with that email already exists.") from exc
        raise


def login(email: str, password: str) -> int | None:
    user = db.get_user(email)
    if user and verify_password(password, user["password_hash"]):
        return int(user["id"])
    return None


def google_login(subject: str, email: str, name: str) -> int | None:
    """Return the linked user, create a new account, or request password linking."""
    existing = db.get_google_user(subject)
    if existing:
        return int(existing["id"])
    if db.get_user(email):
        return None
    try:
        return db.create_google_user(subject, email, name or email.split("@", 1)[0],
                                     hash_password(secrets.token_urlsafe(48)))
    except sqlite3.IntegrityError:
        # Another login may have created or linked the account concurrently.
        existing = db.get_google_user(subject)
        if existing:
            return int(existing["id"])
        return None


def link_google(subject: str, email: str, password: str) -> int | None:
    user_id = login(email, password)
    if user_id is None:
        return None
    try:
        db.link_google_user(subject, user_id)
    except sqlite3.IntegrityError:
        existing = db.get_google_user(subject)
        return user_id if existing and existing["id"] == user_id else None
    return user_id

