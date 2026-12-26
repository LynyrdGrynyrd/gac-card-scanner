"""Scan with phone: how long a code works, what a new code does, and what the phone is told at the end. Made-up data only."""

import io, socket, time
import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from PIL import Image
from test_app import mk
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


def _card(env, batch, label, age=0):
    cid = mk(env["ui"], env["store"], first_name="Pho", last_name="Ned")
    env["ui"].set_meta(cid, batch=batch, batch_label=label)
    c = env["store"].connect()
    with c:
        c.execute("UPDATE cards SET created=? WHERE id=?", (time.time() - age, cid))
    c.close()


def test_a_new_code_with_the_same_name_goes_on_in_the_same_batch(env, phone, clock, no_reading):
    first = _start(env, phone, "Autumn Fair")
    pc = _open(phone, first)
    assert _send(pc, phone).status_code == 200
    again = _start(env, phone, "autumn fair ")  # while the first code is live: its photo may not be read yet
    assert again["batch"] == first["batch"]
    _card(env, first["batch"], "Autumn Fair")
    clock.ahead = 16 * MIN  # and after it has ended
    phone._purge()
    third = _start(env, phone, "Autumn Fair")
    assert third["batch"] == first["batch"]
    assert _send(_open(phone, third, pc), phone).status_code == 200
    assert [(k["batch"], k["batch_label"]) for k in no_reading] == [(first["batch"], "Autumn Fair")] * 2


def test_first_upload_survives_a_restart_before_any_card_is_read(env, phone, clock, tmp_path, monkeypatch):
    """Only the inbox and the recorded owner survive. Re-pairing must still find this user's batch for 12 hours."""
    ui = env["ui"]
    monkeypatch.setattr(ui, "INBOX", str(tmp_path))
    monkeypatch.setattr(phone, "start_server", lambda: "127.0.0.1")
    batch = _start(env, phone, "Friday Mixer")["batch"]
    uid = env["rev"].get("/api/me").json()["id"]
    ui._save_args("abcd1234abcd", {"batch": batch, "label": "Friday Mixer", "uid": uid})
    phone.revoke_all()
    assert _start(env, phone, "Friday Mixer")["batch"] != batch  # metadata without its photo
    ui._inbox_write("abcd1234abcd", ".bin", _photo())
    assert _start(env, phone, "Friday Mixer", who="adm")["batch"] != batch
    assert _start(env, phone, "Saturday Mixer")["batch"] != batch
    assert _start(env, phone, "friday mixer")["batch"] == batch
    phone.revoke_all()
    clock.ahead = 12 * 3600 + 1
    assert _start(env, phone, "Friday Mixer")["batch"] != batch


@pytest.mark.parametrize("name_on_phone", [False, True])
def test_another_persons_unread_batch_keeps_its_name_after_restart(
    env, phone, tmp_path, monkeypatch, no_reading, name_on_phone
):
    ui = env["ui"]
    monkeypatch.setattr(ui, "INBOX", str(tmp_path))
    monkeypatch.setattr(phone, "start_server", lambda: "127.0.0.1")
    first = _start(env, phone, "County Fair")["batch"]
    uid = env["rev"].get("/api/me").json()["id"]
    ui._inbox_write("abcd1234abcd", ".bin", _photo())
    ui._save_args("abcd1234abcd", {"batch": first, "label": "County Fair", "uid": uid})
    phone.revoke_all()
    second = _start(env, phone, "" if name_on_phone else "County Fair", who="adm")
    assert second["batch"] != first
    pc = _open(phone, second)
    assert _send(pc, phone, "County Fair" if name_on_phone else "").status_code == 200
    assert no_reading[-1]["batch_label"] == "County Fair (2)"
    assert _start(env, phone, "County Fair")["batch"] == first


def test_the_name_a_batch_got_from_the_scanner_counts_too(env, phone):
    _card(env, "B-desktop", "Spring Fair")  # made on the Scan page, so the phone's batch becomes "(2)"
    first = _start(env, phone, "Spring Fair")
    assert next(iter(phone.TOKENS.values()))["batch_label"] == "Spring Fair (2)"
    _card(env, first["batch"], "Spring Fair (2)")
    phone.TOKENS.clear()
    assert _start(env, phone, "Spring Fair")["batch"] == first["batch"]
    assert next(iter(phone.TOKENS.values()))["batch_label"] == "Spring Fair (2)"


def test_the_page_that_stayed_open_goes_on_in_its_batch(env, phone, clock, no_reading):
    """The new code was made without a name; the phone's page still sends the name of the batch it was filling."""
    first = _start(env, phone, "Lakeside Mixer")
    pc = _open(phone, first)
    assert _send(pc, phone, "Lakeside Mixer").status_code == 200
    _card(env, first["batch"], "Lakeside Mixer")
    clock.ahead = 16 * MIN
    phone._purge()
    second = _start(env, phone, "")
    assert second["batch"] != first["batch"]
    _open(phone, second, pc)
    assert _send(pc, phone, "Lakeside Mixer").status_code == 200
    assert no_reading[-1]["batch"] == first["batch"] and no_reading[-1]["batch_label"] == "Lakeside Mixer"


def test_another_name_typed_on_the_phone_starts_its_own_batch(env, phone, no_reading):
    """The batch that is there already keeps its name, so the cards of the new name must not go into it."""
    first = _start(env, phone, "Harbor Lunch")
    _card(env, first["batch"], "Harbor Lunch")
    second = _start(env, phone, "Harbor Lunch")
    assert second["batch"] == first["batch"]
    pc = _open(phone, second)
    assert _send(pc, phone, "Harbor Dinner").status_code == 200 and _send(pc, phone, "Harbor Dinner").status_code == 200
    one, two = no_reading
    assert one["batch"] == two["batch"] != first["batch"] and one["batch_label"] == "Harbor Dinner"
    rev = env["ui"].auth.db().execute("SELECT id FROM users WHERE username='rev'").fetchone()[0]
    owner = env["ui"].db().execute("SELECT user_id FROM batch_owners WHERE batch=?", (one["batch"],)).fetchone()
    assert owner and owner[0] == rev


def test_two_pages_with_two_names_fill_two_batches(env, phone, no_reading):
    """The first page still has a photo of the earlier event; the page of the new code goes on with the new event."""
    pc = _open(phone, _start(env, phone, "Morning Fair"))
    assert _send(pc, phone, "Morning Fair").status_code == 200
    _open(phone, _start(env, phone, "Evening Dinner"), pc)
    # no photo is read meanwhile, so there is no card yet that tells which batch has which name
    for name in ("Morning Fair", "Evening Dinner", "Evening Dinner", "Morning Fair", "Evening Dinner"):
        assert _send(pc, phone, name).status_code == 200
    ids = {}
    for k in no_reading:
        ids.setdefault(k["batch_label"], set()).add(k["batch"])
    assert set(ids) == {"Morning Fair", "Evening Dinner"} and all(len(x) == 1 for x in ids.values()), ids
    assert ids["Morning Fair"] != ids["Evening Dinner"]


def test_a_page_shows_the_name_of_its_code_when_it_is_opened_again(env, phone):
    """A photo kept from the earlier event went out with the new code, and the new page then showed the earlier event."""
    pc = _open(phone, _start(env, phone, "Morning Fair"))
    assert _send(pc, phone, "Morning Fair").status_code == 200
    _open(phone, _start(env, phone, "Evening Dinner"), pc)
    assert _send(pc, phone, "Morning Fair").status_code == 200
    assert pc.get("/m/api/state").json()["batch_label"] == "Evening Dinner"


def test_another_name_after_the_first_photo_is_another_batch_too(env, phone, no_reading):
    first = _start(env, phone, "Garden Brunch")
    _card(env, first["batch"], "Garden Brunch")
    pc = _open(phone, _start(env, phone, "Garden Brunch"))
    for name in ("Garden Brunch", "Garden Gala", "", "Garden Gala"):  # no name: the batch the phone is filling
        assert _send(pc, phone, name).status_code == 200
    one, *rest = no_reading
    assert one["batch"] == first["batch"] and {k["batch_label"] for k in rest} == {"Garden Gala"}
    assert len({k["batch"] for k in rest}) == 1 and rest[0]["batch"] != first["batch"]


def test_a_year_in_a_name_is_part_of_the_name(env, phone):
    first = _start(env, phone, "Annual Meeting (2026)")
    _card(env, first["batch"], "Annual Meeting (2026)")
    assert _start(env, phone, "Annual Meeting")["batch"] != first["batch"]
    assert next(iter(phone.TOKENS.values()))["batch_label"] == "Annual Meeting"


def test_other_people_and_old_batches_are_not_joined(env, phone, clock):
    first = _start(env, phone, "Winter Fair")
    _card(env, first["batch"], "Winter Fair", age=13 * 3600)  # the same event again, another day
    phone.TOKENS.clear()
    second = _start(env, phone, "Winter Fair")
    assert second["batch"] != first["batch"]
    _card(env, second["batch"], "Winter Fair (2)")
    phone.TOKENS.clear()
    other = _start(env, phone, "Winter Fair", who="adm")
    assert other["batch"] not in (first["batch"], second["batch"])
    assert next(iter(phone.TOKENS.values()))["batch_label"] == "Winter Fair (3)"
