"""FastAPI web app: JSON API + a static single-page frontend."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, service, timemodel, trueskill
from .puzzles_json import seed_demo_if_empty
from .grading import classify
from .trueskill import Rating

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("dontblunder")

NO_DATABASE = (
    "No database is configured. On Vercel, connect a Postgres database (Storage → "
    "Neon) so the project has a DATABASE_URL environment variable, then redeploy."
)
COOKIE = "dbuid"


class AttemptIn(BaseModel):
    ticket: str
    uci: str | None = None  # None: the clock ran out
    time_used: float | None = None  # seconds, measured by the client


def rating_json(r: Rating) -> dict:
    return {"mu": round(r.mu, 3), "sigma": round(r.sigma, 3), "elo": r.elo,
            "provisional": r.sigma > 4.0}


def create_app(target: str | os.PathLike | None = None) -> FastAPI:
    """``target``: SQLite path or postgres:// URL (default: $DATABASE_URL or local SQLite)."""
    target = str(target) if target is not None else db.default_target()
    # On Vercel the filesystem doesn't persist, so SQLite isn't an option. Rather
    # than crash at startup (an opaque error page), serve the page and explain.
    config_error = NO_DATABASE if os.environ.get("VERCEL") and not db.is_postgres(target) else None
    app = FastAPI(title="Don't Blunder??")

    # The database is first touched on the first request, not at import, so
    # serverless builds can import the app without database access.
    # SQLite: one shared connection. Postgres: a connection per request, which
    # suits serverless hosting (use the provider's pooled connection URL).
    state: dict = {"ready": False, "shared": None}
    lock = threading.Lock()

    def ensure_ready() -> None:
        if config_error:
            raise HTTPException(503, config_error)
        with lock:
            if state["ready"]:
                return
            try:
                first = db.connect(target, init=False)
                with first.setup_lock():  # one instance at a time (Postgres)
                    first.init_schema()  # creates/migrates the schema if needed
                    seed_demo_if_empty(first)  # only with SEED_DEMO=1 and no puzzles yet
            except Exception as e:  # retried on the next request
                log.exception("database setup failed")
                raise HTTPException(
                    503, f"Couldn't connect to the database ({type(e).__name__}). "
                         "Check the database is running and DATABASE_URL is correct."
                ) from e
            if first.dialect == "sqlite":
                state["shared"] = first
            else:
                first.close()
            state["ready"] = True

    def get_conn():
        ensure_ready()
        if state["shared"] is not None:
            yield state["shared"]
            return
        conn = db.connect(target, init=False)
        try:
            yield conn
        finally:
            conn.close()

    def current_user(request: Request, response: Response, conn=Depends(get_conn)):
        user = service.get_or_create_user(conn, request.cookies.get(COOKIE))
        if request.cookies.get(COOKIE) != user["id"]:
            response.set_cookie(COOKIE, user["id"], max_age=10 * 365 * 86400, samesite="lax",
                                httponly=True)
        return user

    def user_json(user) -> dict:
        return {"rating": rating_json(Rating(user["mu"], user["sigma"])),
                "attempts": user["attempts"], "passes": user["passes"]}

    @app.get("/api/health")
    def health():
        """Deployment status, safe to share: never includes the database URL."""
        info = {
            "database": "postgres" if db.is_postgres(target) else ("none" if config_error else "sqlite"),
            "seed_demo": os.environ.get("SEED_DEMO", "").lower() in ("1", "true", "yes"),
            "ok": False, "positions": None, "error": config_error,
        }
        if config_error:
            return info
        try:
            ensure_ready()
            conn = state["shared"] or db.connect(target, init=False)
            try:
                info["positions"] = conn.execute(
                    "SELECT COUNT(*) AS n FROM positions").fetchone()["n"]
            finally:
                if conn is not state["shared"]:
                    conn.close()
            info["ok"] = True
        except HTTPException as e:
            info["error"] = e.detail
        except Exception as e:
            log.exception("health check failed")
            info["error"] = type(e).__name__
        return info

    @app.get("/api/me")
    def me(user=Depends(current_user)):
        return user_json(user)

    @app.get("/api/stats")
    def stats(conn=Depends(get_conn)):
        n = conn.execute(
            "SELECT COUNT(*) AS positions, COALESCE(SUM(attempts), 0) AS attempts FROM positions"
        ).fetchone()
        return {"positions": n["positions"], "attempts": n["attempts"]}

    @app.get("/api/model")
    def model(conn=Depends(get_conn)):
        g = service.get_gamma(conn)
        n = conn.execute("SELECT n FROM model_params WHERE name='gamma'").fetchone()["n"]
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
