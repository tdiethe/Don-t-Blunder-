# Deploying to Vercel

The web app runs on Vercel as a FastAPI function. Vercel's filesystem doesn't
persist, so the database is **Postgres** (Neon, from the Vercel Marketplace).
Puzzle mining (Stockfish) is a long batch job and runs elsewhere, on your
machine or a VM, writing into the same Postgres database.

```
 lichess dump / user games ──► python -m dontblunder ingest ──┐
                                (your machine or a VM)         ▼
                     browser ──► Vercel (main.py → FastAPI) ──► Postgres (Neon)
```

## One-time setup

1. **Create the project.** In the Vercel dashboard: *Add New → Project*,
   import the GitHub repo and pick the branch to deploy. No build settings are
   needed: Vercel detects the FastAPI `app` in `main.py` and installs the
   dependencies from `pyproject.toml`.
2. **Add a database.** In the project: *Storage → Create Database → Neon
   (Postgres)*, and connect it to the project. This sets `DATABASE_URL` (and
   related variables) for all environments. The free tier is plenty for a beta:
   a puzzle with all its move evaluations is a few KB, so 50k puzzles is
   roughly 200 MB.
3. **Load puzzles.** Either:
   * **No computer needed (demo puzzles):** in *Settings → Environment
     Variables*, add `SEED_DEMO` = `1`. On its first request, the app loads the
     50 bundled demo puzzles into the database if it has no puzzles yet. It
     never adds them to a database that already has puzzles, so you can leave
     it set.
   * **Real puzzles, from a browser:** run the *Mine lichess puzzles* GitHub
     Action (see [mine-puzzles.md](mine-puzzles.md)).
   * **Real puzzles, from your machine,** pointing at the same database:
     ```bash
     vercel env pull .env.local         # or copy DATABASE_URL from the dashboard
     export $(grep DATABASE_URL .env.local | xargs)
     python -m dontblunder load-json    # the demo set, or mine real games:
     python -m dontblunder ingest lichess_db_standard_rated_2025-09.pgn.zst \
         --source lichess --require-evals --workers 8 --limit 20000
     ```
   The schema is created automatically on first use.
4. **Contact address.** Add `CONTACT_EMAIL` (e.g. a dedicated mailbox) in
   *Settings → Environment Variables*. It's shown on `/terms` and `/privacy`,
   which data-protection law expects you to provide. Without it those pages
   say an address is coming.
5. **Game imports (optional).** To start analysing a player's imported games
   straight away instead of once a day, add `GITHUB_DISPATCH_TOKEN`: see
   [import-games.md](import-games.md).
6. **Admins.** Add `ADMINS` with the Lichess or Chess.com accounts that may use
   `/admin`, comma-separated, e.g. `lichess:tdiethe` (see [admin.md](admin.md)).
   The `lichess:` part is required. Check `/api/health`: `"admins"` should be
   1 or more and `"admins_ignored"` 0.
7. **Donations (optional).** Add `DONATE_URL`, an `https://` link to your
   Revolut, PayPal, Ko-fi, Buy Me a Coffee, GitHub Sponsors or Stripe payment link. The
   footer's **Donate** link (and a line on the home page) appear only once it's
   set; `/donate` is a page with a button to the link and a QR code for it
   (made from the link, so it always matches).
8. **Suggestion emails (optional).** Suggestions always appear under Admin →
   Suggestions. To also get each one by email, sign up at
   [resend.com](https://resend.com) (free tier), create an API key, and add
   `RESEND_API_KEY` and `NOTIFY_EMAIL` (the email you signed up to Resend with).
   Until you verify your own domain with Resend, its shared sender can only
   deliver to that address, which is all this needs. `/api/health` shows
   `"suggestion_emails": true` once both are set.
9. **Daily summary email (optional).** With Resend set up as above, add
   `CRON_SECRET` (any long random string, e.g. from a password manager). Each
   morning, around 07:17 UTC, Vercel's cron (`vercel.json`) then emails you the
   admin overview for the last 24 hours. It covers new players and sign-ups,
   activity, puzzles added, imports and new suggestions. It goes to
   `NOTIFY_EMAIL`, or to `SUMMARY_EMAIL` if you'd like it somewhere else. Vercel
   sends the secret with each call, so nobody else can trigger it. Admin →
   Overview shows when the last one went out, and has a button to send one now.
   Remove `CRON_SECRET` to stop it.
10. **Deploy** (push to the branch, or *Redeploy* in the dashboard), then open
   the deployment URL.

**Checking a deployment:** open `/api/health`, e.g.
`https://don-t-blunder.vercel.app/api/health`. It reports whether a database
is configured and reachable, how many puzzles it has, and whether `SEED_DEMO`
is on. It never shows the database URL. Without a database the site still loads
but explains what's missing, rather than using a throwaway SQLite file. Database
variables with a prefix (e.g. `STORAGE_DATABASE_URL`) are picked up too.

## Notes

* **Connections:** the app opens one Postgres connection per request and
  closes it afterwards, which suits serverless. Neon's default `DATABASE_URL` is
  the pooled endpoint (PgBouncer in transaction mode); keep it that way for the
  app. Long ingestion runs can use either. The code avoids features that break
  behind transaction poolers: one-off setup holds a transaction-scoped advisory
  lock for one transaction, and there are no server-side prepared statements.
  The test suite passes through PgBouncer in transaction mode.
* **Concurrency:** rating updates lock the shared time-coefficient row
  (`SELECT … FOR UPDATE`) so simultaneous attempts don't overwrite each other.
* **Hobby plan** is for non-commercial use; move to Pro if this becomes a
  business.
* **Local development** still uses SQLite by default: `python -m dontblunder serve`.
  To test against Postgres locally, set `DATABASE_URL`.
