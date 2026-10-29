# Sign-in

Players can play as a **guest** (no account) or sign in. A guest's first sign-in
turns their guest progress into the account.

**Linking.** A signed-in player can link more ways to sign in (Settings → Ways
to sign in → Link Google / Lichess / Chess.com), in any order: start with Google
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
| **Chess.com** | On when configured | Apply to chess.com for OAuth access, then add the client id |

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

## Chess.com

Chess.com grants OAuth access by application: see the "Applying for OAuth access"
guide in the Chess.com Developer Community club. In the application's *OAuth
Redirect URI(s)* box (one per line, no wildcards), enter:

```
https://don-t-blunder.vercel.app/auth/chesscom/callback
http://localhost:8000/auth/chesscom/callback
http://127.0.0.1:8000/auth/chesscom/callback
```

The first is the live site; the others are for `python -m dontblunder serve`
on your machine. Vercel preview deployments have their own URLs, so Chess.com
sign-in only works on the live site. Once approved, set
`CHESSCOM_CLIENT_ID` (and `CHESSCOM_CLIENT_SECRET` if they issue one) in Vercel
and redeploy.

The integration uses the authorization code flow with PKCE against
`https://oauth.chess.com/authorize` and `/token`, scope `openid profile`, and
reads the username from the returned `id_token`. These details come from
community examples, not official documentation. If chess.com's instructions
differ, override them with `CHESSCOM_AUTHORIZE_URL`, `CHESSCOM_TOKEN_URL` and
`CHESSCOM_SCOPE`.

## Behind a custom domain or proxy

Redirect URIs are built from the request (honouring `X-Forwarded-Proto/Host`).
To pin them, set `PUBLIC_URL`, e.g. `https://dontblunder.example`.
