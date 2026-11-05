# Security

What protects the site, what's left to you, and a checklist before a public
launch.

## In the code

* **Sign-in:** OAuth 2.0 with PKCE and a one-time `state`. We never see a
  password. Redirects after sign-in only go to our own pages.
* **Sessions:** a random 256-bit token in an `HttpOnly`, `SameSite=Lax`
  cookie, marked `Secure` over HTTPS. Signing out deletes the token on the
  server. The old id-only `dbuid` cookie from the first test days only ever
  opens guest accounts.
* **Cross-site requests:** besides `SameSite=Lax`, every POST must come from
  our own pages (the `Origin` / `Sec-Fetch-Site` check in `security.py`).
* **Cross-site scripting (XSS):**
  * Everything shown from data is escaped.
  * Game links must be plain `http(s)` URLs.
  * Display names are restricted to letters, numbers and simple punctuation.
  * A strict **Content-Security-Policy** only runs our own script files (no
    inline scripts or handlers; a test enforces this). So even a missed escape
    couldn't run injected code.
* **Clickjacking:** `frame-ancestors 'none'` and `X-Frame-Options: DENY`.
  HSTS is set over HTTPS.
* **SQL injection:** all queries are parameterised. The few built from strings
  only use fixed, internal fragments (sort orders, table names).
* **Answers stay on the server:** a puzzle's evaluations are only sent after
  you've answered. The server keeps the clock in rated play and Storm, and
  caps the time the browser reports.
* **Admin area:** only accounts in `ADMINS`, with no way to grant it from the
  web. It returns 404 to everyone else, and an audit log records every action.
* **Rate limits** (in the database, keyed by a salted hash of the IP):
  * at most 60 new guest accounts per network per hour;
  * at most 5 suggestions per hour;
  * at most 3 imports a day per player, one at a time.
* **Privacy:**
  * Public pages use a separate random id.
  * Real names from Google are never shown.
  * Players can delete everything.
* **Dependencies:** Dependabot opens weekly PRs for outdated or vulnerable
  packages and GitHub Actions.

## On the platforms (not in this repo)

* **Vercel** provides HTTPS, DDoS mitigation and the Web Application Firewall.
  If the site is ever hammered, turn on *Attack Challenge Mode* (Firewall tab),
  and consider a rate-limit rule on `/api/*`.
* **Neon:** keep the connection string only in Vercel and the GitHub secret.
  Check how far back you can restore the database on your plan, and take a
  manual backup (`pg_dump`) before big changes.
* **GitHub:** turn on 2FA for every account with access, and keep the
  repository's secrets to `DATABASE_URL`. The `GITHUB_DISPATCH_TOKEN` in Vercel
  should be a fine-grained token for this repository only, with only *Actions:
  read and write*.
* **OAuth apps and keys** (Google's client secret, the Sign in with Apple
  `.p8` key): keep them only in Vercel's environment variables.

## Known limits

* **Cheating can't be prevented,** only discouraged. Anyone can copy a position
  into an engine. The admin page's fair-play signals and blocking are the
  answer, as on every chess site.
* **Costs under attack:** the free tiers stop (not bill) when exhausted, which
  could take the site offline. The rate limits make that harder; Vercel's
  firewall is the next step.
* **Guests** can clear cookies and start again; blocking applies to accounts.

## Before a public launch

- [ ] `ADMINS`, `CONTACT_EMAIL` and (optionally) `DONATE_URL` set in Vercel
- [ ] 2FA on GitHub, Vercel, Neon and Google Cloud accounts
- [ ] A recent database backup, and a test restore
- [ ] Vercel spend/usage notifications on
- [ ] Merge Dependabot's first PRs
