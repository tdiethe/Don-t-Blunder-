# Don't Blunder?? for iOS and Android

A Flutter app for the same puzzles, ratings and leaderboards as the website. It
talks to the website's JSON API (`/api/...`), so a player's account is the same
in both.

## What's in it

- **Puzzles:** the 3-2-1 countdown, the clock, tap-to-move (with promotion),
  the result with your streak, new badges, rating change and every move graded.
  Leaving the app mid-puzzle pauses it, as the pause button does.
- **Leaderboard:** rating, streaks and Storm.
- **Profile:** rating, streaks, badges; sign in or link Apple (iOS), Lichess or Google;
  merging accounts; sign out; **delete account** (Apple requires it in-app).
- **Settings:** board colours, piece sets, clock; links to About, What's new,
  Suggestions, Privacy and Terms; Licences.

Not yet: Puzzle Storm, clubs, importing games, sounds (they're on the website).

## How signing in works

The app starts as a guest, like a first visit to the website: it asks the server
for a session token (`POST /api/app/session`) and keeps it in the Keychain
(Keystore on Android). Every request sends it as `Authorization: Bearer ...`.

To sign in, the app gets a single-use link code (`POST /api/app/link-code`) and
opens `/auth/<provider>/login?app=CODE` in the system browser sheet
(`ASWebAuthenticationSession`; Google doesn't allow sign-in in web views). When
it's done, the server redirects to `dontblunder://auth?code=...`, and the app
swaps that code for its new session token (`POST /api/app/token`). The guest's
progress carries over, as on the website. If the account signed in to is
someone else's, it comes back as `?merge=...` and the app offers the merge.

## Running it

Needs [Flutter](https://docs.flutter.dev/get-started/install) 3.47 or later; for
iOS, a Mac with Xcode.

```sh
cd mobile
flutter pub get
flutter test                    # the app's tests
flutter run                     # on a connected phone or a simulator
```

It uses https://don-t-blunder.vercel.app. To use a server on your computer,
`flutter run --dart-define=API_BASE=http://<your computer's IP>:8000` (start the
server with `uvicorn ... --host 0.0.0.0`). Sign-in with a local server needs
that server's address set up as an OAuth redirect with the provider.

## Getting it onto your iPhone: TestFlight

1. In [App Store Connect](https://appstoreconnect.apple.com), **Apps → +** → New
   App: platform iOS, name "Don't Blunder??", bundle ID **com.dontblunder.app**
   (register it under Certificates, Identifiers & Profiles first if it isn't
   listed), SKU anything.
2. On a Mac: `cd mobile && flutter build ios`, then open
   `ios/Runner.xcworkspace` in Xcode. Under Runner → Signing & Capabilities,
   pick your team (automatic signing).
3. **Product → Archive**, then **Distribute App → App Store Connect → Upload**.
4. In App Store Connect → TestFlight, add yourself (and anyone else) as an
   internal tester. The TestFlight app on your phone installs it.

For each new build, raise the build number in `pubspec.yaml`
(`version: 0.1.0+2`, `+3`, ...).

The **Mobile app** workflow (Actions tab) checks that the iOS app builds on a
GitHub Mac, unsigned. Uploading to TestFlight from CI would need your signing
certificate and an App Store Connect API key as repository secrets: a later step.

## Before submitting to the App Store

- **Sign in with Apple** is in (iOS only, Apple's own sheet, no browser): the
  app sends Apple's identity token and a nonce to `POST /api/app/apple`, which
  checks Apple's signature and that the token is for `com.dontblunder.app` (set
  `APPLE_BUNDLE_IDS` on the server if the bundle id changes). Deleting the
  account (or unlinking Apple) revokes the player's Apple sign-in, as Apple
  requires. That needs a Sign in with Apple key on the server: see
  [docs/sign-in.md](../docs/sign-in.md#apple). Still to do: Sign in with Apple
  on the website, so an Apple-only player can sign in there too (until then,
  they can link Lichess or Google in the app).
- **No donate link** in the iOS app (it would count as an in-app purchase); the
  app already leaves it out on iOS.
- **Piece sets:** cburnett and merida are GPL, which doesn't mix with App Store
  distribution, so the app ships the website's other sets (default Chessnut).
- App Store listing: screenshots, description, privacy "nutrition label" (data
  collected: the sign-in account's ID and username, and puzzle activity, linked
  to the player; no tracking), and a support URL (the website's Suggestions page).
