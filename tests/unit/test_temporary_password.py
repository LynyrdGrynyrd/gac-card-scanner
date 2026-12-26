"""A temporary password opens nothing but the box that replaces it, on every way into the app; a password change or a
deactivation also ends the phone pairing and any sign-in that is being checked at that moment. Made-up people only."""

import time, uuid
import pytest
from conftest import Client, new_user
from test_phone_pairing import _open, _start, phone  # noqa: F401  (fixture)

OWN, TEMP = "her-own-pass-1", "given-by-admin-1"


@pytest.fixture
def person(env):
    """(client, user number, username) of somebody with a password of their own."""
    un = "tp." + uuid.uuid4().hex[:8]
    c = new_user(env["adm"], un, "Tess Person", OWN)
    return c, c.get("/api/me").json()["id"], un


def _reset(env, uid, **body):
    r = env["adm"].post(f"/api/admin/users/{uid}", json=body or {"password": TEMP})
    assert r.status_code == 200, r.text


def _sign_in(env, un, pw):
    c = Client(env["adm"].app)
    return c, c.post("/api/auth/login", json={"username": un, "password": pw}).status_code


def _change(c, old, new):
    return c.post("/api/me/password", json={"old": old, "new": new})


REFUSED = [
    ("GET", "/api/cards"),
    ("GET", "/api/batches"),
    ("GET", "/api/exports"),
    ("GET", "/api/export/check"),
    ("GET", "/api/phone/status"),
    ("GET", "/api/admin/users"),
    ("GET", "/api/me/"),
    ("POST", "/api/phone/start"),
    ("POST", "/api/jobs"),
    ("POST", "/api/undo"),
    ("POST", "/api/admin/settings"),
    ("POST", "/card/1"),
]


@pytest.mark.parametrize("role", ["reviewer", "admin"])
def test_a_temporary_password_can_only_be_replaced(env, person, role):
    c, uid, un = person
    _reset(env, uid, role=role)
    _reset(env, uid)
    c, code = _sign_in(env, un, TEMP)
    assert code == 200
    for method, url in REFUSED:
        r = c.request(method, url, **({"json": {}} if method == "POST" else {}))
        assert r.status_code == 403 and r.json()["need"] == "change_password", (method, url, r.text)
    # other pages lead to the one that asks for the new password; a photo is not shown either
    for url in ("/", "/queue", "/img/some-photo.jpg", "/export.csv"):
        r = c.get(url, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/ui", url
    # what that page needs
    assert c.get("/ui").status_code == 200 and c.get("/static/ui/main.js").status_code == 200
    assert c.get("/api/me").json()["must_change"] == 1 and c.get("/api/auth/state").json()["user"]["id"] == uid
    # the same one again is no change
    r = _change(c, TEMP, TEMP)
    assert r.status_code == 422 and "temporary" in r.json()["error"] and c.get("/api/cards").status_code == 403
    assert _change(c, TEMP, OWN).status_code == 200
    assert c.get("/api/cards").status_code == 200 and c.get("/api/batches").status_code == 200
    assert c.get("/api/admin/users").status_code == (200 if role == "admin" else 403)


def test_signing_out_works_with_a_temporary_password(env, person):
    c, uid, un = person
    _reset(env, uid)
    c, _ = _sign_in(env, un, TEMP)
    assert c.post("/api/auth/logout", json={}).status_code == 200
    assert c.get("/api/me").status_code == 401


# ---------------------------------------------------------------- the phone
@pytest.mark.parametrize("how", ["reset", "deactivate", "own change"])
def test_a_new_password_ends_the_phone_pairing(env, person, phone, how):  # noqa: F811
    c, uid, un = person
    pc = _open(phone, _start({"me": c}, phone, who="me"))
    other = _open(phone, _start(env, phone))  # somebody else's phone
    assert pc.get("/m/api/state").status_code == 200
    if how == "own change":
        assert _change(c, OWN, "her-own-pass-2").status_code == 200
    else:
        _reset(env, uid, **({"active": False} if how == "deactivate" else {"password": TEMP}))
    assert not [v for v in phone.TOKENS.values() if v["user"] == uid]
    r = pc.get("/m/api/state")
    assert r.status_code == 401 and r.json()["need"] == "pair"
    assert other.get("/m/api/state").status_code == 200


def test_the_phone_hears_that_the_pairing_ended(env, person, phone):  # noqa: F811
    """Not the browser's own error page: the listener goes on for a while, as after a code that ran out."""
    c, uid, un = person
    _start({"me": c}, phone, who="me")
    _reset(env, uid)
    phone._purge()
    assert phone.running()


def test_a_phone_stops_after_a_reset_on_the_scanner_computer(env, person, phone):  # noqa: F811
    """That one is written by another program (python -m app.admin), which can't reach the list of pairings."""
    from app import auth

    c, uid, un = person
    pc = _open(phone, _start({"me": c}, phone, who="me"))
    with auth.db() as db:
        db.execute("UPDATE users SET must_change=1 WHERE id=?", (uid,))
    assert pc.get("/m/api/state").status_code == 401


# ---------------------------------------------------------------- a change while a password is being checked
def _meanwhile(monkeypatch, then):
    """then() runs right after the next password was checked."""
    from app import auth

    real, todo = auth.check_pw, [then]

    def check(pw, stored):
        ok = real(pw, stored)
        if todo:
            todo.pop()()
        return ok

    monkeypatch.setattr(auth, "check_pw", check)


@pytest.mark.parametrize("body", [{"password": TEMP}, {"active": False}])
def test_a_sign_in_that_is_being_checked_does_not_survive_a_reset(env, person, monkeypatch, body):
    from app import auth

    c, uid, un = person
    _meanwhile(monkeypatch, lambda: _reset(env, uid, **body))
    c, code = _sign_in(env, un, OWN)
    assert code == 401 and c.get("/api/me").status_code == 401
    assert not auth.db().execute("SELECT 1 FROM sessions WHERE user_id=?", (uid,)).fetchone()


def test_a_password_change_on_its_way_does_not_undo_a_reset(env, person, monkeypatch):
    c, uid, un = person
    _meanwhile(monkeypatch, lambda: _reset(env, uid))
    assert _change(c, OWN, "her-own-pass-2").status_code == 401
    assert _sign_in(env, un, "her-own-pass-2")[1] == 401 and _sign_in(env, un, TEMP)[1] == 200


# ---------------------------------------------------------------- guessing the current password
def test_wrong_current_passwords_are_counted_like_at_sign_in(env, person):
    from app import auth

    c, uid, un = person
    try:
        assert [_change(c, "a-wrong-guess", OWN).status_code for _ in range(6)] == [422] * 5 + [429]
        assert _change(c, OWN, "her-own-pass-2").status_code == 429 and _sign_in(env, un, OWN)[1] == 429
        rows = auth.db().execute("SELECT COUNT(*) FROM auth_log WHERE username=? AND event=?", (un, "password_wrong"))
        assert rows.fetchone()[0] == 5
        auth._fails[(un, "testclient")] = [time.time() - 301] * 5  # five minutes later
        assert _change(c, OWN, "her-own-pass-2").status_code == 200
    finally:
        auth._clear_fails(un)
