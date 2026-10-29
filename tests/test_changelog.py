import re
import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from dontblunder import changelog
from dontblunder.app import create_app

ROOT = Path(__file__).resolve().parent.parent


def test_version_matches_pyproject():
    """Releasing means adding a changelog entry *and* bumping pyproject.toml."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert changelog.version() == project["version"], \
        "the newest CHANGELOG.md entry and pyproject.toml's version differ"


def test_changelog_is_well_formed():
    releases = changelog.releases()
    key = lambda r: tuple(int(n) for n in r["version"].split("."))  # noqa: E731
    assert [key(r) for r in releases] == sorted((key(r) for r in releases), reverse=True)
    assert len({r["version"] for r in releases}) == len(releases)
    assert [r["date"] for r in releases] == sorted((r["date"] for r in releases), reverse=True)
    for r in releases:
        assert r["sections"], r["version"]
        for s in r["sections"]:
            assert s["name"] in ("New", "Changed", "Fixed"), (r["version"], s["name"])
            assert s["items"] and all(i.strip() for i in s["items"])


def test_inline_markdown_is_safe():
    assert changelog.inline("**Streaks** and *you*") == "<b>Streaks</b> and <i>you</i>"
    assert changelog.inline("rating − 3σ") == "rating − 3σ"
    assert changelog.inline("[Clubs](/clubs)") == '<a href="/clubs">Clubs</a>'
    assert 'target="_blank"' in changelog.inline("[x](https://example.org)")
    assert changelog.inline("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"
    assert changelog.inline("[bad](javascript:alert)") == "bad"
    assert changelog.inline("[bad](//evil.example)") == "bad"


def test_parse_wrapped_items():
    text = """# Changelog
intro, ignored
## 1.2.3 · 2026-01-02 · Title
### Fixed
- one that
  wraps
- two
"""
    [r] = changelog.parse(text)
    assert r == {"version": "1.2.3", "date": "2026-01-02", "title": "Title",
                 "sections": [{"name": "Fixed", "items": ["one that wraps", "two"]}]}


def test_pages(tmp_path):
    c = TestClient(create_app(str(tmp_path / "t.sqlite3")))
    v = changelog.version()
    assert c.get("/api/site").json()["version"] == v
    assert c.get("/api/health").json()["version"] == v
    d = c.get("/api/changelog").json()
    assert d["version"] == v and d["releases"][0]["version"] == v
    page = c.get("/changelog")
    assert page.status_code == 200 and "changelog.js" in page.text
    assert 'href="/changelog"' in c.get("/").text
    assert re.match(r"^\d+\.\d+\.\d+$", v)
