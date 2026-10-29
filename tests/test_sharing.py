import re

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db
from dontblunder.app import create_app
from dontblunder.auth import Profile

PAGES = ["/", "/play", "/storm", "/leaderboard", "/clubs", "/about", "/changelog", "/donate",
         "/settings", "/profile", "/import", "/feedback", "/terms", "/privacy"]


def og(html, key):
    m = re.search(rf'<meta property="og:{key}" content="([^"]*)">', html)
    return m.group(1) if m else None


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "t.sqlite3")), base_url="https://dontblunder.example")


def test_every_page_has_a_link_preview(client):
    for path in PAGES:
        html = client.get(path).text
        assert "{{" not in html, path  # every placeholder filled in
        assert og(html, "image") == "https://dontblunder.example/static/brand/og-image.png", path
        assert og(html, "url") == f"https://dontblunder.example{path}", path
        assert og(html, "title") and og(html, "description"), path
        assert '<meta name="twitter:card" content="summary_large_image">' in html
    img = client.get("/static/brand/og-image.png")
    assert img.status_code == 200 and img.content[16:24] == (1200).to_bytes(4, "big") + (630).to_bytes(4, "big")
    assert client.get("/static/share.js").status_code == 200


def test_a_shared_profile_previews_the_player(tmp_path):
    target = str(tmp_path / "t.sqlite3")
    app = create_app(target)
    TestClient(app).get("/api/health")  # first start (backfills streaks) before the test data
    conn = db.connect(target)
    uid = accounts.sign_in(conn, "lichess", Profile("m", "magnus_fan"), None)
    conn.execute("UPDATE users SET passes = 42, best_streak = 7 WHERE id = ?", (uid,))
    conn.commit()
    c = TestClient(app)
    c.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
    pid = c.get("/api/profile").json()["player"]
    html = TestClient(app).get(f"/player/{pid}").text
    assert og(html, "title") == "magnus_fan on Don&#x27;t Blunder??"
    assert "42 puzzles solved" in og(html, "description") and "best streak 7" in og(html, "description")
    # Opted out of public pages: a generic preview, nothing about them.
    conn.execute("UPDATE users SET leaderboard = 0 WHERE id = ?", (uid,))
    conn.commit()
    html = TestClient(app).get(f"/player/{pid}").text
    assert "magnus_fan" not in html
    conn.close()


def test_legal_pages_still_show_the_contact(client, monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "hello@example.org")
    html = client.get("/privacy").text
    assert "mailto:hello@example.org" in html and "{{CONTACT}}" not in html


def test_share_icons_are_embedded_and_credited():
    from pathlib import Path

    static = Path(__file__).resolve().parent.parent / "dontblunder" / "static"
    js = (static / "share.js").read_text()
    icons = set(re.findall(r'^  "([a-z-]+)": \["0 0 \d+ \d+", "M[^"]+"\],$', js, re.M))
    used = set(re.findall(r'\["\w+", "([a-z-]+)", `', js)) | {"link", "share-nodes"}
    assert used <= icons and len(icons) == 8
    assert "<script" not in js.split("const Share")[0]  # just path data
    assert "Font Awesome" in (static / "about.html").read_text() and "CC BY 4.0" in js
