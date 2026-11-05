"""Users, browser sessions and sign-in identities."""

from __future__ import annotations

import logging
import secrets
import time
import uuid
from dataclasses import dataclass

from .auth import Profile
from .db import Connection

log = logging.getLogger("dontblunder")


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


MERGE_TTL = 15 * 60  # seconds a "merge that account into this one?" offer lasts
PROVIDER_NAMES = {"lichess": "Lichess", "google": "Google", "apple": "Apple"}


class AccountError(Exception):
    """A request we refuse, with a message for the player."""


@dataclass
class SignIn:
    user_id: str  # who's signed in afterwards
    merge_token: str | None = None  # set when the identity belongs to another account


def sign_in(conn: Connection, provider: str, profile: Profile, current: dict | None) -> str:
    """The user id signed in afterwards (see sign_in_detail)."""
    return sign_in_detail(conn, provider, profile, current).user_id


def sign_in_detail(conn: Connection, provider: str, profile: Profile, current: dict | None) -> SignIn:
    """Work out who's signed in after this sign-in.

    * Known identity: that account. Except when someone signed in to a *different*
      account is linking it: they stay where they are and are offered a merge
      (they've just proved they own both).
    * New identity while playing as a guest or signed in: attached to the current
      user, so a guest's progress becomes their account's, and a signed-in
      player gains another way to sign in.
    * Otherwise: a new user.
    """
    row = conn.execute("SELECT user_id FROM identities WHERE provider = ? AND subject = ?",
                       (provider, profile.subject)).fetchone()
    merge = None
    if row:
        user_id = row["user_id"]
        conn.execute(
            "UPDATE identities SET username = ?, rating = ? WHERE provider = ? AND subject = ?",
            (profile.username, profile.rating, provider, profile.subject),
        )
        if current and current["id"] != user_id and identities(conn, current["id"]):
            merge = secrets.token_urlsafe(24)
            conn.execute("DELETE FROM merge_requests WHERE created_at < ?", (time.time() - MERGE_TTL,))
            conn.execute(
                "INSERT INTO merge_requests (token, keep_id, drop_id, provider, created_at) VALUES (?,?,?,?,?)",
                (merge, current["id"], user_id, provider, time.time()))
            user_id = current["id"]
    else:
        user_id = current["id"] if current else new_user(conn)["id"]
        conn.execute(
            "INSERT INTO identities (provider, subject, user_id, username, rating) VALUES (?,?,?,?,?)",
            (provider, profile.subject, user_id, profile.username, profile.rating),
        )
    conn.execute("UPDATE users SET name = ? WHERE id = ? AND name IS NULL",
                 (profile.username, user_id))
    conn.commit()
    return SignIn(user_id, merge)


def merge_request(conn: Connection, token: str, user_id: str) -> dict:
    """A pending merge offer, if it's this player's and still fresh."""
    row = conn.execute("SELECT * FROM merge_requests WHERE token = ?", (token,)).fetchone()
    if (not row or row["keep_id"] != user_id or row["created_at"] < time.time() - MERGE_TTL
            or not get_user(conn, row["drop_id"])):
        raise AccountError("That merge offer has expired. Sign in with the other account again to retry.")
    return row


def cancel_merge(conn: Connection, token: str, user_id: str) -> None:
    conn.execute("DELETE FROM merge_requests WHERE token = ? AND keep_id = ?", (token, user_id))
    conn.commit()


def merge_users(conn: Connection, keep_id: str, drop_id: str) -> None:
    """Move everything of ``drop_id``'s into ``keep_id`` and delete ``drop_id``.

    Ratings, pass counts and streaks are then rebuilt by replaying every rated
    attempt (service.rerate), as if one person had played them all. A puzzle
    both accounts had rated stays rated only the first time.
    """
    from . import service

    keep, drop = get_user(conn, keep_id), get_user(conn, drop_id)
    if not keep or not drop or keep_id == drop_id:
        raise AccountError("Nothing to merge.")
    for table in ("identities", "sessions", "issues", "attempts", "imports", "storm_runs",
                  "storm_moves", "feedback"):
        conn.execute(f"UPDATE {table} SET user_id = ? WHERE user_id = ?", (keep_id, drop_id))
    conn.execute(
        """INSERT INTO user_positions (user_id, position_id, own_move)
           SELECT ?, position_id, own_move FROM user_positions WHERE user_id = ?
           ON CONFLICT (user_id, position_id) DO NOTHING""", (keep_id, drop_id))
    conn.execute("DELETE FROM user_positions WHERE user_id = ?", (drop_id,))
    for m in conn.execute("SELECT club_id, role FROM club_members WHERE user_id = ?", (drop_id,)).fetchall():
        mine = conn.execute("SELECT role FROM club_members WHERE club_id = ? AND user_id = ?",
                            (m["club_id"], keep_id)).fetchone()
        if mine is None:
            conn.execute("UPDATE club_members SET user_id = ? WHERE club_id = ? AND user_id = ?",
                         (keep_id, m["club_id"], drop_id))
        else:
            if m["role"] == "owner":
                conn.execute("UPDATE club_members SET role = 'owner' WHERE club_id = ? AND user_id = ?",
                             (m["club_id"], keep_id))
            conn.execute("DELETE FROM club_members WHERE club_id = ? AND user_id = ?", (m["club_id"], drop_id))
    conn.execute("UPDATE clubs SET created_by = ? WHERE created_by = ?", (keep_id, drop_id))
    # A puzzle both accounts had rated: only the first try counts.
    conn.execute(
        """UPDATE attempts SET rated = 0 WHERE user_id = ? AND rated = 1 AND id > (
               SELECT MIN(b.id) FROM attempts b WHERE b.user_id = attempts.user_id
               AND b.position_id = attempts.position_id AND b.rated = 1)""", (keep_id,))
    supporter = [t for t in (keep["supporter_since"], drop["supporter_since"]) if t is not None]
    blocked = keep if keep["blocked_at"] is not None else drop  # a block can't be shed by merging
    conn.execute(
        """UPDATE users SET display_name = ?, name = ?, leaderboard = ?, supporter_since = ?,
               blocked_at = ?, blocked_reason = ?, created_at = ?,
               attempts = (SELECT COUNT(*) FROM attempts WHERE user_id = ? AND rated = 1)
           WHERE id = ?""",
        (keep["display_name"] or drop["display_name"], keep["name"] or drop["name"],
         min(keep["leaderboard"], drop["leaderboard"]),  # the more private choice
         min(supporter) if supporter else None, blocked["blocked_at"], blocked["blocked_reason"],
         min(keep["created_at"], drop["created_at"]), keep_id, keep_id))
    conn.execute("DELETE FROM merge_requests WHERE keep_id = ? OR drop_id = ?", (drop_id, drop_id))
    conn.execute("DELETE FROM users WHERE id = ?", (drop_id,))
    service.rerate(conn)  # commits


def unlink(conn: Connection, user_id: str, provider: str) -> None:
    """Remove a way of signing in, as long as another remains."""
    ids = identities(conn, user_id)
    if not any(i["provider"] == provider for i in ids):
        raise AccountError("That account isn't linked.")
    if len(ids) < 2:
        raise AccountError("That's your only way to sign in, so it can't be unlinked.")
    if provider == "apple":
        revoke_apple(conn, user_id)
    conn.execute("DELETE FROM identities WHERE user_id = ? AND provider = ?", (user_id, provider))
    conn.commit()


APP_CODE_TTL = 10 * 60  # seconds


def app_code(conn: Connection, kind: str, user_id: str | None = None, token: str | None = None) -> str:
    """A single-use code for the app's sign-in (see the app_codes table)."""
    code = secrets.token_urlsafe(24)
    conn.execute("DELETE FROM app_codes WHERE created_at < ?", (time.time() - APP_CODE_TTL,))
    conn.execute("INSERT INTO app_codes (code, kind, user_id, token, created_at) VALUES (?,?,?,?,?)",
                 (code, kind, user_id, token, time.time()))
    conn.commit()
    return code


def take_app_code(conn: Connection, code: str | None, kind: str) -> dict | None:
    """Use up a code: its row if it's valid, of this kind and fresh, else None."""
    if not code:
        return None
    row = conn.execute("DELETE FROM app_codes WHERE code = ? RETURNING *", (code,)).fetchone()
    conn.commit()
    if not row or row["kind"] != kind or row["created_at"] < time.time() - APP_CODE_TTL:
        return None
    return row


def revoke_apple(conn: Connection, user_id: str) -> None:
    """Revoke the player's Sign in with Apple tokens, before we forget them.
    Best effort: if Apple can't be reached, deleting or unlinking still goes ahead."""
    from . import apple

    for row in conn.execute("SELECT subject, refresh_token FROM identities WHERE user_id = ? AND provider = 'apple'",
                            (user_id,)).fetchall():
        if not row["refresh_token"]:
            log.warning("No Apple refresh token to revoke for %s (signed in before revoking was set up)",
                        row["subject"])
        elif not apple.revoking_configured():
            log.warning("Can't revoke Apple sign-in for %s: APPLE_KEY_ID etc. aren't set", row["subject"])
        else:
            try:
                apple.revoke(row["refresh_token"])
            except Exception:
                log.exception("Revoking Apple sign-in for %s failed", row["subject"])


def delete_user(conn: Connection, user_id: str) -> None:
    """Erase a user and everything tied to them. Puzzle ratings they moved stay
    (those belong to the positions and say nothing about who played them)."""
    from . import clubs

    revoke_apple(conn, user_id)
    clubs.forget_user(conn, user_id)
    conn.execute("DELETE FROM merge_requests WHERE keep_id = ? OR drop_id = ?", (user_id, user_id))
    conn.execute("DELETE FROM app_codes WHERE user_id = ?", (user_id,))
    for table in ("sessions", "identities", "issues", "attempts", "imports", "user_positions",
                  "storm_moves", "storm_runs", "feedback"):
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    conn.commit()
