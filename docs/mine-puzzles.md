# Mining real puzzles with GitHub Actions

The **Mine lichess puzzles** workflow turns real lichess games into puzzles
and writes them straight into the app's database. You can do all of this from a
browser, including on a phone or tablet.

It streams one month of the [lichess open database](https://database.lichess.org/)
(public domain, CC0). It keeps games that lichess has already analysed and that
aren't bullet, finds moves that threw away at least 30% win chance, and checks
each one with Stockfish, evaluating every legal move. Only the first part of the
month's file is read, until `limit` puzzles have been added.

## One-time setup: give the workflow the database

1. Copy the database connection string. In Vercel: the project →
   **Storage** → your Neon database → the **.env.local** tab →
   **Show secret**, then copy the value of `DATABASE_URL`. It starts with
   `postgresql://`.
2. In GitHub: the repo → **Settings → Secrets and variables → Actions → New
   repository secret**. Name it `DATABASE_URL` and paste the value.

The secret is only visible to workflow runs. It never appears in logs.

## Running it

GitHub → **Actions** → **Mine lichess puzzles** → **Run workflow**:

| input | default | meaning |
|---|---|---|
| month | 2026-09 | Which monthly file to mine (`YYYY-MM`) |
| limit | 1000 | Stop after adding this many puzzles |
| depth | 16 | Stockfish depth when evaluating every move. Higher is more accurate and slower |
| min_base_time | 180 | Skip faster games (180 s drops bullet) |
| remove_demo | ✓ | Delete the 50 synthetic demo puzzles once 100+ real ones exist |

The run's summary page shows the puzzle counts at the end. New puzzles show up
in the app straight away, with no redeploy needed.

**Speed:** a GitHub runner has 2–4 CPUs. Start with a small limit (e.g. 200)
to see how many puzzles per minute you get. The log prints a progress line
every minute.

**Long runs and resuming:** GitHub stops a job after 6 hours. Everything mined
before that is already saved. Running the workflow again with the **same
month** carries on after the last processed game, without duplicates. Once the
whole month has been processed, a new run for it does nothing, so pick a
different month.

## From your own machine instead

The same thing works locally, and is faster on a big machine:

```bash
export DATABASE_URL='postgresql://…'   # same value as the secret
python -m dontblunder ingest \
  https://database.lichess.org/standard/lichess_db_standard_rated_2026-09.pgn.zst \
  --source lichess --require-evals --min-base-time 180 --min-clock 10 --limit 20000
python -m dontblunder stats
python -m dontblunder delete-source demo --yes
```
