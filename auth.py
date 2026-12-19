"""Small, self-contained authentication store for optional ResearchMind accounts."""

from __future__ import annotations

import os
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

DATABASE_PATH = Path(os.environ.get("DATABASE_PATH", Path(__file__).with_name("researchmind.db")))
SESSION_LIFETIME = timedelta(days=30)


def _connection() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_auth_store() -> None:
    with _connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS research_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                topic TEXT NOT NULL,
                papers_json TEXT NOT NULL,
                report TEXT NOT NULL,
                feedback TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${derived.hex()}"


def _password_matches(password: str, stored_hash: str) -> bool:
    salt_hex, expected_hash = stored_hash.split("$", maxsplit=1)
    actual_hash = _password_hash(password, bytes.fromhex(salt_hex)).split("$", maxsplit=1)[1]
    return hmac.compare_digest(actual_hash, expected_hash)


def _public_user(row: sqlite3.Row) -> dict[str, str | int]:
    return {"id": row["id"], "name": row["name"], "email": row["email"]}


def _new_session(connection: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires_at = (datetime.now(UTC) + SESSION_LIFETIME).isoformat()
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (token_hash, user_id, expires_at),
    )
    return token


def _valid_credentials(email: str, password: str) -> tuple[str, str]:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Enter a valid email address.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    return email, password


def signup(name: str, email: str, password: str) -> dict[str, object]:
    name = name.strip()
    if not 2 <= len(name) <= 80:
        raise ValueError("Enter a name between 2 and 80 characters.")
    email, password = _valid_credentials(email, password)
    now = datetime.now(UTC).isoformat()
    try:
        with _connection() as connection:
            cursor = connection.execute(
                "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (name, email, _password_hash(password), now),
            )
            user_id = cursor.lastrowid
            user = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            token = _new_session(connection, user_id)
    except sqlite3.IntegrityError as exc:
        raise ValueError("An account with that email already exists.") from exc
    return {"token": token, "user": _public_user(user)}


def login(email: str, password: str) -> dict[str, object]:
    email, password = _valid_credentials(email, password)
    with _connection() as connection:
        user = connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not _password_matches(password, user["password_hash"]):
            raise ValueError("Email or password is incorrect.")
        token = _new_session(connection, user["id"])
    return {"token": token, "user": _public_user(user)}


def user_for_token(token: str | None) -> dict[str, str | int] | None:
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(UTC).isoformat()
    with _connection() as connection:
        connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        user = connection.execute(
            """SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id
               WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
            (token_hash, now),
        ).fetchone()
    return _public_user(user) if user else None


def revoke_token(token: str | None) -> None:
    if not token:
        return
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connection() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def save_research(user_id: int, result: dict[str, object]) -> int:
    """Store a completed report for an authenticated user."""
    with _connection() as connection:
        cursor = connection.execute(
            """INSERT INTO research_history
               (user_id, topic, papers_json, report, feedback, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                user_id,
                result["topic"],
                json.dumps(result["papers"], ensure_ascii=False),
                result["report"],
                result["feedback"],
                datetime.now(UTC).isoformat(),
            ),
        )
        return int(cursor.lastrowid)


def research_history(user_id: int) -> list[dict[str, object]]:
    with _connection() as connection:
        rows = connection.execute(
            """SELECT id, topic, papers_json, report, feedback, created_at
               FROM research_history WHERE user_id = ?
               ORDER BY id DESC""",
            (user_id,),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "topic": row["topic"],
            "papers": json.loads(row["papers_json"]),
            "report": row["report"],
            "feedback": row["feedback"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def saved_report(user_id: int, history_id: int) -> dict | None:
    with _connection() as connection:
        row = connection.execute(
            "SELECT topic, papers_json, report, feedback FROM research_history WHERE user_id=? AND id=?",
            (user_id, history_id),
        ).fetchone()
    if row:
        return dict(topic=row["topic"], papers=json.loads(row["papers_json"]),
                    report=row["report"], feedback=row["feedback"])
    return None


def save_feedback(user_id: int, history_id: int, feedback: str) -> None:
    with _connection() as connection:
        connection.execute(
            "UPDATE research_history SET feedback=? WHERE user_id=? AND id=?",
            (feedback, user_id, history_id),
        )
