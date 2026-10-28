import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db
from dontblunder.app import create_app
from dontblunder.auth import Profile


@pytest.fixture
def site(db_target, monkeypatch):
    monkeypatch.setenv("ADMINS", "lichess:boss")
    conn = db.connect(db_target)
    app = create_app(db_target)
    clients, ids = {}, {}
    for name in ("boss", "ann"):
        uid = accounts.sign_in(conn, "lichess", Profile(name, name), None)
        conn.execute("UPDATE users SET mu = 30, sigma = 2, attempts = 20 WHERE id = ?", (uid,))
        c = TestClient(app)
        c.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
        clients[name], ids[name] = c, uid
    conn.commit()
    yield conn, clients
    conn.close()


def badges(client, club=""):
    """Supporter flags by name: leaderboard, (club page), and public profiles."""
    board = client.get(f"/api/leaderboard{f'?club={club}' if club else ''}").json()["entries"]
    out = {e["name"]: e["supporter"] for e in board}
    for e in board:
        assert client.get(f"/api/players/{e['player']}").json()["supporter"] == out[e["name"]]
    return out


def test_supporter_badge(site):
    conn, c = site
    boss, ann = c["boss"], c["ann"]
    ann_id = ann.get("/api/profile").json()["player"]
    club = boss.post("/api/clubs", json={"name": "Badge Club"}).json()
    ann.post("/api/clubs/join", json={"code": club["code"]})
    assert badges(boss) == {"ann": False, "boss": False}

    # Only admins can award it.
    assert ann.post(f"/api/admin/users/{ann_id}/supporter", json={"supporter": True}).status_code == 404
    r = boss.post(f"/api/admin/users/{ann_id}/supporter", json={"supporter": True, "note": "Revolut, ref ann"})
    assert r.status_code == 200 and r.json()["supporter_since"]
    assert badges(boss) == {"ann": True, "boss": False}
    assert badges(boss, club["id"]) == {"ann": True, "boss": False}
    people = boss.get(f"/api/clubs/{club['id']}").json()["people"]
    assert {p["name"]: p["supporter"] for p in people} == {"boss": False, "ann": True}
    me = ann.get("/api/profile").json()
    assert me["supporter"] and me["is_supporter"] and me["supporter_badge"]
    log = boss.get("/api/admin/log").json()
    assert (log[0]["action"], log[0]["detail"]) == ("supporter", "Revolut, ref ann")
    assert boss.get("/api/admin/overview").json()["players"]["supporters"] == 1

    # Giving quietly: the badge can be hidden, but they're still a supporter.
    assert ann.post("/api/settings", json={"supporter_badge": False}).status_code == 200
    assert badges(boss) == {"ann": False, "boss": False}
    me = ann.get("/api/profile").json()
    assert not me["supporter"] and me["is_supporter"] and not me["supporter_badge"]
    ann.post("/api/settings", json={"supporter_badge": True})
    assert badges(boss)["ann"]

    # Marking again keeps the original date; removing takes the badge away.
    since = boss.get(f"/api/admin/users/{ann_id}").json()["supporter_since"]
    boss.post(f"/api/admin/users/{ann_id}/supporter", json={"supporter": True})
    assert boss.get(f"/api/admin/users/{ann_id}").json()["supporter_since"] == since
    boss.post(f"/api/admin/users/{ann_id}/supporter", json={"supporter": False})
    assert badges(boss) == {"ann": False, "boss": False}
    assert not ann.get("/api/profile").json()["is_supporter"]
