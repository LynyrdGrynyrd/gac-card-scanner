"""Scan with phone: how long a code works, what a new code does, and what the phone is told at the end. Made-up data only."""

import io, socket, time
import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from PIL import Image
from test_r6_features import _free_port, _up

MIN = 60


@pytest.fixture
def phone(env, monkeypatch):
    from app import phone

    monkeypatch.setenv("PHONE_HOST", "127.0.0.1")
    monkeypatch.setattr(phone, "PORT", _free_port())
    yield phone
    phone.revoke_all()


@pytest.fixture
def clock(monkeypatch, phone):
    """phone.py's own clock, so nothing waits for real minutes."""

    class Clock:
        ahead = 0

        def time(self):
            return time.time() + self.ahead

        def sleep(self, s):
            time.sleep(s)

        def strftime(self, *a):
            return time.strftime(*a)

    c = Clock()
    monkeypatch.setattr(phone, "time", c)
    return c


@pytest.fixture(autouse=True)
def no_reading(env, monkeypatch):
    """The photos are not read: these tests are about the pairing. What goes into the queue is kept."""
    got = []

    async def enqueue(data, fname, **kw):
        if not data:
            return JSONResponse({"error": "File is empty."}, 422)
        got.append(kw)
        return {"job": f"J{len(got)}", "ahead": 0}

    monkeypatch.setattr(env["ui"], "enqueue_upload", enqueue)
    return got


def _photo():
    b = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(b, "JPEG")
    return b.getvalue()


def _start(env, phone, label="Expo", who="rev"):
    r = env[who].post("/api/phone/start", json={"batch_label": label})
    assert r.status_code == 200, r.text
    return r.json()


def _open(phone, j, pc=None):
    """Scan the code. pc: a phone that was connected before."""
    pc = pc or TestClient(phone.phone_app, base_url=f"http://127.0.0.1:{phone.PORT}")
    assert pc.get("/m?t=" + j["url"].split("t=")[1], follow_redirects=False).status_code == 303
    return pc


def _send(pc, phone, label=""):
    return _up(pc, phone, "", data=_photo(), label=label)


def _listening(phone):
    try:
        socket.create_connection(("127.0.0.1", phone.PORT), timeout=1).close()
        return True
    except OSError:
        return False


def test_each_photo_keeps_the_code_working_for_15_more_minutes(env, phone, clock):
    pc = _open(phone, _start(env, phone))
    for k in range(1, 5):
        clock.ahead = k * 14 * MIN
        phone._purge()
        r = _send(pc, phone)
        assert r.status_code == 200, (k, r.text)
        assert abs(r.json()["expires"] - (clock.time() + 15 * MIN)) < 5
        # the phone's cookies last as long as the code: without that the browser drops them after the first 15 minutes
        kept = r.headers.get_list("set-cookie")
        assert len(kept) == 2 and all(int(c.split("Max-Age=")[1].split(";")[0]) > 14.9 * MIN for c in kept), kept
        assert {c.split("=")[0] for c in kept} == {"gac_phone", "gac_phone_csrf"}
    assert abs(env["rev"].get("/api/phone/status").json()["expires"] - (clock.time() + 15 * MIN)) < 5
    clock.ahead += 16 * MIN  # and nothing arrived since
    assert _send(pc, phone).status_code == 401


def test_no_code_works_longer_than_four_hours(env, phone, clock, monkeypatch):
    pc = _open(phone, _start(env, phone))
    for k in range(1, 24):
        clock.ahead = k * 10 * MIN
        r = _send(pc, phone)
        assert r.status_code == 200, (k, r.text)
    assert abs(r.json()["expires"] - (time.time() + 240 * MIN)) < 10
    clock.ahead = 239 * MIN
    assert _send(pc, phone).status_code == 200
    clock.ahead = 241 * MIN
    assert _send(pc, phone).status_code == 401


def test_a_code_nobody_uses_still_ends_after_15_minutes(env, phone, clock):
    j = _start(env, phone)
    pc = _open(phone, j)
    assert _up(pc, phone, "", data=b"").status_code == 422  # not a photo: it adds no time
    assert pc.get("/m/api/state").status_code == 200
    clock.ahead = 16 * MIN
    assert _send(pc, phone).status_code == 401
    assert pc.get("/m?t=" + j["url"].split("t=")[1]).status_code == 403


def test_a_photo_that_arrives_after_stop_does_not_open_the_code_again(env, phone, monkeypatch):
    pc = _open(phone, _start(env, phone))
    before = env["ui"].enqueue_upload

    async def stopped_meanwhile(*a, **kw):
        env["rev"].post("/api/phone/stop", json={})
        return await before(*a, **kw)

    monkeypatch.setattr(env["ui"], "enqueue_upload", stopped_meanwhile)
    r = _send(pc, phone)
    assert r.status_code == 200 and "set-cookie" not in r.headers and not phone.TOKENS
    assert pc.get("/m/api/state").status_code == 401


def test_stop_ends_at_once(env, phone, clock):
    pc = _open(phone, _start(env, phone))
    assert _send(pc, phone).status_code == 200 and _listening(phone)
    assert env["rev"].post("/api/phone/stop", json={}).json()["listening"] is False
    time.sleep(0.6)
    assert not _listening(phone) and _send(pc, phone).status_code == 401


def test_the_phone_is_still_answered_for_a_few_minutes_after_the_end(env, phone, clock):
    """It used to get the browser's "can't be reached" page instead of being told to scan a new code."""
    pc = _open(phone, _start(env, phone))
    clock.ahead = 16 * MIN
    phone._purge()  # what the background thread does every few seconds
    time.sleep(0.6)  # a listener that was told to stop takes a moment
    assert not phone.TOKENS and _listening(phone)
    assert _send(pc, phone).status_code == 401
    r = pc.get("/m")
    assert r.status_code == 403 and "Scan the QR code again" in r.text
    clock.ahead = 21 * MIN
    phone._purge()
    time.sleep(0.6)
    assert not phone.running() and not _listening(phone)


def test_phone_mode_switched_off_closes_at_once_even_then(env, phone, clock):
    from app import auth

    _start(env, phone)
    clock.ahead = 16 * MIN
    phone._purge()
    assert phone.running()
    auth.set_setting("phone_mode_allowed", "0")
    try:
        phone._purge()
        assert not phone.running()
    finally:
        auth.set_setting("phone_mode_allowed", "1")
