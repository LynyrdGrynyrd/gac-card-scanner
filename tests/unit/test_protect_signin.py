"""The rules of signing in (2026-12). Each test here is about one rule that could be taken out of the app without any other test
noticing. All of them worked when these were written. Made-up people only."""

import itertools, time
import pytest
from conftest import Client

PW = "made-up-pass-1"
_N = itertools.count(1)


def _sign_in(username, password=PW):
    from app import main

    c = Client(main.app)
    return c, c.post("/api/auth/login", json={"username": username, "password": password})


def _add(env, **more):
    un = f"protect{next(_N)}"
    r = env["adm"].post("/api/admin/users", json={"username": un, "display": "Pat Rowe", "password": PW} | more)
    return un, r


@pytest.fixture
def person(env):
    """A reviewer of its own, signed in: (their page, username, user number)."""
    un, r = _add(env)
    assert r.status_code == 200, r.text
    c, s = _sign_in(un)
    assert s.status_code == 200 and _is_in(c), s.text
    return c, un, r.json()["id"]


def _is_in(c):
    code = c.get("/api/me").status_code
    assert code in (200, 401), code
    return code == 200


def _set(env, uid, **body):
    r = env["adm"].post(f"/api/admin/users/{uid}", json=body)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- the first admin
def test_setup_works_once(env):
    from app import main

    who = {"username": "second", "display": "Sec Ond", "password": PW}
    c = Client(main.app)
    assert c.post("/api/auth/setup", json=who).status_code == 409
    assert not _is_in(c) and _sign_in("second")[1].status_code == 401


def test_what_is_open_to_this_computer_is_asked_for_by_its_own_name(env, monkeypatch):
    """Scripts on the computer itself may send a photo without signing in, under one of the computer's own names."""
    from app import main

    monkeypatch.delenv("GAC_ALLOWED_HOSTS", raising=False)  # set, it means that there is a proxy
    here, no_photo = Client(main.app, client=("127.0.0.1", 50000)), {"image": ("a.txt", b"no photo")}
    names = lambda host: {"Host": host, "Origin": f"http://{host}"}
    ask = lambda host: here.post("/api/scan", files=no_photo, headers=names(host)).status_code
    assert ask("cards.elsewhere.example") == 401 and ask("localhost:8765") not in (200, 401, 403)


# ---------------------------------------------------------------- passwords
def test_a_short_password_is_refused_wherever_one_is_set(env, person):
    c, un, uid = person
    assert _add(env, password="nine-char")[1].status_code == 422
    assert env["adm"].post(f"/api/admin/users/{uid}", json={"password": "nine-char"}).status_code == 422
    assert c.post("/api/me/password", json={"old": PW, "new": "nine-char"}).status_code == 422
    assert _sign_in(un)[1].status_code == 200


def test_a_new_password_needs_the_old_one(person):
    c, un, _ = person
    for old in ("not-the-old-one", "", None):
        assert c.post("/api/me/password", json={"old": old, "new": "another-pass-2"}).status_code == 422
    assert _sign_in(un)[1].status_code == 200
    assert c.post("/api/me/password", json={"old": PW, "new": "another-pass-2"}).status_code == 200


def test_guessing_at_many_names_from_one_computer_stops(env, monkeypatch):
    from app import auth

    monkeypatch.setattr(auth, "_fails", {})
    codes = [_sign_in(f"nobody{i}", "wrong-pass-12")[1].status_code for i in range(21)]
    assert codes == [401] * 20 + [429]
    assert _sign_in("rev", "temp-pass-1234")[1].status_code == 429  # whatever comes next from there


# ---------------------------------------------------------------- sessions
def test_the_page_scripts_can_not_read_the_sign_in(person):
    from app import auth

    r = _sign_in(person[1])[1]
    (mine,) = [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith(auth.COOKIE + "=")]
    assert "httponly" in mine.lower() and "samesite=lax" in mine.lower()


def test_signing_out_ends_the_session_on_the_server(person):
    """Not only in the browser: a copy of the cookie is worth nothing afterwards."""
    from app import auth, main

    c, copy = person[0], Client(main.app)
    copy.cookies.set(auth.COOKIE, c.cookies.get(auth.COOKIE))
    assert _is_in(copy)
    assert c.post("/api/auth/logout", json={}).status_code == 200
    assert not _is_in(copy)


def test_a_session_ends_at_its_end_time(person):
    from app import auth

    c, _, uid = person
    now = time.time()
    with auth.db() as d:
        d.execute("UPDATE sessions SET expires=?, last_active=? WHERE user_id=?", (now - 5, now, uid))
    assert not _is_in(c)


# ---------------------------------------------------------------- what an admin does to an account
def test_a_deactivated_person_is_out_at_once_and_stays_out(env, person):
    c, un, uid = person
    _set(env, uid, active=False)
    assert not _is_in(c) and _sign_in(un)[1].status_code == 401
    _set(env, uid, active=True)
    assert not _is_in(c), "the session from before does not come back to life"
    assert _sign_in(un)[1].status_code == 200


def test_a_session_of_a_deactivated_person_is_refused(person):
    """The account decides, on every request. It does not depend on somebody having cleared the session as well."""
    from app import auth

    c, _, uid = person
    with auth.db() as d:
        d.execute("UPDATE users SET active=0 WHERE id=?", (uid,))
    assert not _is_in(c)


def test_a_reset_by_an_admin_signs_the_person_out(env, person):
    c, un, uid = person
    _set(env, uid, password="reset-pass-3")
    assert not _is_in(c)
    assert _sign_in(un)[1].status_code == 401 and _sign_in(un, "reset-pass-3")[1].status_code == 200


def test_a_change_of_role_counts_from_the_next_click(env, person):
    c, _, uid = person
    # their own password first: with the one the admin gave them, an account may be held back for another reason
    assert c.post("/api/me/password", json={"old": PW, "new": "my-own-pass-4"}).status_code == 200
    seen = []
    for role in ("reviewer", "admin", "reviewer"):
        _set(env, uid, role=role)
        seen.append(c.get("/api/admin/users").status_code)
    assert seen == [403, 200, 403]


def test_admins_can_not_take_their_own_role_away(env):
    adm = env["adm"]
    me = adm.get("/api/me").json()["id"]
    assert adm.post(f"/api/admin/users/{me}", json={"role": "reviewer"}).status_code == 422
    assert adm.get("/api/admin/users").status_code == 200


# ---------------------------------------------------------------- every page
def test_browser_rules_come_with_every_page(env):
    from app import main

    for r in (env["adm"].get("/ui"), Client(main.app).get("/login"), env["rev"].get("/api/cards")):
        assert r.headers["x-content-type-options"] == "nosniff", r.url
        off = r.headers["permissions-policy"].replace(" ", "").split(",")
        assert {"microphone=()", "geolocation=()"} <= set(off), r.url
