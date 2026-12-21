"""Small SQLite persistence layer with user-scoped queries."""

import json
import hashlib
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from config import DB_PATH
from config import AUTH_SESSION_DAYS


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL DEFAULT 'New chat',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK(role IN ('user','assistant')),
            content TEXT NOT NULL,
            sources_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            conversation_id TEXT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            filename TEXT NOT NULL,
            file_hash TEXT NOT NULL,
            chunk_count INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(user_id, file_hash)
        );
        CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            conversation_id TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS password_resets (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS google_identities (
            subject TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
        CREATE INDEX IF NOT EXISTS idx_documents_user ON documents(user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id, expires_at);
        """)
        user_columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        if "name" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        session_columns = {row["name"] for row in conn.execute("PRAGMA table_info(auth_sessions)")}
        if "conversation_id" not in session_columns:
            conn.execute("ALTER TABLE auth_sessions ADD COLUMN conversation_id TEXT")


def create_user(name: str, email: str, password_hash: str) -> int:
    with connect() as conn:
        cur = conn.execute("INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",
                           (" ".join(name.split()), email.strip().lower(), password_hash, _now()))
        return int(cur.lastrowid)


def get_user(email: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email.strip(),)).fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None


def create_password_reset(user_id: int, token: str) -> bool:
    """Store a single-use token hash, allowing at most one request per minute."""
    now = datetime.now(timezone.utc)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute("SELECT created_at FROM password_resets WHERE user_id=?", (user_id,)).fetchone()
        if previous and datetime.fromisoformat(previous["created_at"]) > now - timedelta(seconds=60):
            return False
        conn.execute("""INSERT INTO password_resets(user_id,token_hash,created_at,expires_at) VALUES(?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET token_hash=excluded.token_hash,
            created_at=excluded.created_at, expires_at=excluded.expires_at""",
            (user_id, token_hash, now.isoformat(), (now + timedelta(minutes=30)).isoformat()))
    return True


def discard_password_reset(token: str) -> None:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as conn:
        conn.execute("DELETE FROM password_resets WHERE token_hash=?", (token_hash,))


def reset_password(token: str, password_hash: str) -> bool:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT user_id FROM password_resets WHERE token_hash=? AND expires_at>?",
                           (token_hash, _now())).fetchone()
        if not row:
            return False
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, row["user_id"]))
        conn.execute("DELETE FROM password_resets WHERE user_id=?", (row["user_id"],))
        conn.execute("DELETE FROM auth_sessions WHERE user_id=?", (row["user_id"],))
    return True


def get_google_user(subject: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT u.* FROM users u JOIN google_identities g ON g.user_id=u.id WHERE g.subject=?",
                           (subject,)).fetchone()
        return dict(row) if row else None


def create_google_user(subject: str, email: str, name: str, password_hash: str) -> int:
    with connect() as conn:
        cur = conn.execute("INSERT INTO users(name,email,password_hash,created_at) VALUES(?,?,?,?)",
                           (name, email.strip().lower(), password_hash, _now()))
        user_id = int(cur.lastrowid)
        conn.execute("INSERT INTO google_identities(subject,user_id) VALUES(?,?)", (subject, user_id))
    return user_id


def link_google_user(subject: str, user_id: int) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO google_identities(subject,user_id) VALUES(?,?)", (subject, user_id))


def create_auth_session(user_id: int, conversation_id: str | None = None) -> str:
    """Create an opaque browser token and store only its hash in SQLite."""
    token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    with connect() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now.isoformat(),))
        conn.execute(
            "INSERT INTO auth_sessions(token_hash,user_id,conversation_id,created_at,expires_at) VALUES(?,?,?,?,?)",
            (token_hash, user_id, conversation_id, now.isoformat(), (now + timedelta(days=AUTH_SESSION_DAYS)).isoformat()),
        )
    return token


def get_auth_session_user(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as conn:
        row = conn.execute("""
            SELECT u.id, u.email, u.name, s.conversation_id
            FROM auth_sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=? AND s.expires_at>?
        """, (token_hash, _now())).fetchone()
        return dict(row) if row else None


def set_auth_session_conversation(token: str | None, conversation_id: str) -> None:
    if not token:
        return
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as conn:
        conn.execute(
            "UPDATE auth_sessions SET conversation_id=? WHERE token_hash=? AND expires_at>?",
            (conversation_id, token_hash, _now()),
        )


def delete_auth_session(token: str | None) -> None:
    if not token:
        return
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))


def create_conversation(user_id: int) -> str:
    conversation_id = str(uuid.uuid4())
    with connect() as conn:
        conn.execute("INSERT INTO conversations(id,user_id,title,created_at) VALUES(?,?,?,?)", (conversation_id, user_id, "New chat", _now()))
    return conversation_id


def get_or_create_empty_conversation(user_id: int) -> str:
    """Reuse a blank chat at login and remove only redundant, data-free blanks."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("""
            SELECT c.id FROM conversations c
            WHERE c.user_id=? AND c.title='New chat'
              AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=c.id)
              AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.conversation_id=c.id)
            ORDER BY c.created_at DESC
        """, (user_id,)).fetchall()
        if rows:
            conversation_id = rows[0]["id"]
            for duplicate in rows[1:]:
                conn.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (duplicate["id"], user_id))
            return conversation_id

        conversation_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO conversations(id,user_id,title,created_at) VALUES(?,?,?,?)",
            (conversation_id, user_id, "New chat", _now()),
        )
        return conversation_id


def list_conversations(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT id,title,created_at FROM conversations WHERE user_id=? ORDER BY created_at DESC", (user_id,)).fetchall()
        return [dict(r) for r in rows]


def conversation_belongs_to(conversation_id: str, user_id: int) -> bool:
    with connect() as conn:
        return conn.execute("SELECT 1 FROM conversations WHERE id=? AND user_id=?", (conversation_id, user_id)).fetchone() is not None


def rename_conversation(conversation_id: str, user_id: int, title: str) -> None:
    title = " ".join(title.split())[:72]
    if not title:
        raise ValueError("Conversation name cannot be empty.")
    with connect() as conn:
        cur = conn.execute("UPDATE conversations SET title=? WHERE id=? AND user_id=?", (title, conversation_id, user_id))
        if cur.rowcount == 0:
            raise ValueError("Conversation not found.")


def list_conversation_documents(conversation_id: str, user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("""SELECT id,filename,file_hash,chunk_count FROM documents
            WHERE user_id=? AND conversation_id=? ORDER BY created_at DESC""", (user_id, conversation_id)).fetchall()
        return [dict(r) for r in rows]


def delete_conversation(conversation_id: str, user_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (conversation_id, user_id))
        return cur.rowcount > 0


def list_messages(conversation_id: str, user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("""SELECT m.* FROM messages m JOIN conversations c ON c.id=m.conversation_id
            WHERE m.conversation_id=? AND c.user_id=? ORDER BY m.id""", (conversation_id, user_id)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["sources"] = json.loads(item.pop("sources_json"))
        result.append(item)
    return result


def recent_turns(conversation_id: str, user_id: int, limit: int = 6) -> list[dict[str, str]]:
    # N turns means at most N user/assistant pairs.
    messages = list_messages(conversation_id, user_id)
    return [{"role": m["role"], "content": m["content"]} for m in messages[-(limit * 2):]]


def add_message(conversation_id: str, user_id: int, role: str, content: str, sources: list[dict[str, Any]] | None = None) -> None:
    with connect() as conn:
        valid = conn.execute("SELECT 1 FROM conversations WHERE id=? AND user_id=?", (conversation_id, user_id)).fetchone()
        if not valid:
            raise ValueError("Conversation not found")
        conn.execute("INSERT INTO messages(conversation_id,role,content,sources_json,created_at) VALUES(?,?,?,?,?)",
                     (conversation_id, role, content, json.dumps(sources or [], ensure_ascii=False), _now()))
        if role == "user":
            row = conn.execute("SELECT title FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if row["title"] == "New chat":
                title = " ".join(content.split())[:72]
                conn.execute("UPDATE conversations SET title=? WHERE id=? AND user_id=?", (title or "New chat", conversation_id, user_id))


def list_documents(user_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("""SELECT id,conversation_id,filename,file_hash,chunk_count,created_at FROM documents
            WHERE user_id=? ORDER BY created_at DESC""", (user_id,)).fetchall()
        return [dict(r) for r in rows]


def find_document_by_hash(user_id: int, file_hash: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE user_id=? AND file_hash=?", (user_id, file_hash)).fetchone()
        return dict(row) if row else None


def add_document(user_id: int, conversation_id: str | None, filename: str, file_hash: str, chunk_count: int, document_id: str) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO documents(id,user_id,conversation_id,filename,file_hash,chunk_count,created_at) VALUES(?,?,?,?,?,?,?)",
                     (document_id, user_id, conversation_id, filename, file_hash, chunk_count, _now()))


def update_document_scope(document_id: str, user_id: int, conversation_id: str | None) -> None:
    with connect() as conn:
        if conversation_id is not None and not conn.execute(
            "SELECT 1 FROM conversations WHERE id=? AND user_id=?", (conversation_id, user_id)
        ).fetchone():
            raise ValueError("Conversation not found")
        conn.execute("UPDATE documents SET conversation_id=? WHERE id=? AND user_id=?",
                     (conversation_id, document_id, user_id))


def get_document(document_id: str, user_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM documents WHERE id=? AND user_id=?", (document_id, user_id)).fetchone()
        return dict(row) if row else None


def delete_document(document_id: str, user_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM documents WHERE id=? AND user_id=?", (document_id, user_id))

