# Don't Blunder??

A chess trainer built from **real players' blunders**. Every position in the
database is one where the person to move, in an actual game, played a move that
threw the game away. Your job is simple: *don't*.

Positions and players are both rated with **TrueSkill**, so every attempt is a
little 1v1 game between you and the position.

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev,lichess-db]'

# Option A: load the bundled (synthetic) demo puzzles, no engine needed
python -m dontblunder load-json

# Option B: build puzzles from real games (needs Stockfish on PATH or $STOCKFISH_PATH)
python -m dontblunder lichess <username> --max 300
python -m dontblunder chesscom <username> --months 2
python -m dontblunder ingest lichess_db_standard_rated_2025-09.pgn.zst \
    --source lichess --require-evals --min-base-time 180 --min-clock 10 --limit 20000

python -m dontblunder serve        # http://127.0.0.1:8000
pytest                             # TEST_DATABASE_URL=postgresql://... also tests Postgres
```

By default everything uses a local SQLite file. Set `DATABASE_URL` (or pass
`--db`) to a `postgres://` URL to use Postgres instead, as on Vercel: see
[docs/deploy-vercel.md](docs/deploy-vercel.md). To fill the hosted database
with real puzzles from a browser, run the **Mine lichess puzzles** GitHub
Action: see [docs/mine-puzzles.md](docs/mine-puzzles.md). `ingest` also accepts
URLs, streaming e.g. a lichess monthly dump without saving it to disk.

The site has an entry page at `/`, the rated trainer at `/play` and Puzzle Storm
at `/storm`.

* **Rated play** (`/play`): one position at a time on a clock: varied (5–45 s,
  the default, and what teaches the time model most), fixed (10/15/30 s), or
  adaptive (each clock set so your predicted pass chance is ~60%). All are rated:
  ratings are defined at a 15 s reference clock, and the model accounts for the
  time you had.
* **Puzzle Storm** (`/storm`): 3 minutes, positions getting harder with each
  solve, −10 s per mistake and +5 s per 5 in a row. Only positions with few
  safe moves are used. The server keeps the clock. Unrated, with personal bests;
  positions seen in a storm are kept out of rated play.

Signed-in players appear on the leaderboards (`/leaderboard`: rating, and Storm
all time / this week / today) and get a public profile (`/player/<id>`), unless
they opt out in Settings. Guests never appear in public. Public names avoid
real names: a chosen display name, else a Lichess/Chess.com username, else
"First L." from Google. `/profile` is your own fuller view (rating chart, results
by clock, recent puzzles) and `/settings` holds pieces, sound and account options.

Admins (listed in the `ADMINS` environment variable) get `/admin`: puzzle counts
and a puzzle browser with each puzzle's rating chart and what players played,
taking bad puzzles out of play, player search with fair-play signals and
blocking, the import queue and mining progress, and an audit log. See
[docs/admin.md](docs/admin.md).

Every page's footer has **Suggestions** (stored for admins to read) and, once
`DONATE_URL` is set, **Donate**. For what protects the site, see
[docs/security.md](docs/security.md).

Players can play as
guests or sign in with Lichess (always on), Google (on when configured) or,
in the iOS app, Apple: see [docs/sign-in.md](docs/sign-in.md). Signed-in players can import
their Lichess or Chess.com games at `/import` and then practise on just those:
see [docs/import-games.md](docs/import-games.md).

The bundled `dontblunder/demo_puzzles.json` comes from weak Stockfish self-play
(`python -m dontblunder demo`). It's only there so you can try the app without
downloading anything. Real puzzles should come from human games.

## How it works

### 1. Mining blunders

`dontblunder/ingest.py` walks the mainline of each game:

1. **Get an eval for every position.** Lichess games often have
   `[%eval …]` comments (about 6% of the monthly database dumps are analysed,
   and `--require-evals` skips the rest without parsing them). Games with no
   evals, e.g. from chess.com, get a quick shallow Stockfish pass (`--scan-depth`).
2. **Flag candidates.** A move is a candidate when it costs the mover at least
   30 percentage points of win probability, and the mover wasn't already lost
   (at least 25% before the move).
3. **Analyse every legal move** of each candidate position at `--depth` with
   Stockfish MultiPV, and keep the position only if the played move is *still*
   a blunder at that depth. All move evals are stored in `position_moves`.

Positions are de-duplicated by FEN (without move counters). Common
opening-trap blunders get an `occurrences` count instead of a duplicate row.
Optional filters: `--min-elo/--max-elo`, `--min-base-time` (e.g. 180 drops
bullet), and `--min-clock` to skip blunders made in time scrambles (uses `%clk`).
The header filters run on the raw text before a game is parsed.

**Running it on a full monthly dump.** `ingest` runs `--workers` Stockfish
processes in parallel (default: CPUs − 1, one thread each), streaming the
compressed file without loading it into memory. Puzzles are stored in game
order, together with a checkpoint in `ingest_runs`. If a run is interrupted
(Ctrl-C, a crash, a reboot), the same command resumes after the last stored
game without double-counting, and a finished file is skipped. Progress lines
show games/s, puzzles/min and an ETA for `--limit`. As a rough guide, 4 workers
at depth 12 produced about 80 puzzles a minute on this sandbox's synthetic
games. Real throughput depends on `--depth` and the number of legal moves.

### 2. What counts as "correct"

Each move's eval is converted to **win probability** for the mover, using the
same curve lichess uses (`grading.py`). A move's *loss* is the win% it gives up
compared to the best move:

| loss vs best | class      | puzzle outcome            |
|--------------|------------|---------------------------|
| < 2          | best       | **pass** (you win)        |
| < 10         | good       | **pass**                  |
| 10–20        | inaccuracy | **partial** (TrueSkill draw) |
| 20–30        | mistake    | **fail** (puzzle wins)    |
| ≥ 30         | blunder    | **fail**                  |

Why win% rather than a raw centipawn threshold: a fixed cp threshold behaves
badly at the extremes. Going from +12 to +9 is a 300cp "loss" that changes
nothing, while +0.5 → −0.5 is only 100cp and really matters. Win% handles both.

TrueSkill draws give a natural place for partial credit. An inaccuracy
nudges both ratings towards each other, instead of being forced into pass or fail.
Thresholds are configurable in `grading.Thresholds`.

### 3. Ratings: TrueSkill

`trueskill.py` is a small, dependency-free implementation of the two-player
TrueSkill update with draws. It's checked against the reference package's
published numbers, and is easy to port to mobile later.

* New users **and** new positions start at μ=25, σ=8.33. The large σ means
  early results move them quickly. A single strong newcomer can't skew a
  well-established position much, because the position's σ will have shrunk.
* τ (dynamics) keeps σ from collapsing to zero, so ratings can still drift as
  the player pool changes.
* Ratings are shown on an Elo-like scale (`1500 + 48·(μ−25)`; one β ≈ 76%
  expected score ≈ 200 Elo). A `?` marks provisional ratings (σ > 4).
* **Matchmaking** (`service.pick_puzzle`): the clock is decided first, then each
  candidate's predicted pass chance is computed *at that clock*, with the time
  model included. 80% of picks favour a predicted pass chance of ~60%
  (motivating, and still informative). 20% are made for information: weighted by
  the expected shrinkage of the player's and the puzzle's σ²
  (`timemodel.expected_information`), among fair matches (35–85%). How each
  puzzle was picked is recorded. In simulation, plain matching already spends
  over half of the attempts on fresh puzzles, so exploring changed little; the
  admin Model page shows whether it pays off with real players.
* **Calibration** (Admin → Model): every rated attempt's prediction is
  recomputed from the ratings stored before its outcome, giving a reliability
  diagram, calibration error (ECE), Brier score and log loss, by clock and by how
  the puzzle was picked.
* Only your first attempt at a position is rated.

### 4. Thinking time is part of the model

Time pressure changes difficulty, so it's built into the TrueSkill model
(`timemodel.py`) instead of fixing one clock for everybody:

```
user performance   = s_u + x·γ + noise,    x = log2(t / 15s)
puzzle performance = d_q + noise
```

* Ratings are defined at the reference time of **15s**. γ is the skill gained per
  *doubling* of thinking time. It is learned online from every attempt and
  shown in the footer in rating points.
* The clock time is known, so x is just a number. γ behaves like a
  noise-free member of the user's team with weight x. The update is still the
  exact two-team TrueSkill update (`trueskill.rate_two_teams`). At x = 0 it
  reduces to plain 1v1 TrueSkill.
* Each rated puzzle gets a **random clock**, log-uniform between 5s and 45s.
  The variation is what makes γ learnable. Running out of time is a fail, and
  so is a good move made after the clock ran out.
* **Which time is scored:** a *pass* is scored at the time you actually used,
  floored at 3s so lucky snap moves don't get huge credit. If you solved it in
  4s, you would have solved it with 4s on the clock. *Partial credit and fails*
  are scored at the full time available: you had it, and moving early doesn't
  excuse a bad move.
* Each puzzle is served with a server-side ticket recording its clock. The
  client reports time used, but the server never accepts more than it saw
  itself, plus 2s of grace for network latency.
* Tests include a simulation that recovers a known γ from synthetic users and
  puzzles. It comes out about 5–10% high, typical of online (one-pass) updates.

Natural next steps: a per-user γ_u ("fast vs deep thinkers") and a per-puzzle
γ_q (hanging-piece positions don't benefit from time; deep calculation does).
Each is just another weighted team member. The adaptive clock already chooses
each puzzle's time from `timemodel.pass_probability`. Storm could become rated
too, since ratings are pinned to the 15s reference; it's unrated for now, as on
lichess, because pressure rises within a run.

## Layout

```
dontblunder/
  trueskill.py   TrueSkill two-team update (weighted members) with draws
  timemodel.py   thinking time in the model: γ per doubling of time, clocks
  grading.py     win% curve, move classification, outcome
  engine.py      Stockfish wrapper: evaluate every legal move
  ingest.py      PGN streaming → blunder candidates → verified puzzles
  fetch.py       lichess / chess.com public API downloads
  imports.py     players' game imports: queue, background worker, "your games"
  storm.py       Puzzle Storm runs: ramping difficulty, server-side clock
  profiles.py    public names, leaderboards, profile pages, settings
  admin.py       the admin area: puzzles, players, imports, suggestions, audit log
  security.py    security headers + CSP, same-origin POST check, rate limits
  feedback.py    suggestions from the footer link
  service.py     puzzle selection + attempt scoring
  db.py          SQLite schema
  app.py         FastAPI JSON API
  static/        dependency-free frontend (board.js renders + drags pieces)
tests/
```

API: `GET /api/puzzle/next[?pool=mine]` (gives `ticket` and `time_limit`),
`POST /api/puzzle/{id}/attempt {"ticket": …, "uci": "e2e4" | null, "time_used": 7.2}`,
`GET /api/me`, `GET /api/stats`, `GET /api/model` (current γ),
`GET|POST /api/imports`, `GET /api/storm`, `POST /api/storm/start`,
`POST /api/storm/{run}/move {"position_id": …, "uci": …}`, `POST /api/storm/{run}/end`.
`/api/puzzle/next` also takes `clock=varied|adaptive|10|15|30`.
`GET /api/leaderboard?board=rating|storm&period=all|week|day`, `GET /api/profile`,
`GET /api/players/{public_id}`, `POST /api/settings {"leaderboard": …, "display_name": …}`. The legal-move list is sent with each puzzle,
but the evaluations are only revealed after you've answered.

## Ideas / next steps

* **Seed position ratings from the blunderer's Elo.** A 1400 blitz player who
  blundered says something about the position's difficulty. It's a biased
  signal, though: in a game nobody warns you, and in a puzzle we do. A weak prior
  (e.g. μ₀ from the mover's rating, larger σ) would probably converge faster
  than a flat 25.
* **"Was there a blunder?" mode.** Mix in positions where the played move was
  fine, so users can't assume danger every time. That's closer to what happens
  in a real game.
* **Outcome-based pass criterion.** As an alternative to a fixed win% band, pass
  any move that keeps the same game-theoretic class (winning stays winning,
  drawn stays drawn). That's especially useful in endgames with tablebases.
* **Accounts and sync** (currently an anonymous cookie), leaderboards based
  on the conservative μ−3σ, and spaced repetition of failed positions.
* **Scale:** move SQLite → Postgres and run ingestion as a batch job (a
  month of lichess has a lot of analysed games).
* **Mobile:** the API is already JSON. The board is plain JS and can be wrapped,
  or rebuilt natively.

## Licensing note

This repo is Apache-2.0. It uses `python-chess` (GPL-3.0) on the server side
and calls Stockfish (GPL-3.0) as a separate process. That's fine for a hosted
web app, but think about it before distributing binaries (e.g. a bundled
mobile engine). The frontend has no third-party dependencies.

What's changed: see the [changelog](dontblunder/CHANGELOG.md) (also at `/changelog` on the site). How versions work and how to release: [docs/releasing.md](docs/releasing.md).
