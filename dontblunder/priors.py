"""Puzzle priors from puzzle features (empirical Bayes).

Most puzzles are never played, or only once or twice, so they sit at the same
flat prior (rating 1500 ± ~420). But what makes a puzzle hard is partly
visible before anyone plays it: how many of the legal moves are safe, how
strong the player who blundered was, whether other players blundered in the
same position, ... This module learns that from the puzzles that *have* been
played, and gives every puzzle a prior from its features:

    puzzle rating ~ Normal(w · features(puzzle), tau²)

``w`` and ``tau`` (the spread the features don't explain) are fitted by
maximum likelihood on every rated attempt, with the same pass / partial / fail
model the ratings use (TrueSkill with the clock term, timemodel), the player's
rating and gamma as they were before each attempt. Every attempt counts, even
on a puzzle played once: no puzzle needs many attempts for the fit to use it.

``evaluate`` checks it honestly before it's switched on: it fits on 4/5 of the
puzzles and predicts the *first* attempt at each puzzle in the other 1/5 (a
fresh puzzle, the case that matters), comparing the flat prior and this one.

Pure Python (no numpy): a few thousand attempts and a dozen features fit in
seconds. Run daily by the "Fit puzzle priors" workflow (python -m dontblunder
priors); admins switch it on from the admin page once the comparison is good.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import dataclass

from . import timemodel, trueskill
from .db import Connection
from .grading import DEFAULT_THRESHOLDS
from .trueskill import Rating

ENABLED_MARKER = "feature_priors"  # model_params row: n = 1 when switched on
MAX_ATTEMPTS = 60_000  # the most recent rated attempts used in a fit
RIDGE = 1.0  # L2 penalty on the feature weights (not the intercept), in μ units
RATE_K = 5.0  # pseudo-games shrinking a position's blunder rate to the average
FOLDS = 5
MIN_ATTEMPTS = 200  # fewer rated attempts than this: don't fit (report only)
TAU_RANGE = (0.5, trueskill.SIGMA * 1.5)  # μ units

PASS_LOSS = DEFAULT_THRESHOLDS.inaccuracy  # a move passes if it loses less than this (win %)

FEATURES = [
    # name, description (for the admin page)
    ("safe_share", "share of legal moves that are safe (logit)"),
    ("legal_moves", "number of legal moves (log)"),
    ("forcing_safe", "share of the safe moves that are captures or checks"),
    ("mover_elo", "rating of the player who blundered (per 400)"),
    ("no_mover_elo", "that rating is unknown"),
    ("blunder_loss", "win chance the blunder threw away (per 100%)"),
    ("best_win", "win chance with the best move (per 100%)"),
    ("pieces", "pieces on the board (per 32)"),
    ("repeat_blunders", "other games that blundered here (log 1+n)"),
    ("repeat_elo", "average rating of those other blunderers (per 400; 0 if none)"),
    ("blunder_rate", "how often games reaching it blundered there (logit vs average, shrunk)"),
]


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


@dataclass
class Model:
    weights: list[float]  # intercept first, then one per FEATURES entry
    tau: float  # μ units
    rate_mean: float  # average blunder rate used for the blunder_rate feature

    def mean(self, x: list[float]) -> float:
        return self.weights[0] + sum(w * v for w, v in zip(self.weights[1:], x))

    def prior(self, x: list[float]) -> Rating:
        return Rating(self.mean(x), self.tau)

    def to_json(self) -> dict:
        return {"weights": self.weights, "tau": self.tau, "rate_mean": self.rate_mean}

    @classmethod
    def from_json(cls, d: dict) -> "Model":
        return cls(list(d["weights"]), d["tau"], d["rate_mean"])


# --- Features ------------------------------------------------------------------

def feature_rows(conn: Connection, ids: list[int] | None = None) -> dict[int, dict]:
    """Every (or the given) position's raw columns for features(), with its move
    counts from position_moves aggregated in the database."""
    where = ""
    # The LIKE patterns are parameters: a literal % would clash with psycopg's.
    params: tuple = (PASS_LOSS, "%x%", "%+%", "%#%")
    if ids is not None:
        if not ids:
            return {}
        where = f"WHERE p.id IN ({','.join('?' * len(ids))})"
        params += tuple(ids)
    rows = conn.execute(
        f"""SELECT p.id, p.fen, p.n_legal, p.n_ok, p.mover_elo, p.blunder_loss, p.best_win,
                   p.occurrences, p.seen_games, p.seen_blunders, p.blunder_elo_sum, p.blunder_elo_n,
                   p.attempts, COALESCE(m.forcing, 0) AS forcing_safe
            FROM positions p LEFT JOIN (
                SELECT position_id, SUM(CASE WHEN loss < ? AND (san LIKE ? OR san LIKE ? OR san LIKE ?)
                                    THEN 1 ELSE 0 END) AS forcing
                FROM position_moves GROUP BY position_id) m ON m.position_id = p.id
            {where}""", params).fetchall()
    return {r["id"]: r for r in rows}


def average_rate(rows) -> float:
    """Blunder rate among *other* games reaching a puzzle (the one that made it a
    puzzle is left out: it's there because it blundered)."""
    games = sum(max(r["seen_games"] - 1, 0) for r in rows if r["seen_games"] >= 1)
    blunders = sum(max(r["seen_blunders"] - 1, 0) for r in rows if r["seen_games"] >= 1)
    return min(max((blunders + 1) / (games + 10), 0.01), 0.99)


def features(r: dict, rate_mean: float) -> list[float]:
    n_legal, n_ok = r["n_legal"] or 1, r["n_ok"] or 0
    elo = r["mover_elo"]
    repeats = max((r["occurrences"] or 1) - 1, 0)
    others = max((r["seen_games"] or 0) - 1, 0)
    other_blunders = max((r["seen_blunders"] or 0) - 1, 0)
    rate = (other_blunders + RATE_K * rate_mean) / (others + RATE_K)
    pieces = sum(ch.isalpha() for ch in r["fen"].split(" ")[0])
    return [
        _logit((n_ok + 0.5) / (n_legal + 1)),
        math.log(n_legal),
        (r["forcing_safe"] or 0) / n_ok if n_ok else 0.0,
        (elo - 1500) / 400 if elo else 0.0,
        0.0 if elo else 1.0,
        (r["blunder_loss"] or 0) / 100,
        (r["best_win"] or 0) / 100,
        pieces / 32,
        math.log1p(repeats),
        ((r["blunder_elo_sum"] / r["blunder_elo_n"]) - 1500) / 400 if r["blunder_elo_n"] else 0.0,
        _logit(rate) - _logit(rate_mean),
    ]


# --- The likelihood ------------------------------------------------------------

@dataclass
class Obs:
    position_id: int
    outcome: str  # pass / partial / fail
    a: float  # user.mu + x·gamma.mu: the player's side of the comparison
    s2: float  # 2β² + user.σ² + x²·gamma.σ²: variance apart from the puzzle's
    first: bool  # the first rated attempt at this puzzle


def observations(conn: Connection, limit: int = MAX_ATTEMPTS) -> list[Obs]:
    rows = conn.execute(
        """SELECT id, position_id, outcome, time_limit, user_mu_before, user_sigma_before,
                  gamma_mu_before, gamma_sigma_before
           FROM attempts WHERE rated = 1 AND outcome IN ('pass', 'partial', 'fail')
           ORDER BY id DESC LIMIT ?""", (limit,)).fetchall()
    firsts = {r["first"] for r in conn.execute(
        """SELECT MIN(id) AS first FROM attempts WHERE rated = 1 AND outcome IN ('pass', 'partial', 'fail')
           GROUP BY position_id""")}
    out = []
    for r in reversed(rows):
        g = (Rating(r["gamma_mu_before"], r["gamma_sigma_before"]) if r["gamma_mu_before"] is not None
             else timemodel.GAMMA_PRIOR)
        x = timemodel.time_weight(r["time_limit"]) if r["time_limit"] and r["gamma_mu_before"] is not None else 0.0
        out.append(Obs(
            r["position_id"], r["outcome"], r["user_mu_before"] + x * g.mu,
            2 * trueskill.BETA**2 + r["user_sigma_before"]**2 + x * x * g.sigma**2,
            r["id"] in firsts))
    return out


def _log_p(o: Obs, mean: float, var: float) -> float:
    """log P(outcome) when the puzzle's rating is Normal(mean, var)."""
    c = math.sqrt(o.s2 + var)
    t, eps = (o.a - mean) / c, trueskill.draw_margin() / c
    if o.outcome == "pass":
        p = trueskill._cdf(t - eps)
    elif o.outcome == "fail":
        p = trueskill._cdf(-t - eps)
    else:
        p = 1.0 - trueskill._cdf(t - eps) - trueskill._cdf(-t - eps)
    return math.log(max(p, 1e-12))


def _derivs(o: Obs, mean: float, var: float) -> tuple[float, float, float]:
    """(log p, d/dmean, d²/dmean²), the second by a central difference."""
    h = 1e-3
    lp, lp_up, lp_down = _log_p(o, mean, var), _log_p(o, mean + h, var), _log_p(o, mean - h, var)
    return lp, (lp_up - lp_down) / (2 * h), (lp_up - 2 * lp + lp_down) / (h * h)


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Solve a·x = b (Gaussian elimination with partial pivoting)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[piv] = m[piv], m[col]
        if abs(m[col][col]) < 1e-12:
            continue
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                if f:
                    for k in range(col, n + 1):
                        m[r][k] -= f * m[col][k]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


def _fit_weights(obs: list[Obs], xs: dict[int, list[float]], tau: float,
                 start: list[float] | None = None, iters: int = 25) -> tuple[list[float], float, list[list[float]]]:
    """Newton's method for the weights at a fixed tau (the log-likelihood is
    concave in them). Returns (weights, penalised log-likelihood, Hessian)."""
    k = len(next(iter(xs.values()))) + 1
    w = list(start) if start else [trueskill.MU] + [0.0] * (k - 1)
    var = tau * tau
    hess: list[list[float]] = []
    total = -math.inf
    for _ in range(iters):
        grad = [0.0] * k
        hess = [[0.0] * k for _ in range(k)]
        total = 0.0
        for o in obs:
            x = [1.0] + xs[o.position_id]
            mean = sum(wi * xi for wi, xi in zip(w, x))
            lp, d1, d2 = _derivs(o, mean, var)
            total += lp
            for i in range(k):
                grad[i] += d1 * x[i]
                xi = d2 * x[i]
                row = hess[i]
                for j in range(i + 1):
                    row[j] += xi * x[j]
        for i in range(k):
            for j in range(i):
                hess[j][i] = hess[i][j]
        for i in range(1, k):  # ridge on the features, not the intercept
            grad[i] -= RIDGE * w[i]
            hess[i][i] -= RIDGE
            total -= 0.5 * RIDGE * w[i] ** 2
        step = _solve([[-v for v in row] for row in hess], grad)
        biggest = max(abs(si) for si in step)
        if biggest > 5.0:  # damp early steps from a poor start
            step = [si * 5.0 / biggest for si in step]
        w = [wi + si for wi, si in zip(w, step)]
        if max(abs(s) for s in step) < 1e-6:
            break
    return w, total, hess


def fit(obs: list[Obs], xs: dict[int, list[float]], rate_mean: float) -> tuple[Model, list[list[float]]]:
    """Weights by Newton's method, tau by golden-section search on the likelihood."""
    lo, hi = math.log(TAU_RANGE[0]), math.log(TAU_RANGE[1])
    golden = (math.sqrt(5) - 1) / 2
    cache: dict[float, tuple] = {}
    start: list[float] | None = None

    def at(log_tau: float):
        nonlocal start
        if log_tau not in cache:
            cache[log_tau] = _fit_weights(obs, xs, math.exp(log_tau), start, iters=8)
            start = cache[log_tau][0]
        return cache[log_tau][1]

    a, b = hi - golden * (hi - lo), lo + golden * (hi - lo)
    for _ in range(14):
        if at(a) > at(b):
            hi, b = b, a
            a = hi - golden * (hi - lo)
        else:
            lo, a = a, b
            b = lo + golden * (hi - lo)
    tau = math.exp((lo + hi) / 2)
    w, _, hess = _fit_weights(obs, xs, tau, start)
    return Model(w, tau, rate_mean), hess


# --- Evaluation and the report ---------------------------------------------------

def _p_pass(o: Obs, r: Rating) -> float:
    c = math.sqrt(o.s2 + r.sigma**2)
    return trueskill._cdf((o.a - r.mu - trueskill.draw_margin()) / c)


def _scores(pairs: list[tuple[Obs, Rating]]) -> dict:
    """Log-loss (pass / partial / fail), Brier score and calibration of P(pass)."""
    if not pairs:
        return {"n": 0}
    ll = -sum(_log_p(o, r.mu, r.sigma**2) for o, r in pairs) / len(pairs)
    brier = sum((_p_pass(o, r) - (o.outcome == "pass")) ** 2 for o, r in pairs) / len(pairs)
    bins = []
    for b in range(5):
        lo, hi = b / 5, (b + 1) / 5
        pts = [(o, r) for o, r in pairs if lo <= _p_pass(o, r) < hi or (b == 4 and _p_pass(o, r) == 1)]
        if pts:
            bins.append({"from": lo, "to": hi, "n": len(pts),
                         "predicted": round(sum(_p_pass(o, r) for o, r in pts) / len(pts), 3),
                         "observed": round(sum(o.outcome == "pass" for o, _ in pts) / len(pts), 3)})
    return {"n": len(pairs), "log_loss": round(ll, 4), "brier": round(brier, 4), "bins": bins}


def evaluate(obs: list[Obs], xs: dict[int, list[float]], rate_mean: float, tau: float,
             seed: int = 0) -> dict:
    """Cross-validated by puzzle: predict each fold's first attempts from a fit to
    the other folds, against the flat prior (1500 ± ~420) every puzzle starts from
    without this."""
    puzzles = sorted({o.position_id for o in obs})
    rng = random.Random(seed)
    rng.shuffle(puzzles)
    fold_of = {p: i % FOLDS for i, p in enumerate(puzzles)}
    flat, feat = [], []
    for f in range(FOLDS):
        train = [o for o in obs if fold_of[o.position_id] != f]
        test = [o for o in obs if fold_of[o.position_id] == f and o.first]
        if not train or not test:
            continue
        w, _, _ = _fit_weights(train, xs, tau, iters=12)
        m = Model(w, tau, rate_mean)
        for o in test:
            feat.append((o, m.prior(xs[o.position_id])))
            flat.append((o, Rating(trueskill.MU, trueskill.SIGMA)))
    out = {"flat": _scores(flat), "features": _scores(feat)}
    if flat:
        out["log_loss_gain"] = round(out["flat"]["log_loss"] - out["features"]["log_loss"], 4)
    return out


def _elo(mu_units: float) -> float:
    return mu_units * trueskill.ELO_PER_MU


def run(conn: Connection, now: float | None = None) -> dict:
    """Fit, evaluate and store a report (prior_fits). Doesn't change any puzzle."""
    started = time.monotonic()
    rows = feature_rows(conn)
    rate_mean = average_rate(rows.values())
    obs = [o for o in observations(conn) if o.position_id in rows]
    report: dict = {
        "created_at": now or time.time(),
        "attempts": len(obs),
        "puzzles_played": len({o.position_id for o in obs}),
        "puzzles": len(rows),
        "tracked": sum(1 for r in rows.values() if r["seen_games"] > 1),
        "repeat_blunders": sum(1 for r in rows.values() if (r["occurrences"] or 1) > 1),
        "rate_mean": round(rate_mean, 4),
        "flat_sigma_elo": round(_elo(trueskill.SIGMA)),
    }
    if len(obs) < MIN_ATTEMPTS:
        report["error"] = f"Too few rated attempts to fit ({len(obs)}; need {MIN_ATTEMPTS})."
        _store(conn, report)
        return report
    xs = {pid: features(r, rate_mean) for pid, r in rows.items()}
    model, hess = fit(obs, xs, rate_mean)
    # Standard errors from the inverse (negative) Hessian, column by column.
    k = len(model.weights)
    neg = [[-v for v in row] for row in hess]
    ses = []
    for i in range(k):
        col = _solve(neg, [1.0 if j == i else 0.0 for j in range(k)])
        ses.append(math.sqrt(max(col[i], 0.0)))
    means = [model.mean(x) for x in xs.values()]
    avg = sum(means) / len(means)
    spread = math.sqrt(sum((m - avg) ** 2 for m in means) / len(means))
    report.update({
        "model": model.to_json(),
        "tau_elo": round(_elo(model.tau)),
        "spread_elo": round(_elo(spread)),  # how much the priors differ between puzzles
        "explained": round(spread**2 / (spread**2 + model.tau**2), 3),
        "intercept_elo": round(trueskill.to_elo(model.weights[0])),
        "weights": [{"name": name, "desc": desc, "elo": round(_elo(w), 1), "se_elo": round(_elo(se), 1)}
                    for (name, desc), w, se in zip(FEATURES, model.weights[1:], ses[1:])],
        "evaluation": evaluate(obs, xs, rate_mean, model.tau),
        "seconds": round(time.monotonic() - started, 1),
    })
    _store(conn, report)
    return report


def _store(conn: Connection, report: dict) -> None:
    conn.execute("INSERT INTO prior_fits (report) VALUES (?)", (json.dumps(report),))
    conn.execute("DELETE FROM prior_fits WHERE id NOT IN (SELECT id FROM prior_fits ORDER BY id DESC LIMIT 30)")
    conn.commit()


def latest(conn: Connection) -> dict | None:
    row = conn.execute("SELECT report FROM prior_fits ORDER BY id DESC LIMIT 1").fetchone()
    return json.loads(row["report"]) if row else None


# --- Switching it on ----------------------------------------------------------------

def enabled(conn: Connection) -> bool:
    row = conn.execute("SELECT n FROM model_params WHERE name = ?", (ENABLED_MARKER,)).fetchone()
    return bool(row and row["n"])


def set_enabled(conn: Connection, on: bool) -> None:
    conn.execute("INSERT INTO model_params (name, mu, sigma, n) VALUES (?, 0, 0, 0) ON CONFLICT (name) DO NOTHING",
                 (ENABLED_MARKER,))
    conn.execute("UPDATE model_params SET n = ? WHERE name = ?", (int(on), ENABLED_MARKER))
    conn.commit()


def apply(conn: Connection, model: Model, batch: int = 2000) -> dict:
    """Store every puzzle's prior, and start the unplayed ones from it. Played
    puzzles keep the ratings their attempts gave them; a rerate (admin page)
    replays those from their priors too."""
    rows = feature_rows(conn)
    priors, fresh = [], []
    for pid, r in rows.items():
        p = model.prior(features(r, model.rate_mean))
        priors.append((p.mu, p.sigma, pid))
        if not r["attempts"]:
            fresh.append((p.mu, p.sigma, pid))
    for i in range(0, len(priors), batch):
        conn.executemany("UPDATE positions SET prior_mu = ?, prior_sigma = ? WHERE id = ?", priors[i:i + batch])
        conn.commit()
    for i in range(0, len(fresh), batch):
        # attempts = 0 again here: a puzzle played since we read it keeps its rating.
        conn.executemany("UPDATE positions SET mu = ?, sigma = ? WHERE id = ? AND attempts = 0", fresh[i:i + batch])
        conn.commit()
    return {"priors": len(priors), "unplayed_updated": len(fresh)}


def clear(conn: Connection) -> dict:
    """Switch back to the flat prior: unplayed puzzles return to it."""
    n = conn.execute("SELECT COUNT(*) AS n FROM positions WHERE prior_mu IS NOT NULL").fetchone()["n"]
    conn.execute("UPDATE positions SET mu = ?, sigma = ? WHERE attempts = 0 AND prior_mu IS NOT NULL",
                 (trueskill.MU, trueskill.SIGMA))
    conn.execute("UPDATE positions SET prior_mu = NULL, prior_sigma = NULL WHERE prior_mu IS NOT NULL")
    conn.commit()
    return {"cleared": n}


def daily(conn: Connection, log=print) -> dict:
    """The scheduled job: fit and report; then, if switched on, apply (else, if
    priors were applied before, clear them)."""
    report = run(conn)
    log(json.dumps({k: v for k, v in report.items() if k not in ("weights", "evaluation", "model")}))
    if "evaluation" in report:
        ev = report["evaluation"]
        log(f"first attempts: flat log-loss {ev['flat'].get('log_loss')}, "
            f"features {ev['features'].get('log_loss')} (n={ev['flat'].get('n')})")
    if enabled(conn) and "model" in report:
        out = apply(conn, Model.from_json(report["model"]))
    elif not enabled(conn):
        out = clear(conn)
    else:
        out = {"applied": False}
    log(json.dumps(out))
    return {"report": report, **out}
