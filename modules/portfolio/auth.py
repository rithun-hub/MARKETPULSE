"""Secure user registration, login, and account settings using Argon2."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from database.connection import get_connection, transaction

_ph = PasswordHasher()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return bool(_ph.verify(password_hash, password))
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def register_user(
    username: str,
    email: str,
    password: str,
    full_name: str = "",
    preferred_currency: str = "INR",
    db_path: Optional[Path] = None,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Validate and register a new user account."""
    uname = (username or "").strip()
    mail = (email or "").strip().lower()
    fname = (full_name or "").strip()

    if not USERNAME_RE.match(uname):
        return False, "Username must be 3–32 characters using letters, numbers, '.', '_', or '-'.", None
    if not EMAIL_RE.match(mail):
        return False, "Please enter a valid email address.", None
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long.", None
    if preferred_currency not in ("INR", "USD"):
        preferred_currency = "INR"

    pw_hash = hash_password(password)
    now = datetime.now(timezone.utc).isoformat()
    try:
        with transaction(db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO users (username, email, full_name, password_hash, preferred_currency, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (uname, mail, fname, pw_hash, preferred_currency, now),
            )
            user_id = int(cur.lastrowid)
        user = get_user_by_id(user_id, db_path=db_path)
        return True, "Account created successfully.", user
    except sqlite3.IntegrityError:
        return False, "That username or email is already registered.", None
    except Exception as exc:
        return False, f"Registration failed: {exc}", None


def authenticate_user(
    identifier: str,
    password: str,
    db_path: Optional[Path] = None,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Authenticate a user by username or email."""
    ident = (identifier or "").strip()
    if not ident or not password:
        return False, "Please enter both your username/email and password.", None

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE lower(username) = lower(?) OR lower(email) = lower(?)",
            (ident, ident),
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return False, "Invalid username/email or password.", None

    if not verify_password(row["password_hash"], password):
        return False, "Invalid username/email or password.", None

    now = datetime.now(timezone.utc).isoformat()
    with transaction(db_path) as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))

    user = get_user_by_id(int(row["id"]), db_path=db_path)
    return True, "Signed in successfully.", user


def get_user_by_id(user_id: int, db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT id, username, email, full_name, preferred_currency, created_at, last_login_at FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_user_settings(
    user_id: int,
    full_name: str,
    preferred_currency: str,
    db_path: Optional[Path] = None,
) -> Tuple[bool, str]:
    if preferred_currency not in ("INR", "USD"):
        return False, "Supported display currencies are INR and USD."
    with transaction(db_path) as conn:
        conn.execute(
            "UPDATE users SET full_name = ?, preferred_currency = ? WHERE id = ?",
            (full_name.strip(), preferred_currency, int(user_id)),
        )
    return True, "Account settings updated."


def change_user_password(
    user_id: int,
    current_password: str,
    new_password: str,
    db_path: Optional[Path] = None,
) -> Tuple[bool, str]:
    if not new_password or len(new_password) < 8:
        return False, "New password must be at least 8 characters long."
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (int(user_id),)).fetchone()
    finally:
        conn.close()

    if not row or not verify_password(row["password_hash"], current_password):
        return False, "Current password is incorrect."

    new_hash = hash_password(new_password)
    with transaction(db_path) as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, int(user_id)))
    return True, "Password updated successfully."
