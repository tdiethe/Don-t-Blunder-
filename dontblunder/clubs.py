"""Clubs: private leaderboards for a group of players (a chess club, friends).

Anyone signed in can start a club and share its invite code or link; whoever
has the code can join. Club leaderboards show every member who has played,
whether or not they appear on the public ones: joining is opting in.
The owner can rename the club, change the code (old links stop working),
remove members and delete the club. If the owner leaves, the longest-standing
member takes over.
"""

from __future__ import annotations

import re
import secrets
import time

from .db import Connection

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_LENGTH = 8  # 31^8 ≈ 8.5e11 codes; joining is rate limited too
MAX_OWNED = 5
MAX_JOINED = 20
MAX_MEMBERS = 500
NAME = re.compile(r"^\S(?:.{0,38}\S)?$")


class ClubError(Exception):
    """A request we refuse, with a message for the player."""


class NotFound(ClubError):
    pass


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalise_code(code: str) -> str:
    """'abcd-2345 ' → 'ABCD2345'; also accepts a whole invite link."""
    code = code.strip().rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def display_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def _clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", name or "").strip()
    if not NAME.match(name) or len(name) < 3:
        raise ClubError("Club names are 3 to 40 characters.")
    return name


def _member(conn: Connection, club_id: str, user_id: str) -> dict | None:
    return conn.execute("SELECT * FROM club_members WHERE club_id = ? AND user_id = ?",
                        (club_id, user_id)).fetchone()


def _club(conn: Connection, club_id: str, user_id: str, owner: bool = False) -> dict:
    """The club, if ``user_id`` is a member (its owner, with ``owner``)."""
    club = conn.execute("SELECT * FROM clubs WHERE id = ?", (club_id,)).fetchone()
    m = _member(conn, club_id, user_id) if club else None
    if not m:
        raise NotFound("No such club, or you're not a member.")
    if owner and m["role"] != "owner":
        raise ClubError("Only the club's owner can do that.")
    return {**club, "role": m["role"]}


def _count(conn: Connection, club_id: str) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM club_members WHERE club_id = ?",
                        (club_id,)).fetchone()["n"]


def create(conn: Connection, user_id: str, name: str) -> dict:
    name = _clean_name(name)
    owned = conn.execute("SELECT COUNT(*) AS n FROM club_members WHERE user_id = ? AND role = 'owner'",
                         (user_id,)).fetchone()["n"]
    if owned >= MAX_OWNED:
        raise ClubError(f"You can run up to {MAX_OWNED} clubs.")
    _check_joined(conn, user_id)
    club_id, now = secrets.token_urlsafe(9), time.time()
    conn.execute("INSERT INTO clubs (id, name, invite_code, created_by, created_at) VALUES (?,?,?,?,?)",
                 (club_id, name, new_code(), user_id, now))
    conn.execute("INSERT INTO club_members (club_id, user_id, role, joined_at) VALUES (?,?,'owner',?)",
                 (club_id, user_id, now))
    conn.commit()
    return club_id


def _check_joined(conn: Connection, user_id: str) -> None:
    n = conn.execute("SELECT COUNT(*) AS n FROM club_members WHERE user_id = ?", (user_id,)).fetchone()["n"]
    if n >= MAX_JOINED:
        raise ClubError(f"You can be in up to {MAX_JOINED} clubs.")


def by_code(conn: Connection, code: str) -> dict | None:
    code = normalise_code(code)
    if len(code) != CODE_LENGTH:
        return None
    return conn.execute("SELECT * FROM clubs WHERE invite_code = ?", (code,)).fetchone()


def preview(conn: Connection, code: str, user_id: str | None) -> dict:
    """What an invite link shows before joining: the club's name and size."""
    club = by_code(conn, code)
    if not club:
        raise NotFound("That invite code doesn't match a club. It may have been changed.")
    return {"name": club["name"], "members": _count(conn, club["id"]),
            "id": club["id"] if user_id and _member(conn, club["id"], user_id) else None}


def join(conn: Connection, user_id: str, code: str) -> str:
    club = by_code(conn, code)
    if not club:
        raise NotFound("That invite code doesn't match a club. It may have been changed.")
    if _member(conn, club["id"], user_id):
        return club["id"]
    _check_joined(conn, user_id)
    if _count(conn, club["id"]) >= MAX_MEMBERS:
        raise ClubError("That club is full.")
    conn.execute("INSERT INTO club_members (club_id, user_id, role, joined_at) VALUES (?,?,'member',?)",
                 (club["id"], user_id, time.time()))
    conn.commit()
    return club["id"]


def leave(conn: Connection, user_id: str, club_id: str) -> None:
    club = _club(conn, club_id, user_id)
    _remove(conn, club_id, user_id, club["role"] == "owner")
    conn.commit()


def _remove(conn: Connection, club_id: str, user_id: str, was_owner: bool) -> None:
    conn.execute("DELETE FROM club_members WHERE club_id = ? AND user_id = ?", (club_id, user_id))
    if not was_owner:
        return
    heir = conn.execute(
        """SELECT user_id FROM club_members WHERE club_id = ? ORDER BY joined_at, user_id LIMIT 1""",
        (club_id,)).fetchone()
    if heir:
        conn.execute("UPDATE club_members SET role = 'owner' WHERE club_id = ? AND user_id = ?",
                     (club_id, heir["user_id"]))
    else:
        conn.execute("DELETE FROM clubs WHERE id = ?", (club_id,))


def forget_user(conn: Connection, user_id: str) -> None:
    """Take a deleted player out of every club (no commit: part of the deletion)."""
    for m in conn.execute("SELECT club_id, role FROM club_members WHERE user_id = ?", (user_id,)).fetchall():
        _remove(conn, m["club_id"], user_id, m["role"] == "owner")


def remove_member(conn: Connection, owner_id: str, club_id: str, member_id: str) -> None:
    _club(conn, club_id, owner_id, owner=True)
    if member_id == owner_id:
        raise ClubError("To leave your own club, use Leave.")
    conn.execute("DELETE FROM club_members WHERE club_id = ? AND user_id = ?", (club_id, member_id))
    conn.commit()


def rename(conn: Connection, owner_id: str, club_id: str, name: str) -> None:
    _club(conn, club_id, owner_id, owner=True)
    conn.execute("UPDATE clubs SET name = ? WHERE id = ?", (_clean_name(name), club_id))
    conn.commit()


def reset_code(conn: Connection, owner_id: str, club_id: str) -> None:
    _club(conn, club_id, owner_id, owner=True)
    conn.execute("UPDATE clubs SET invite_code = ? WHERE id = ?", (new_code(), club_id))
    conn.commit()


def delete(conn: Connection, owner_id: str, club_id: str) -> None:
    _club(conn, club_id, owner_id, owner=True)
    conn.execute("DELETE FROM club_members WHERE club_id = ?", (club_id,))
    conn.execute("DELETE FROM clubs WHERE id = ?", (club_id,))
    conn.commit()


def member_of(conn: Connection, club_id: str, user_id: str) -> dict:
    """The club for its leaderboard; NotFound for non-members."""
    return _club(conn, club_id, user_id)


def mine(conn: Connection, user_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT c.*, m.role, (SELECT COUNT(*) FROM club_members x WHERE x.club_id = c.id) AS members
           FROM clubs c JOIN club_members m ON m.club_id = c.id
           WHERE m.user_id = ? ORDER BY c.name, c.id""", (user_id,)).fetchall()
    return [club_json(r) for r in rows]


def club_json(r: dict) -> dict:
    return {"id": r["id"], "name": r["name"], "role": r["role"], "members": r["members"],
            "code": display_code(r["invite_code"])}


def detail(conn: Connection, user_id: str, club_id: str) -> dict:
    """A member's view: the club, its invite code and who's in it."""
    from .profiles import _identities, ensure_public_id, public_name, shows_badge

    club = _club(conn, club_id, user_id)
    rows = conn.execute(
        """SELECT u.*, m.role, m.joined_at FROM club_members m JOIN users u ON u.id = m.user_id
           WHERE m.club_id = ? ORDER BY m.role DESC, m.joined_at""", (club_id,)).fetchall()
    ids = _identities(conn, [r["id"] for r in rows])
    members = [{"name": public_name(r, ids[r["id"]]),
                "player": r["public_id"] or ensure_public_id(conn, r["id"]),
                "role": r["role"], "you": r["id"] == user_id, "joined_at": r["joined_at"],
                "supporter": shows_badge(r)}
               for r in rows]
    return {**club_json({**club, "members": len(rows)}), "people": members}
