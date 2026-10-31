"""Sending email through Resend (https://resend.com), for suggestion
notifications and the daily summary. Optional: without RESEND_API_KEY nothing
is sent. Best effort: never raises."""

from __future__ import annotations

import json
import logging
import os
import urllib.request

log = logging.getLogger("dontblunder")

RESEND_URL = "https://api.resend.com/emails"
DEFAULT_FROM = "Don't Blunder?? <onboarding@resend.dev>"


def send(to: str, subject: str, text: str, html: str | None = None, env=os.environ, opener=None) -> bool:
    if not env.get("RESEND_API_KEY") or not to:
        return False
    body = {"from": env.get("NOTIFY_FROM") or DEFAULT_FROM, "to": [to], "subject": subject, "text": text}
    if html:
        body["html"] = html
    req = urllib.request.Request(
        RESEND_URL, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {env['RESEND_API_KEY']}",
                 "Content-Type": "application/json", "User-Agent": "dont-blunder"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception as e:
        log.warning("couldn't send email %r: %s", subject, e)
        return False
