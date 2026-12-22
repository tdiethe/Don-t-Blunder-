# Mining real puzzles in the background

The **Mine lichess puzzles** GitHub Action turns real lichess games into
puzzles, a little at a time, and writes them straight into the app's database.
The app keeps working the whole time. New puzzles are playable as soon as
they're committed (every couple of seconds), with no redeploy.

**How it runs:** **by hand**, from the Actions tab (it ran daily at 04:17 UTC
until November 2026, when the database had plenty of puzzles; restore the
`schedule:` trigger in `.github/workflows/mine-puzzles.yml` to bring that back).
Each run continues where the previous one stopped:

- It works through the newest published month of the
  [lichess open database](https://database.lichess.org/) (public domain, CC0),
  streaming it without downloading the whole file.
- It keeps games lichess has already analysed (`%eval`), skipping bullet and
  time-scramble blunders.
- It finds moves that threw away at least 30% win chance.
- It checks each one with Stockfish, evaluating every legal move at depth 12.
  Depth 12 gives the same pass/partial/fail as depth 16 for 98.7% of moves in
  testing, and is about 16× faster.
- When a month is finished, it moves on to the previous one.
- The top few moves are then re-searched one at a time, deeper (depth 16),
  on a clean engine. Every move is graded against the best one, so a single
  overrated line at depth 12 used to turn safe moves into "mistakes".
- If lichess's server drops the download part-way (it happens on long
  streams), it reconnects and carries on from the last checkpoint.

The demo puzzles are removed automatically once there are 100+ real ones.

**Cost:** the repo is private, so Actions minutes count against your allowance
(2,000 min/month on GitHub's free plan). A run uses about its time budget plus a
few minutes of set-up (a daily 25-minute run would be about 800 min/month). To
mine more at once, use a bigger time budget or bulk mode (below), mine from your
own machine, or make the repo public: public repos get free Actions minutes and
faster runners.

**Rate and storage:** about 120 puzzles a minute per job, and about 4 KB per
puzzle in Postgres. Neon's free plan (0.5 GB) holds roughly 100,000 puzzles
plus everything else. The admin overview shows the database size.

**Re-verifying older puzzles:** puzzles mined before that verification step
are re-checked a few minutes at a time at the start of each run (the `recheck`
input, default 10 minutes), most-played first. A re-check rewrites the moves'
grades, takes out of play any puzzle whose game move turns out not to be a
blunder (it shows in the admin log), regrades past attempts, and then
recomputes all ratings. To clear the backlog faster, run the workflow with a
bigger `recheck` budget: each CPU re-checks roughly 40 puzzles a minute.

## One-time setup: give the workflow the database

Vercel hides the values of integration-managed variables, so take the
connection string from Neon:

1. Vercel → your project → **Storage** → your database → **Open in Neon**.
2. In the Neon console, click **Connect**, turn on **Show password**, and copy
   the `postgresql://…` connection string. Pooled (`-pooler` in the host) or
   direct both work.
   * If Neon won't show the password, create a separate role instead: **Roles →
     New role** (e.g. `miner`). It shows the password once. Grant it access in
     the **SQL Editor**:
     `GRANT ALL ON ALL TABLES IN SCHEMA public TO miner; GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO miner;`
     Then pick that role in **Connect**. Don't reset the main role's password:
     that would break the live site until Vercel's copy is updated.
3. GitHub → repo → **Settings → Secrets and variables → Actions → New
   repository secret** named `DATABASE_URL`, with that value. Only workflow runs
   can read it, and it never appears in logs.

## Running it on demand

GitHub → **Actions** → **Mine lichess puzzles** → **Run workflow**:

| input | default | meaning |
|---|---|---|
| minutes | 25 | Time budget. Each run stops starting new games after this |
| depth | 12 | Stockfish depth for every-move analysis |
| months | (newest unfinished) | e.g. `2026-09 2026-08` to mine specific months |
| parallel | 1 | Bulk mode: mine this many months at once (up to 4), one job each. Uses minutes × parallel Actions minutes |
| remove_demo | ✓ | Delete the 50 synthetic demo puzzles once 100+ real ones exist |

For example, to add about 60,000 puzzles in one go: minutes `240`, parallel
`2` (≈ 480 Actions minutes).

The run's summary page shows puzzle counts. The log prints a progress line
every minute (games/s, puzzles/min).

## From your own machine

Faster on a big machine, and it uses the same checkpoints as the scheduled runs:

```bash
export DATABASE_URL='postgresql://…'   # same value as the secret
python -m dontblunder mine-lichess --minutes 120
python -m dontblunder stats
```
