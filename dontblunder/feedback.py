"""Suggestions from players, sent with the "Suggestions" link on every page.

Every suggestion is stored (admins read them under Admin → Suggestions). If
RESEND_API_KEY and NOTIFY_EMAIL are set, each one is also emailed to
NOTIFY_EMAIL through Resend (https://resend.com). Until you verify a domain
with Resend, leave NOTIFY_FROM unset: Resend's shared sender then delivers only
to the email address of your Resend account, which is exactly what's needed here.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.request

from .db import Connection

log = logging.getLogger("dontblunder")

MAX_MESSAGE = 2000
RESEND_URL = "https://api.resend.com/emails"
DEFAULT_FROM = "Don't Blunder?? <onboarding@resend.dev>"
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
           VALUES (?,?,?,?,?) RETURNING *""",
        (user_id, message, contact or None, page[:200] or None, time.time())).fetchone()
    conn.commit()
    return row


def notifications_configured(env=os.environ) -> bool:
    return bool(env.get("RESEND_API_KEY") and env.get("NOTIFY_EMAIL"))


def notify(suggestion: dict, sender: str, admin_url: str, env=os.environ, opener=None) -> bool:
    """Email a new suggestion to NOTIFY_EMAIL. Best effort: never raises."""
    if not notifications_configured(env):
        return False
    first_line = suggestion["message"].strip().splitlines()[0]
    subject = "Suggestion: " + (first_line[:60] + ("…" if len(first_line) > 60 else ""))
    lines = [suggestion["message"], "", f"From: {sender}"]
    if suggestion.get("contact"):
        lines.append(f"Reply to: {suggestion['contact']}")
    if suggestion.get("page"):
        lines.append(f"Page: {suggestion['page']}")
    lines += ["", f"All suggestions: {admin_url}"]
    body = {"from": env.get("NOTIFY_FROM") or DEFAULT_FROM, "to": [env["NOTIFY_EMAIL"]],
            "subject": subject, "text": "\n".join(lines)}
    req = urllib.request.Request(
        RESEND_URL, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {env['RESEND_API_KEY']}",
                 "Content-Type": "application/json", "User-Agent": "dont-blunder"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=5) as resp:
            return 200 <= resp.status < 300
    except Exception as e:  # the suggestion is saved either way
        log.warning("couldn't email suggestion: %s", e)
        return False
