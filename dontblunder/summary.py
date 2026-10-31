"""The daily summary email: the admin overview, by email, each morning.

Vercel's cron calls /api/cron/daily-summary once a day (vercel.json), with
CRON_SECRET as a bearer token. It goes to SUMMARY_EMAIL, or else NOTIFY_EMAIL,
through Resend (RESEND_API_KEY), and at most once per (UTC) day: a retried or
duplicated cron call finds the day already claimed. Admins can also send one
on demand from the Overview.
"""

from __future__ import annotations

import datetime as dt
import html
import os

from . import admin, mail, profiles
from .db import Connection

MARKER = "daily_summary"  # model_params row: n = YYYYMMDD of the last summary sent
MAX_NAMES = 12
MAX_SUGGESTIONS = 5


def recipient(env=os.environ) -> str | None:
    return env.get("SUMMARY_EMAIL") or env.get("NOTIFY_EMAIL") or None


def configured(env=os.environ) -> bool:
    return bool(env.get("RESEND_API_KEY") and recipient(env))


def last_sent(conn: Connection) -> str | None:
    row = conn.execute("SELECT n FROM model_params WHERE name = ?", (MARKER,)).fetchone()
    if not row or not row["n"]:
        return None
    n = str(row["n"])
    return f"{n[:4]}-{n[4:6]}-{n[6:]}"


def status(conn: Connection, env=os.environ) -> dict:
    """For the admin overview."""
    return {"configured": configured(env), "to": recipient(env) if configured(env) else None,
            "scheduled": bool(env.get("CRON_SECRET")), "last_sent": last_sent(conn)}


def _claim(conn: Connection, today: int) -> bool:
    """Mark today's summary as sent; False if it already was (atomic, so two
    overlapping cron calls can't both send)."""
    conn.execute("INSERT INTO model_params (name, mu, sigma, n) VALUES (?, 0, 0, 0) ON CONFLICT (name) DO NOTHING",
                 (MARKER,))
    claimed = conn.execute("UPDATE model_params SET n = ? WHERE name = ? AND n < ? RETURNING n",
                           (today, MARKER, today)).fetchone() is not None
    conn.commit()
    return claimed


def _new_players(conn: Connection) -> list[str]:
    day = admin._since(conn, 86400)
    rows = conn.execute(
        """SELECT u.* FROM users u JOIN (SELECT user_id FROM identities GROUP BY user_id
               HAVING MIN(created_at) >= ?) x ON x.user_id = u.id ORDER BY u.created_at""", (day,)).fetchall()
    ids = profiles._identities(conn, [r["id"] for r in rows])
    return [profiles.public_name(r, ids[r["id"]]) for r in rows]


def build(conn: Connection, base_url: str, now: dt.datetime | None = None) -> tuple[str, str, str]:
    """(subject, text, html) for the last 24 hours."""
    now = now or dt.datetime.now(dt.timezone.utc)
    o = admin.overview(conn)
    p, u, a, im = o["puzzles"], o["players"], o["activity"], o["imports"]
    names = _new_players(conn)
    suggestions = conn.execute(
        "SELECT message, page FROM feedback WHERE status = 'new' ORDER BY id DESC LIMIT ?",
        (MAX_SUGGESTIONS,)).fetchall()
    n = lambda x: f"{x or 0:,}"  # noqa: E731
    date = now.strftime("%a %-d %B %Y")
    subject = (f"Don't Blunder?? daily: {u['new_day']} new player{'s' * (u['new_day'] != 1)}, "
               f"{n(a['attempts_day'])} puzzle{'s' * (a['attempts_day'] != 1)} played")
    sections = [
        ("Players", [
            ("New today", f"{n(u['new_day'])} ({n(u['signed_up_day'])} signed up)"),
            ("Active today", n(u["active_day"])),
            ("New this week", n(u["new_week"])),
            ("Active this week", n(u["active_week"])),
            ("All players", f"{n(u['total'])} ({n(u['signed_in'])} signed in)"),
            ("Clubs", f"{n(u['clubs'])} ({n(u['in_clubs'])} players in one)"),
            ("Supporters", n(u["supporters"])),
        ]),
        ("Activity", [
            ("Puzzles played today", n(a["attempts_day"])),
            ("This week", n(a["attempts_week"])),
            ("All time", n(a["attempts_total"])),
            ("Storms today", n(a["storm_day"])),
            ("Storms this week", n(a["storm_week"])),
        ]),
        ("Puzzles", [
            ("Added today", n(p["added_day"])),
            ("In play", f"{n(p['active'])} of {n(p['total'])}"),
            ("Never played", n(p["unplayed"])),
            ("Database size", f"{(o['storage']['bytes'] or 0) / 1e6:,.0f} MB"),
        ]),
        ("Imports", [
            ("Waiting", n(im["queued"])), ("Running", n(im["running"])), ("Failed", n(im["failed"])),
        ]),
    ]
    admin_url = f"{base_url}/admin"

    text = [f"Don't Blunder?? · {date} · the last 24 hours", ""]
    for title, rows in sections:
        text.append(title.upper())
        text += [f"  {k}: {v}" for k, v in rows]
        text.append("")
    if names:
        shown = names[:MAX_NAMES]
        text.append("NEW SIGN-UPS: " + ", ".join(shown) + (f" and {len(names) - len(shown)} more" if len(names) > len(shown) else ""))
        text.append("")
    text.append(f"SUGGESTIONS: {o['feedback_new']} new")
    for s in suggestions:
        first = s["message"].strip().splitlines()[0][:140]
        text.append(f"  - {first}" + (f" ({s['page']})" if s["page"] else ""))
    text += ["", f"Admin: {admin_url}", "", "Sent daily. To stop it, remove CRON_SECRET in Vercel."]

    e = html.escape
    cell = "padding:4px 16px 4px 0;border-bottom:1px solid #eee"
    parts = [f'<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#1c1d21;max-width:560px">',
             f'<h2 style="margin:0 0 4px">Don\'t Blunder?? daily</h2>',
             f'<p style="color:#666;margin:0 0 16px">{e(date)} · the last 24 hours</p>']
    for title, rows in sections:
        parts.append(f'<h3 style="margin:18px 0 6px">{e(title)}</h3><table style="border-collapse:collapse">')
        parts += [f'<tr><td style="{cell};color:#666">{e(k)}</td><td style="{cell};font-weight:600">{e(v)}</td></tr>'
                  for k, v in rows]
        parts.append("</table>")
    if names:
        shown = names[:MAX_NAMES]
        more = f" and {len(names) - len(shown)} more" if len(names) > len(shown) else ""
        parts.append(f'<h3 style="margin:18px 0 6px">New sign-ups</h3><p style="margin:0">{e(", ".join(shown) + more)}</p>')
    parts.append(f'<h3 style="margin:18px 0 6px">Suggestions: {o["feedback_new"]} new</h3>')
    if suggestions:
        parts.append("<ul style=\"margin:0;padding-left:18px\">" + "".join(
            f'<li>{e(s["message"].strip().splitlines()[0][:140])}'
            + (f' <span style="color:#666">({e(s["page"])})</span>' if s["page"] else "") + "</li>"
            for s in suggestions) + "</ul>")
    parts.append(f'<p style="margin:22px 0 0"><a href="{e(admin_url)}" style="color:#c2185b;font-weight:600">'
                 f'Open the admin page →</a></p>'
                 f'<p style="color:#999;font-size:12px;margin-top:22px">Sent daily. To stop it, remove CRON_SECRET in Vercel.</p></div>')
    return subject, "\n".join(text), "".join(parts)


def send_daily(conn: Connection, base_url: str, env=os.environ, force: bool = False,
               now: dt.datetime | None = None, opener=None) -> dict:
    """Send the summary, once per UTC day (``force``: send anyway, e.g. from the admin page)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if not configured(env):
        return {"sent": False, "error": "Email isn't set up: RESEND_API_KEY and NOTIFY_EMAIL (or SUMMARY_EMAIL)."}
    if not force and not _claim(conn, int(now.strftime("%Y%m%d"))):
        return {"sent": False, "error": "Already sent today."}
    subject, text, body = build(conn, base_url, now)
    ok = mail.send(recipient(env), subject, text, body, env=env, opener=opener)
    if not ok and not force:  # let the next call (a retry, or tomorrow) try again
        conn.execute("UPDATE model_params SET n = 0 WHERE name = ?", (MARKER,))
        conn.commit()
    return {"sent": ok, "to": recipient(env), "subject": subject,
            **({} if ok else {"error": "The email service didn't accept it: check RESEND_API_KEY and the logs."})}
