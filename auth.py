"""Password hashing and authentication helpers."""

import bcrypt

import db


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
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
    if "@" not in email or not email.strip():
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

