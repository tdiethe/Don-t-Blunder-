"""Users, browser sessions and sign-in identities."""

from __future__ import annotations

import secrets
import uuid

from .auth import Profile
from .db import Connection


def new_user(conn: Connection, name: str | None = None) -> dict:
    user_id = uuid.uuid4().hex
    conn.execute("INSERT INTO users (id, name) VALUES (?, ?)", (user_id, name))
    return get_user(conn, user_id)


def get_user(conn: Connection, user_id: str) -> dict | None:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def session_user(conn: Connection, token: str | None) -> dict | None:
    if not token:
        return None
    return conn.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?", (token,)
    ).fetchone()


def start_session(conn: Connection, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id) VALUES (?, ?)", (token, user_id))
    conn.commit()
    return token


def end_session(conn: Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()


def identities(conn: Connection, user_id: str) -> list[dict]:
    return conn.execute(
        "SELECT provider, username, rating FROM identities WHERE user_id = ? ORDER BY created_at",
        (user_id,),
    ).fetchall()


def sign_in(conn: Connection, provider: str, profile: Profile, current: dict | None) -> str:
    """Return the user id for this sign-in.

    * Known identity: that account (whoever is currently playing in this browser).
    * New identity while playing as a guest or signed in: attached to the current
      user, so a guest's progress becomes their account's.
    * Otherwise: a new user.
    """
    row = conn.execute("SELECT user_id FROM identities WHERE provider = ? AND subject = ?",
                       (provider, profile.subject)).fetchone()
    if row:
        user_id = row["user_id"]
        conn.execute(
            "UPDATE identities SET username = ?, rating = ? WHERE provider = ? AND subject = ?",
            (profile.username, profile.rating, provider, profile.subject),
        )
    else:
        user_id = current["id"] if current else new_user(conn)["id"]
        conn.execute(
            "INSERT INTO identities (provider, subject, user_id, username, rating) VALUES (?,?,?,?,?)",
            (provider, profile.subject, user_id, profile.username, profile.rating),
        )
    conn.execute("UPDATE users SET name = ? WHERE id = ? AND name IS NULL",
                 (profile.username, user_id))
    conn.commit()
    return user_id


def delete_user(conn: Connection, user_id: str) -> None:
    """Erase a user and everything tied to them. Puzzle ratings they moved stay
    (those belong to the positions and say nothing about who played them)."""
    from . import clubs

    clubs.forget_user(conn, user_id)
    for table in ("sessions", "identities", "issues", "attempts", "imports", "user_positions",
                  "storm_moves", "storm_runs", "feedback"):
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
