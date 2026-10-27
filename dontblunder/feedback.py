"""Suggestions from players, sent with the "Suggestions" link on every page."""

from __future__ import annotations

import time

from .db import Connection

MAX_MESSAGE = 2000
MAX_CONTACT = 200


class FeedbackError(ValueError):
    pass


def submit(conn: Connection, user_id: str | None, message: str, contact: str = "",
           page: str = "") -> dict:
    message = (message or "").strip()
    contact = (contact or "").strip()
    if len(message) < 3:
        raise FeedbackError("Please write a little more.")
    if len(message) > MAX_MESSAGE:
        raise FeedbackError(f"Please keep it under {MAX_MESSAGE} characters.")
    if len(contact) > MAX_CONTACT:
        raise FeedbackError("That contact detail is too long.")
    # Only remember which of our own pages they came from.
    page = page if page.startswith("/") and not page.startswith("//") else ""
    row = conn.execute(
        """INSERT INTO feedback (user_id, message, contact, page, created_at)
           VALUES (?,?,?,?,?) RETURNING id""",
        (user_id, message, contact or None, page[:200] or None, time.time())).fetchone()
    conn.commit()
    return {"id": row["id"]}
