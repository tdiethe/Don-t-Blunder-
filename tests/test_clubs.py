import time

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, clubs, db
from dontblunder.app import create_app
from dontblunder.auth import Profile


@pytest.fixture
def site(db_target):
    """Signed-in owner, mia (opted out of public boards), sam, plus a guest."""
    conn = db.connect(db_target)
    app = create_app(db_target)
    people = {}

    def player(name, mu, attempts, signed_in=True):
        user_id = accounts.sign_in(conn, "lichess", Profile(name, name), None) if signed_in \
            else accounts.new_user(conn)["id"]
        conn.execute("UPDATE users SET mu = ?, sigma = 3, attempts = ? WHERE id = ?", (mu, attempts, user_id))
        conn.commit()
        client = TestClient(app)
        client.cookies.set("dbs", accounts.start_session(conn, user_id), domain="testserver.local")
        return {"id": user_id, "c": client}

    people["owner"] = player("owner", 26.0, 20)
    people["mia"] = player("mia", 30.0, 3)  # few attempts, and opted out of public boards
    people["sam"] = player("sam", 24.0, 15)
    people["guest"] = player("guest", 40.0, 50, signed_in=False)
    conn.execute("UPDATE users SET leaderboard = 0 WHERE id = ?", (people["mia"]["id"],))
    conn.execute("INSERT INTO storm_runs (id, user_id, started_at, duration, ended_at, solved) "
                 "VALUES ('r1', ?, ?, 180, ?, 17)", (people["mia"]["id"], time.time() - 60, time.time()))
    conn.commit()
    yield conn, people
    conn.close()


def board(client, club="", kind="rating"):
    r = client.get(f"/api/leaderboard?board={kind}" + (f"&club={club}" if club else ""))
    return r.status_code, [e["name"] for e in r.json().get("entries", [])]


def make_club(people, name="Hackney Chess Club"):
    r = people["owner"]["c"].post("/api/clubs", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def test_create_invite_join_and_club_board(site):
    conn, people = site
    club = make_club(people)
    assert club["role"] == "owner" and club["members"] == 1 and len(club["code"]) == 9  # ABCD-2345
    code = club["code"]

    # The invite link shows the club; anyone may look, members get its id.
    preview = people["guest"]["c"].get(f"/api/clubs/invite/{code.replace('-', '').lower()}").json()
    assert preview == {"name": "Hackney Chess Club", "members": 1, "id": None}
    assert people["owner"]["c"].get(f"/api/clubs/invite/{code}").json()["id"] == club["id"]

    # Guests can't join; signed-in players can, with the code in any form.
    assert people["guest"]["c"].post("/api/clubs/join", json={"code": code}).status_code == 403
    for who, form in (("mia", code.lower()), ("sam", f"https://x.example/join/{code.replace('-', '')}")):
        assert people[who]["c"].post("/api/clubs/join", json={"code": form}).json()["id"] == club["id"]
    assert people["sam"]["c"].post("/api/clubs/join", json={"code": code}).status_code == 200  # again: no-op
    assert people["sam"]["c"].post("/api/clubs/join", json={"code": "NOPE-NOPE"}).status_code == 404

    # Public board: 10+ attempts and opted in. Club board: every member who has played.
    assert board(people["owner"]["c"]) == (200, ["owner", "sam"])
    assert board(people["owner"]["c"], club["id"]) == (200, ["mia", "owner", "sam"])
    assert board(people["sam"]["c"], club["id"], "storm") == (200, ["mia"])
    assert board(people["owner"]["c"])[1] == ["owner", "sam"]
    # Not for outsiders.
    assert board(people["guest"]["c"], club["id"])[0] == 404
    assert TestClient(people["owner"]["c"].app).get(f"/api/leaderboard?club={club['id']}").status_code == 404
    assert people["guest"]["c"].get(f"/api/clubs/{club['id']}").status_code == 404

    mine = people["mia"]["c"].get("/api/clubs").json()
    assert [(c["name"], c["role"], c["members"]) for c in mine["clubs"]] == [("Hackney Chess Club", "member", 3)]
    detail = people["mia"]["c"].get(f"/api/clubs/{club['id']}").json()
    assert [(p["name"], p["role"], p["you"]) for p in detail["people"]] == [
        ("owner", "owner", False), ("mia", "member", True), ("sam", "member", False)]

    # Blocked players drop off club boards too.
    conn.execute("UPDATE users SET blocked_at = 1 WHERE id = ?", (people["sam"]["id"],))
    conn.commit()
    assert board(people["owner"]["c"], club["id"])[1] == ["mia", "owner"]


def test_owner_tools(site):
    conn, people = site
    club = make_club(people)
    cid, old = club["id"], club["code"]
    for who in ("mia", "sam"):
        people[who]["c"].post("/api/clubs/join", json={"code": old})

    # Members can't manage.
    assert people["sam"]["c"].post(f"/api/clubs/{cid}", json={"name": "Mine now"}).status_code == 400
    assert people["sam"]["c"].post(f"/api/clubs/{cid}/delete").status_code == 400

    owner = people["owner"]["c"]
    assert owner.post(f"/api/clubs/{cid}", json={"name": "  Hackney   CC "}).json()["name"] == "Hackney CC"
    assert owner.post(f"/api/clubs/{cid}", json={"name": "x"}).status_code == 400
    new = owner.post(f"/api/clubs/{cid}", json={"new_code": True}).json()["code"]
    assert new != old
    assert people["guest"]["c"].get(f"/api/clubs/invite/{old}").status_code == 404
    assert people["guest"]["c"].get(f"/api/clubs/invite/{new}").status_code == 200

    sam_public = next(p["player"] for p in owner.get(f"/api/clubs/{cid}").json()["people"] if p["name"] == "sam")
    after = owner.post(f"/api/clubs/{cid}/remove", json={"player": sam_public}).json()
    assert [p["name"] for p in after["people"]] == ["owner", "mia"]
    assert people["sam"]["c"].get(f"/api/clubs/{cid}").status_code == 404

    # The owner leaves: mia (longest-standing) takes over. She leaves: the club goes.
    assert owner.post(f"/api/clubs/{cid}/leave").status_code == 200
    assert people["mia"]["c"].get(f"/api/clubs/{cid}").json()["role"] == "owner"
    assert people["mia"]["c"].post(f"/api/clubs/{cid}/leave").status_code == 200
    assert conn.execute("SELECT COUNT(*) AS n FROM clubs").fetchone()["n"] == 0


def test_delete_club_and_deleted_players(site):
    conn, people = site
    a = make_club(people, "Club A")
    b = make_club(people, "Club B")
    people["mia"]["c"].post("/api/clubs/join", json={"code": a["code"]})
    people["mia"]["c"].post("/api/clubs/join", json={"code": b["code"]})
    assert people["owner"]["c"].post(f"/api/clubs/{b['id']}/delete").status_code == 200
    assert [c["name"] for c in people["mia"]["c"].get("/api/clubs").json()["clubs"]] == ["Club A"]

    # Deleting the owner's account hands Club A to mia.
    accounts.delete_user(conn, people["owner"]["id"])
    assert people["mia"]["c"].get(f"/api/clubs/{a['id']}").json()["role"] == "owner"
    assert conn.execute("SELECT COUNT(*) AS n FROM club_members").fetchone()["n"] == 1


def test_limits_and_validation(site, monkeypatch):
    conn, people = site
    owner = people["owner"]["c"]
    assert owner.post("/api/clubs", json={"name": "ab"}).status_code == 400
    assert owner.post("/api/clubs", json={"name": "x" * 41}).status_code == 400
    assert people["guest"]["c"].post("/api/clubs", json={"name": "Guests"}).status_code == 403
    for i in range(clubs.MAX_OWNED):
        make_club(people, f"Club {i}")
    r = owner.post("/api/clubs", json={"name": "One too many"})
    assert r.status_code == 400 and "up to" in r.json()["detail"]

    # Guessing codes is rate limited; right codes don't count.
    monkeypatch.setattr("dontblunder.app.CLUB_CODES_PER_HOUR", 3)
    good = owner.get("/api/clubs").json()["clubs"][0]["code"]
    sam = people["sam"]["c"]
    for _ in range(5):
        assert sam.get(f"/api/clubs/invite/{good}").status_code == 200
    statuses = [sam.post("/api/clubs/join", json={"code": f"AAAA-AAA{i}"}).status_code for i in range(2, 7)]
    assert statuses == [404, 404, 404, 429, 429]
    assert sam.post("/api/clubs/join", json={"code": good}).status_code == 429  # locked out for a while


def test_codes():
    code = clubs.new_code()
    assert len(code) == clubs.CODE_LENGTH and set(code) <= set(clubs.CODE_ALPHABET)
    assert clubs.normalise_code(" abcd-2345/ ") == "ABCD2345"
    assert clubs.normalise_code("https://dont-blunder.vercel.app/join/ABCD2345") == "ABCD2345"
    assert clubs.display_code("ABCD2345") == "ABCD-2345"


def test_pages(site):
    _, people = site
    c = people["guest"]["c"]
    for path in ("/clubs", "/join/ABCD2345"):
        r = c.get(path)
        assert r.status_code == 200 and "clubs.js" in r.text
