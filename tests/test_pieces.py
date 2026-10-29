import re
from pathlib import Path

from fastapi.testclient import TestClient

from dontblunder.app import create_app

STATIC = Path(__file__).resolve().parent.parent / "dontblunder" / "static"
JS = (STATIC / "pieces.js").read_text()


def file_sets():
    return [name.lower() for name, _by in re.findall(r'fileSet\("([^"]+)", "([^"]+)"\)', JS)]


def test_every_piece_set_is_complete_and_credited():
    sets = file_sets()
    assert len(sets) >= 6
    about = (STATIC / "about.html").read_text()
    readme = (STATIC.parent.parent / "pieces" / "README.md").read_text().lower()
    for s in sets:
        files = sorted(p.name for p in (STATIC / "pieces" / s).glob("*.svg"))
        assert files == sorted(f"{c}{k}.svg" for c in "wb" for k in "KQRBNP"), s
        for f in files:
            svg = (STATIC / "pieces" / s / f).read_text()
            assert "<svg" in svg and "<script" not in svg.lower(), (s, f)
        assert s.capitalize() in about and s in readme, f"{s} needs a credit"


def test_board_themes_are_well_formed():
    themes = re.findall(r'(\w+): \{ name: "[^"]+", light: (null|"#[0-9a-f]{6}"), dark: (null|"#[0-9a-f]{6}") \}', JS)
    keys = [t[0] for t in themes]
    assert "green" in keys and len(keys) >= 6 and len(set(keys)) == len(keys)
    assert re.search(r'DEFAULT_BOARD_THEME = "green"', JS)


def test_piece_files_are_served(tmp_path):
    c = TestClient(create_app(str(tmp_path / "t.sqlite3")))
    for s in file_sets():
        r = c.get(f"/static/pieces/{s}/wK.svg")
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")


def test_vercelignore_keeps_the_app_files():
    """.vercelignore uses .gitignore rules: "pieces/" matched dontblunder/static/pieces/
    too, so the piece sets were never deployed and showed up blank."""
    root = STATIC.parent.parent
    app_dirs = {p.name for p in (root / "dontblunder").rglob("*") if p.is_dir() and "__pycache__" not in p.parts}
    app_files = {p.name for p in (root / "dontblunder").rglob("*") if p.is_file()}
    for line in (root / ".vercelignore").read_text().splitlines():
        pat = line.strip()
        if not pat or pat.startswith("#") or pat.startswith("/") or "*" in pat:
            continue  # anchored to the root, or a wildcard we don't use for app files
        name = pat.rstrip("/")
        assert name not in app_dirs | app_files, \
            f'.vercelignore "{pat}" also matches dontblunder/**/{name}: anchor it as "/{pat}"'
