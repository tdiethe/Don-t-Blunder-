"""FastAPI web app: JSON API + a static single-page frontend."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, service, timemodel, trueskill
from .grading import classify
from .trueskill import Rating

STATIC = Path(__file__).parent / "static"
COOKIE = "dbuid"


class AttemptIn(BaseModel):
    ticket: str
    uci: str | None = None  # None: the clock ran out
    time_used: float | None = None  # seconds, measured by the client


def rating_json(r: Rating) -> dict:
    return {"mu": round(r.mu, 3), "sigma": round(r.sigma, 3), "elo": r.elo,
            "provisional": r.sigma > 4.0}


def create_app(db_path: str | os.PathLike | None = None) -> FastAPI:
    conn = db.connect(db_path or db.DEFAULT_DB)
    app = FastAPI(title="Don't Blunder??")

    def get_conn() -> sqlite3.Connection:
        return conn

    def current_user(request: Request, response: Response, conn=Depends(get_conn)):
        user = service.get_or_create_user(conn, request.cookies.get(COOKIE))
        if request.cookies.get(COOKIE) != user["id"]:
            response.set_cookie(COOKIE, user["id"], max_age=10 * 365 * 86400, samesite="lax",
                                httponly=True)
        return user

    def user_json(user) -> dict:
        return {"rating": rating_json(Rating(user["mu"], user["sigma"])),
                "attempts": user["attempts"], "passes": user["passes"]}

    @app.get("/api/me")
    def me(user=Depends(current_user)):
        return user_json(user)

    @app.get("/api/stats")
    def stats(conn=Depends(get_conn)):
        n = conn.execute("SELECT COUNT(*), COALESCE(SUM(attempts),0) FROM positions").fetchone()
        return {"positions": n[0], "attempts": n[1]}

    @app.get("/api/model")
    def model(conn=Depends(get_conn)):
        g = service.get_gamma(conn)
        n = conn.execute("SELECT n FROM model_params WHERE name='gamma'").fetchone()[0]
        return {"gamma": {"mu": g.mu, "sigma": g.sigma, "n": n,
                          "elo_per_doubling": round(g.mu * trueskill.ELO_PER_MU),
                          "elo_per_doubling_sd": round(g.sigma * trueskill.ELO_PER_MU)},
                "t_ref": timemodel.T_REF}

    @app.get("/api/puzzle/next")
    def next_puzzle(user=Depends(current_user), conn=Depends(get_conn)):
        issued = service.issue_puzzle(conn, user)
        if issued is None:
            raise HTTPException(404, "No puzzles yet - run `python -m dontblunder demo` or ingest some games")
        pos, issue = issued
        return {
            "id": pos["id"],
            "ticket": issue["id"],
            "time_limit": issue["time_limit"],
            "fen": pos["fen"],
            "legal": service.legal_moves(conn, pos["id"]),
            "rating": rating_json(Rating(pos["mu"], pos["sigma"])),
            "attempts": pos["attempts"],
            "passes": pos["passes"],
            "me": user_json(user),
        }

    @app.post("/api/puzzle/{position_id}/attempt")
    def attempt(position_id: int, body: AttemptIn, user=Depends(current_user),
                conn=Depends(get_conn)):
        try:
            res = service.submit_attempt(conn, user, position_id, body.uci, body.ticket,
                                         body.time_used)
        except service.InvalidIssue as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "Unknown puzzle")
        except ValueError:
            raise HTTPException(400, "Illegal move")
        pos = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
        moves = [dict(m) for m in service.move_table(conn, position_id)]
        for m in moves:
            del m["position_id"]
            m["classification"] = classify(m["loss"]).value
        return {
            "outcome": res.outcome.value,
            "classification": res.classification,
            "loss": res.loss,
            "rated": res.rated,
            "time": {"limit": res.time_limit, "used": round(res.time_used, 2),
                     "timed_out": res.timed_out, "scored_at": res.scored_at,
                     "expected_pass": round(timemodel.pass_probability(
                         res.user_before, res.puzzle_before, res.gamma_before, res.time_limit), 3)},
            "gamma": {"before": round(res.gamma_before.mu * trueskill.ELO_PER_MU),
                      "after": round(res.gamma_after.mu * trueskill.ELO_PER_MU)},
            "user": {"before": rating_json(res.user_before), "after": rating_json(res.user_after)},
            "puzzle": {"before": rating_json(res.puzzle_before),
                       "after": rating_json(res.puzzle_after)},
            "game": {
                "blunder_uci": pos["blunder_uci"], "blunder_san": pos["blunder_san"],
                "blunder_loss": pos["blunder_loss"], "mover_elo": pos["mover_elo"],
                "url": pos["game_url"], "white": pos["white"], "black": pos["black"],
                "time_control": pos["time_control"], "source": pos["source"],
                "occurrences": pos["occurrences"],
            },
            "moves": moves,
        }

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
