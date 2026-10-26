"""Assemble the single-file, serverless Don't Blunder?? page (published as a claude.ai artifact).

The page embeds dontblunder/demo_puzzles.json and dontblunder/static/board.js, and app.js is a
browser port of trueskill/grading/timemodel/service. Usage: python standalone/build.py [out.html]
"""
import hashlib
import json
import sys
from pathlib import Path

here = Path(__file__).parent
repo = here.parent
out = Path(sys.argv[1]) if len(sys.argv) > 1 else here / "dont-blunder.html"

puzzles = []
for p in json.loads((repo / "dontblunder/demo_puzzles.json").read_text()):
    moves = sorted(p["moves"], key=lambda m: (m["loss"], -m["win"]))
    puzzles.append({
        "id": hashlib.sha1(p["epd"].encode()).hexdigest()[:12],
        "fen": p["fen"],
        "blunder_uci": p["blunder_uci"],
        "blunder_san": p["blunder_san"],
        "blunder_loss": p["blunder_loss"],
        "mover_elo": p["mover_elo"],
        "moves": [{"uci": m["uci"], "san": m["san"], "cp": m["cp"], "mate": m["mate"],
                   "win": round(m["win"], 1), "loss": round(m["loss"], 2)} for m in moves],
    })

html = (here / "template.html").read_text()
html = html.replace("/*PUZZLES*/", json.dumps(puzzles, separators=(",", ":")))
html = html.replace("/*PIECES_JS*/", (repo / "dontblunder/static/pieces.js").read_text())
html = html.replace("/*BOARD_JS*/", (repo / "dontblunder/static/board.js").read_text())
html = html.replace("/*APP_JS*/", (here / "app.js").read_text())
out.write_text(html)
print(f"{out}: {len(html) // 1024} KB, {len(puzzles)} puzzles")
