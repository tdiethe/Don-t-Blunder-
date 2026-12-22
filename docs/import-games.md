# Importing players' games

Signed-in players can import their recent Lichess or Chess.com games at
`/import`. The blunders in those games become puzzles: they join the shared pool,
and they're linked to the player, so the puzzle page offers **Puzzles from:
Your games** once there are any.

## How it works

1. The site checks the request and queues it in the `imports` table. It needs a
   signed-in player, a valid username, 25/50/100/200 games and consent to
   sharing. Each player can have one import in progress and 3 per day.
2. A background job analyses queued imports with Stockfish
   (`python -m dontblunder process-imports`). The site can't do this itself:
   Vercel has no Stockfish and short request time limits. The job:
   * downloads the games from Lichess's or Chess.com's public API;
   * scans every position at depth 10 (players' games rarely have evaluations);
   * evaluates every legal move of each blunder at depth 12;
   * links each puzzle to the player in `user_positions`, noting whether the
     blunder was the player's own.
   It skips ultrabullet games and moves made with under 5 seconds left.
3. The import page polls for progress and shows the result.

Speed: about 25 games in 15 seconds on 3 cores. A 200-game import takes 2–3
minutes, plus about a minute for GitHub to set up the job.

## Running the job

The **Import players' games** workflow (`.github/workflows/import-games.yml`)
works the queue. It uses the same `DATABASE_URL` repository secret as
[mining](mine-puzzles.md). It runs:

* **Straight away**, if the site can start it: see below. Recommended.
* **Otherwise once a day**, at 04:17 UTC (a minute or so when the queue is
  empty). Any *Mine lichess puzzles* run also works the queue first.

You can also run it by hand: *Actions → Import players' games → Run workflow*,
or locally with `python -m dontblunder process-imports` against the production
`DATABASE_URL`.

### Letting the site start the job

1. On GitHub, create a fine-grained personal access token (*Settings →
   Developer settings → Fine-grained tokens → Generate new token*):
   * **Repository access:** only this repository.
   * **Permissions:** *Actions: Read and write*. Nothing else.
   * An expiry date you'll remember to renew.
2. In Vercel (*Settings → Environment Variables*), add the token as
   `GITHUB_DISPATCH_TOKEN`, then redeploy. Paste it straight into Vercel; it
   doesn't need to go anywhere else.
3. Optional: `GITHUB_REPOSITORY` (default `tdiethe/don-t-blunder-`) and
   `GITHUB_DISPATCH_REF` (the branch to run, default `main`).

If starting the job fails (an expired token, GitHub down), the import stays
queued for the daily run. The player just waits longer.

## Cost

The repository is private, so each run uses GitHub Actions minutes: roughly 2–4
minutes per import, plus a minute or two a day for the daily check. The free
allowance of 2,000 min/month covers several hundred imports a month.
Making the repository public makes Actions minutes free.

## Removing imported puzzles

Imported puzzles have the source `import:lichess` or `import:chesscom`:

```bash
python -m dontblunder stats
python -m dontblunder delete-source import:chesscom --yes
```

A player's **Delete my data** removes their imports and links to puzzles. The
puzzles themselves stay in the shared pool, as the terms say.
