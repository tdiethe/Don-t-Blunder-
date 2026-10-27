# The admin area

`/admin` is for running the site. It's only visible to admins; everyone else
gets a 404, so it doesn't advertise itself.

## Making someone an admin

Set the `ADMINS` environment variable (in Vercel: *Settings → Environment
Variables*, then redeploy) to a comma-separated list of `provider:username`:

```
ADMINS=lichess:tdiethe,chesscom:someone
```

Only Lichess and Chess.com accounts can be admins, because their usernames are
unique. Google sign-in gives a display name, which isn't. The admin must be
signed in with that account, or have it linked in Settings. Nothing a request
does can make someone an admin, and admins can't be blocked from the admin area.
Remove them from `ADMINS` first.

An **Admin** link appears in the header for admins.

## What's there

* **Overview:**
  * puzzles: total, in play, taken out, never played, ratings settled, and by source;
  * players: total, signed in, active this week, blocked;
  * activity: puzzles and Storms;
  * the import backlog.
* **Puzzles:** search by id, player name or game URL. Filter by source or
  status, and sort by newest, rating, most played, lowest success rate or least
  certain. Each puzzle shows:
  * the board, with the game's blunder (red) and the best move (green);
  * its rating chart, with TrueSkill's 95% band narrowing over rated attempts;
  * what players played, with counts and average times;
  * recent attempts, linking to each player.

  **Take out of play** hides a puzzle from rated play and Storm (with a reason,
  logged). It isn't deleted; put it back any time.
* **Players:** search by name, username or public id; filter guests, signed-in or
  blocked players. Each player shows:
  * their rating chart and recent puzzles;
  * *fair-play signals*: success rate, median solve time, solves under 3 s,
    Storm best and imports.

  **Block** (a reason is required, and logged) stops them playing, importing and
  changing settings, and removes them from leaderboards and public pages. They
  keep their session, so they see *why* rather than silently becoming a new
  guest. They can still sign out and delete their data. **Unblock** reverses it.
  Ratings of puzzles they played aren't rolled back.
* **Imports & mining:**
  * the import queue (waiting, running, done, failed), games in the backlog,
    the oldest wait and the typical run time;
  * **Retry** a failed import, **Cancel** a waiting one, or **Start the worker
    now** (needs `GITHUB_DISPATCH_TOKEN`, see [import-games.md](import-games.md));
  * progress of the background lichess mining, per monthly file.
* **Log:** every admin action, who did it, and the reason.
