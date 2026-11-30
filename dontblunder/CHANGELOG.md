# Changelog

What's new on Don't Blunder??, newest first. The site is shown at /changelog.

Versions are MAJOR.MINOR.PATCH (semantic versioning):

- **PATCH** (0.11.0 → 0.11.1): fixes.
- **MINOR** (0.11.1 → 0.12.0): new features, or changes you'll notice.
- **MAJOR** (0.x → 1.0): big changes to how things work for players, such as a
  rating reset. While the site is in beta it stays at 0.x; 1.0 is the public launch.

To release: add a section at the top (`## X.Y.Z · YYYY-MM-DD · Title`, then
`### New`, `### Changed` or `### Fixed` lists, written for players) and set the
same version in pyproject.toml. A test checks they match.

## 0.18.1 · 2026-11-30
### Fixed
- **Right-click puts a piece back** if you've picked it up and changed your
  mind, as on lichess. Before, it picked up a second piece. Thanks for the report!

## 0.18.0 · 2026-11-30 · More time
### New
- **Untimed puzzles**, for players used to longer games: choose "Untimed" in
  the clock menu. There's no clock; it's rated as if you'd had 2 minutes, so a
  pass counts for a bit less. [How it works](/about#clock).
- A **60-second** clock.
- When you start **in check**, your king is marked red and the puzzle says so.
  Thanks for the suggestions!

## 0.17.1 · 2026-11-27
### Fixed
- **Faster:** the next puzzle is picked much more quickly now that there are so
  many puzzles to choose from, answering a puzzle makes fewer trips to the
  database, and pages load their scripts, pieces and fonts from a nearby cache.

## 0.17.0 · 2026-11-08 · Board size
### New
- **Resize the board:** drag its bottom-right corner, or set a size in
  [Settings](/settings). Double-click the corner to go back to the default.
  Thanks for the suggestion!

### Changed
- On a laptop, the board now fits the height of the screen by default, so you
  can see the whole board and the clock without scrolling or zooming out.

## 0.16.2 · 2026-10-31
### Fixed
- **En passant** was hard to spot, because you couldn't see the pawn's two-square
  move that allows it. Puzzles now highlight your opponent's last move, as in a
  real game, and say what it was ("Black just played …d5"). Every puzzle where
  en passant is possible shows it now; for other puzzles, it shows on the ones
  added from now on. Thanks for the suggestion!

## 0.16.1 · 2026-10-29
### Changed
- The share buttons are now icons (from Font Awesome) in each network's colours.

## 0.16.0 · 2026-10-29 · Sharing
### New
- **Share** to WhatsApp, X, Facebook, Bluesky, Reddit or email (or your phone's
  share sheet): after a puzzle, your Puzzle Storm score, a new badge, your
  profile, or the site itself to your club.
- Links to the site now show a proper preview card, and a shared profile shows
  the player's name, rating and best streak.

## 0.15.0 · 2026-10-29 · Badges
### New
- **Badges** on your profile, with progress towards the next one:
  TrueSkill score levels, puzzles solved, streaks, Puzzle Storm, club mates and
  club founder, a badge for each month you play 30+ puzzles, a 🏆 for the
  month's top 3 solvers, and 🧪 Beta tester for everyone here before 1.0.
- A "New badge" note after the puzzle that earns one. Badges you'd already
  earned are there straight away. [How they work](/about#badges).

## 0.14.1 · 2026-10-29
### Fixed
- The new piece sets showed up blank: their images weren't being published with the site.

## 0.14.0 · 2026-10-29 · Boards and pieces
### New
- **Board colours:** Green (as before), Brown, Blue, Grey, Purple, Wood, Coral or Ice.
- **Six more piece sets:** Merida, Chessnut, Fantasy, Celtic, Spatial and Papercut.
- Choose them in [Settings](/settings), with a preview. Thanks to the artists:
  see the [credits](/about#credits).

## 0.13.1 · 2026-10-29
### Changed
- Signing in now takes you to your profile.
- Your profile has a "Sign-in & linked accounts" card: link Lichess or Google
  from there, and if you've got a second account, that's where to merge it.

### Fixed
- The home page's sign-in buttons could end up scrolled out of sight after
  clicking "Sign in".

## 0.13.0 · 2026-10-29 · Sign in with Google, and linked accounts
### New
- **Sign in with Google**, as well as Lichess.
- Link both (Chess.com too, once it's switched on) in [Settings](/settings), in
  either order, and sign in with whichever is handy.
- Already have two accounts, say Google on your laptop and Lichess on your
  phone? Linking one to the other now offers to **merge** them into one, with
  your puzzles, Storm runs, clubs and streaks combined.
- Unlink a way of signing in, as long as you keep one.

### Fixed
- Linking an account that already had its own Don't Blunder?? account used to
  quietly switch you over to it.

## 0.12.0 · 2026-10-29 · Changelog
### New
- This page: what's changed and when. The version number is in every page's footer.

## 0.11.0 · 2026-10-29 · Streaks
### New
- **Streaks:** rated puzzles right in a row. After each puzzle you'll see your
  streak ("🔥 5 in a row"), and your profile shows your best and current streak.
- A **Streaks** leaderboard, for everyone or for your club.

### Changed
- Pausing in the middle of a puzzle now ends your streak (it still doesn't
  affect your rating).

## 0.10.0 · 2026-10-28 · Supporters
### New
- A [donate page](/donate) with a QR code, for anyone who'd like to help keep the site running.
- Supporters get a **♥** next to their name on leaderboards, club pages and their
  profile. Prefer to give quietly? You can hide it in [Settings](/settings).

## 0.9.0 · 2026-10-28 · Fairer grading and ratings
### Fixed
- Some puzzles graded good moves as mistakes, because one engine line was
  overrated and every move is compared with the best one. The top moves of every
  puzzle are now double-checked with a deeper search, and older puzzles are being
  re-checked; past attempts on them are regraded.
- Ratings had learned that more thinking time makes you *worse*. Every attempt is
  now rated against the clock it was given, and all ratings were recomputed.
  [Why](/about#clock).

## 0.8.0 · 2026-10-27 · About
### New
- An [About page](/about): where the puzzles come from, what counts as a
  blunder, how TrueSkill ratings and the leaderboard work.

## 0.7.1 · 2026-10-27
### Fixed
- Signing in could fail with a database error just after an update.

## 0.7.0 · 2026-10-27 · Clubs
### New
- **[Clubs](/clubs):** a private leaderboard for your chess club or friends.
  Start one and share its invite link.
- "How to play" on the home page.
- Tens of thousands more puzzles from the lichess database.

## 0.6.0 · 2026-10-27 · Countdown, pause and smarter puzzle choice
### New
- A 3, 2, 1, Go! countdown before each puzzle, and a pause button.
- A Suggestions button on every page.

### Changed
- Puzzles are now picked so you'll get about 6 in 10, with some chosen to pin
  down newer puzzles' ratings.

## 0.5.0 · 2026-10-27 · Leaderboards and profiles
### New
- Leaderboards for rating and Puzzle Storm, ranked by a cautious TrueSkill score
  (rating − 3σ), so a lucky streak can't put you on top.
- Profile pages with your rating graph, peak and lowest rating.
- A Settings page: piece sets, sound, your display name.

## 0.4.0 · 2026-10-27 · Game modes
### New
- Clock choices: varied (5–45 s), fixed 10, 15 or 30 s, or adaptive.
- **Puzzle Storm:** three minutes, puzzles getting harder as you go.

## 0.3.0 · 2026-10-27 · Your own games
### New
- [Import your games](/import) from Lichess or Chess.com and practise on your own
  blunders, or mix them with everyone else's.
- Sounds for moves, captures and results.

## 0.2.0 · 2026-10-26 · Accounts
### New
- Sign in with Lichess, Google or Chess.com to keep your rating across devices
  (or play as a guest).
- A new home page and look.
- New puzzles are mined from the lichess open database every day.
- Terms of service and a privacy policy.

## 0.1.0 · 2026-10-25 · First version
### New
- Puzzles from real games where the player blundered: find a move that doesn't.
  Stockfish checks every legal move, so any safe move counts.
- TrueSkill ratings for you and for every puzzle, with a clock.
