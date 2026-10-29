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
