# Sign-in

Players can play as a **guest** (no account) or sign in. A guest's first sign-in
turns their guest progress into the account.

**Linking.** A signed-in player can link more ways to sign in (Settings → Ways
to sign in → Link Google / Lichess), in any order: start with Google
and add Lichess later, or the other way round. After that, any of them signs in
to the same player, on any device. They can unlink one as long as another
remains.

**Merging.** If the account being linked already has its own Don't Blunder??
account (say Google on a laptop and Lichess on a phone), the player stays signed
in and Settings asks whether to merge the two. Merging moves everything across
(puzzles played, Storm runs, imports, clubs, supporter status; a puzzle both
had rated counts only the first time), then recomputes ratings and streaks.
Declining leaves both accounts as they were. Offers expire after 15 minutes. Sessions are random tokens stored in the
database, so "Sign out" really ends them. No secret key needs configuring.

| Provider | Status | Setup |
|---|---|---|
| **Lichess** | Always on | None. Lichess OAuth needs no app registration |
| **Google** | On when configured | Two environment variables (below) |
| **Apple** | Always on, iOS app only | None to sign in; a key to revoke on account deletion (below) |

We only read the player's id, username (and lichess rating). Lichess access
tokens are revoked immediately after reading the account.

## Google

1. [Google Cloud Console](https://console.cloud.google.com/) → create or pick a
   project → **APIs & Services → OAuth consent screen**: set it to *External*,
   app name "Don't Blunder??", your email. No scopes beyond the defaults are
   needed (we ask only for `openid profile`: an id and a name, no email).
   Then **publish the app** (OAuth consent screen → *Publish app*). In
   "Testing" mode only the test users you list can sign in. With just these
   basic scopes, Google doesn't require verification.
2. **APIs & Services → Credentials → Create credentials → OAuth client ID** →
   type **Web application**. Under *Authorized redirect URIs* add
   `https://don-t-blunder.vercel.app/auth/google/callback` (and the same path on
   any custom domain).
3. In Vercel → project → **Settings → Environment Variables**, add
   `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, then redeploy. A "Sign in with
   Google" button appears on the entry page, and "Link Google" in Settings.
   `/api/auth/providers` lists the providers that are switched on.

## Apple

Sign in with Apple works in the iOS app with nothing to set up: the app uses
Apple's own sign-in sheet, and the server checks Apple's identity token against
Apple's published keys (see `dontblunder/apple.py`).

**Revoking.** Apple requires that deleting an account also ends the player's
Sign in with Apple link to the app. At sign-in the app sends Apple's one-off
authorization code, which the server exchanges for a refresh token and keeps
with the identity. Deleting the account, or unlinking Apple in the app, revokes
that token with Apple. If Apple can't be reached, the account is deleted anyway
and the failure is logged. Both calls need a Sign in with Apple key:

1. [Apple Developer](https://developer.apple.com/account) → **Certificates,
   Identifiers & Profiles → Keys → +**. Name it (e.g. "Don't Blunder Sign in
   with Apple"), tick **Sign in with Apple**, click **Configure** and choose the
   app's App ID (`com.dontblunder.app`) as the primary App ID. **Save →
   Continue → Register**.
2. **Download** the `.p8` file. Apple only lets you download it once: keep it
   somewhere safe (a password manager), not in the repository. Note the **Key
   ID** shown on the key's page.
3. Find your **Team ID** under **Membership details**. It's the 10-character
   team identifier Xcode signs the app with.
4. In Vercel → project → **Settings → Environment Variables**, add
   `APPLE_TEAM_ID`, `APPLE_KEY_ID` and `APPLE_PRIVATE_KEY` (paste the whole
   `.p8` file, including the `BEGIN`/`END` lines), then redeploy.
5. Check `/api/health`: `"apple_revoking"` should be `"on"` (`"off"`: a
   variable is missing; `"bad key"`: the private key didn't load).

Players who signed in with Apple before the key was set up have no stored
token, so their sign-in can't be revoked from here. Signing in with Apple again
stores one. They can also end it themselves, in their Apple Account settings
on an iPhone (the list of apps using Sign in with Apple).

## Chess.com

There's no Chess.com sign-in: Chess.com declined our OAuth application in
November 2026, because they see training on positions from real games as
competing with their own puzzles. Players can still import their Chess.com
games by username, which uses Chess.com's public API and needs no OAuth (see
[import-games.md](import-games.md)).

## Behind a custom domain or proxy

Redirect URIs are built from the request (honouring `X-Forwarded-Proto/Host`).
To pin them, set `PUBLIC_URL`, e.g. `https://dontblunder.example`.
