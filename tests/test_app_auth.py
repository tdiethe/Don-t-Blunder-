"""The mobile app's sign-in: bearer tokens, and OAuth finishing at dontblunder://auth."""

import urllib.parse

from fastapi.testclient import TestClient

from .test_auth import fake, make_client, play_one  # noqa: F401 (fixtures)


def app_client(make_client):
    """A fresh install: a guest with a token, no cookies."""
    c = make_client()
    token = c.post("/api/app/session").json()["token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return c, token


def app_sign_in(c, fake, provider, user):
    """What the app does: get a link code, open the sign-in in the system browser
    (a separate cookie jar), follow it back to dontblunder://auth?..."""
    code = c.post("/api/app/link-code").json()["code"]
    browser = TestClient(c.app)
    r = browser.get(f"/auth/{provider}/login", params={"app": code}, follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers["location"]).query))
    fake.codes["the-code"] = (user, q["code_challenge"], q["redirect_uri"])
    r = browser.get(f"/auth/{provider}/callback", params={"code": "the-code", "state": q["state"]},
                    follow_redirects=False)
    assert r.status_code == 303
    back = urllib.parse.urlparse(r.headers["location"])
    assert (back.scheme, back.netloc) == ("dontblunder", "auth")
    assert "dbs" not in browser.cookies  # the browser isn't signed in: only the app is
    return dict(urllib.parse.parse_qsl(back.query))


def me(c):
    return c.get("/api/me").json()["user"]


def test_guest_token_then_sign_in_keeps_progress(make_client, fake):
    c, guest_token = app_client(make_client)
    play_one(c)
    assert me(c)["attempts"] == 1 and not me(c)["signed_in"]
    assert "dbs" not in c.cookies  # tokens, not cookies

    back = app_sign_in(c, fake, "lichess", "anna")
    token = c.post("/api/app/token", json={"code": back["code"]}).json()["token"]
    assert c.post("/api/app/token", json={"code": back["code"]}).status_code == 400  # single use
    c.headers["Authorization"] = f"Bearer {token}"
    u = me(c)
    assert u["signed_in"] and u["accounts"][0]["provider"] == "lichess" and u["attempts"] == 1

    # The same Lichess account on the web is the same player.
    web = make_client()
    from .test_auth import sign_in
    sign_in(web, fake, "lichess", "anna")
    assert me(web)["attempts"] == 1


def test_signing_in_to_an_existing_account_from_a_new_install(make_client, fake):
    web = make_client()
    from .test_auth import sign_in
    sign_in(web, fake, "google", "anna")
    play_one(web)
    c, _ = app_client(make_client)  # a new phone
    back = app_sign_in(c, fake, "google", "anna")
    c.headers["Authorization"] = f"Bearer {c.post('/api/app/token', json={'code': back['code']}).json()['token']}"
    assert me(c)["attempts"] == 1 and me(c)["signed_in"]


def test_linking_a_second_account_offers_a_merge_in_the_app(make_client, fake):
    from .test_auth import sign_in
    phone = make_client()
    sign_in(phone, fake, "lichess", "anna")  # Lichess account on the web
    play_one(phone)
    c, _ = app_client(make_client)
    back = app_sign_in(c, fake, "google", "anna")  # signs the app in with Google
    c.headers["Authorization"] = f"Bearer {c.post('/api/app/token', json={'code': back['code']}).json()['token']}"
    back = app_sign_in(c, fake, "lichess", "anna")  # then links Lichess: it has its own account
    assert set(back) == {"merge"}
    offer = c.get(f"/api/account/merge/{back['merge']}").json()
    assert offer["provider"] == "Lichess"
    assert c.post(f"/api/account/merge/{back['merge']}").json()["you"]["attempts"] == 1


def test_bad_tokens_and_codes(make_client, fake):
    c = make_client()
    c.headers["Authorization"] = "Bearer not-a-token"
    assert c.get("/api/me").status_code == 401  # never a silent new guest
    assert c.get("/api/puzzle/next").status_code == 401
    assert make_client().post("/api/app/link-code").status_code == 401  # needs the app's token
    # A sign-in started with a bogus link code comes back to the app as an error.
    browser = make_client()
    r = browser.get("/auth/lichess/login", params={"app": "bogus"}, follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers["location"]).query))
    fake.codes["x"] = ("eve", q["code_challenge"], q["redirect_uri"])
    r = browser.get("/auth/lichess/callback", params={"code": "x", "state": q["state"]}, follow_redirects=False)
    assert r.headers["location"] == "dontblunder://auth?error=expired"


def test_logout_and_delete(make_client, fake):
    c, token = app_client(make_client)
    play_one(c)
    assert c.post("/api/app/logout").json() == {"ok": True}
    assert c.get("/api/me").status_code == 401
    c2, _ = app_client(make_client)
    play_one(c2)
    assert c2.post("/api/app/delete-account").json() == {"ok": True}
    assert c2.get("/api/me").status_code == 401
    # Without a token there's no one to delete.
    assert make_client().post("/api/app/delete-account").status_code == 401
