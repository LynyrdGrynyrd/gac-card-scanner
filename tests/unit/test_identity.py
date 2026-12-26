"""2026-12: who is who. Initials are no longer taken for a person: the program's own signatures (AI, API, SYS) are nobody's
initials, a batch without an owner is settled once, and phone batches belong to a user number. Also the password reset on
the command line, the phone listener's address, codes with special characters, and the public demo's limit."""

import os, threading, time, types, uuid
import pytest
from conftest import Client
from test_app import mk

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMG = open(os.path.join(ROOT, "tests", "cards", "card1_left.jpg"), "rb").read()
PW = "made-up-pass-1"


def _add(display, initials=None, role="reviewer", pw=PW):
    from app import auth

    un = "id." + uuid.uuid4().hex[:8]
    return auth.create_user(un, display, pw, role, initials), un


def _user(uid):
    from app import auth

    return dict(auth.db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())


def _sign_in(un, pw=PW):
    from app import main

    c = Client(main.app)
    r = c.post("/api/auth/login", json={"username": un, "password": pw})
    assert r.status_code == 200, r.text
    return c


# ---- the program's own signatures
def test_nobody_gets_the_programs_own_initials(env):
    """'Andrew Ingram' got the initials AI, and the audit log listed the AI double-check's work under his user name."""
    ui, adm = env["ui"], env["adm"]
    uid, un = _add("Andrew Ingram")
    assert _user(uid)["initials"] == "AI2"
    for ini in ("ai", "API", "Sys", "system"):
        with pytest.raises(ValueError, match="scanner itself"):
            _add("Some Body", initials=ini)
    cid = mk(ui, env["store"], first_name="Sig", last_name="Nature")
    ui.log(cid, "AI", "ai_checked", detail={"changed": {}, "applied": True, "seconds": 1})
    row = next(
        r for r in adm.get("/api/admin/audit?limit=50").json() if r["card"] == cid and "scanned" not in r["what"]
    )
    assert row["who"] == "AI"


def test_a_person_who_has_them_already_gets_a_number(env):
    from app import auth

    uid, un = _add("Ada Ivers", initials="ZQ7")
    with auth.db() as c:
        c.execute("UPDATE users SET initials='AI' WHERE id=?", (uid,))  # as an older version gave them
        auth._dedupe_initials(c)
    assert _user(uid)["initials"].startswith("AI") and _user(uid)["initials"] != "AI"
    ev = auth.db().execute("SELECT event FROM auth_log WHERE username=? ORDER BY id DESC", (un,)).fetchone()[0]
    assert ev.startswith("initials changed from AI to AI") and "scanner itself" in ev


def test_cards_from_the_script_address_have_no_batch_and_are_for_admins(env, monkeypatch):
    """/api/scan knows no person: its cards belong to nobody, not to someone with the initials API."""
    from app import main

    ui, adm, rev = env["ui"], env["adm"], env["rev"]
    monkeypatch.setattr(
        ui, "scan_limited", lambda *a, **k: {"engine": "t", "text": "", "fields": {"first_name": "Script"}}
    )
    cid = main._ingest(IMG, "tesseract")
    m = ui.meta(cid)
    assert m["batch"] is None and m["sha256"] and m["filename"] == "api-scan.jpg"
    assert ui.history(cid)[0]["reviewer"] == "API"
    assert adm.get(f"/api/cards/{cid}").status_code == 200 and rev.get(f"/api/cards/{cid}").status_code == 404
    assert "__none__" in {b["batch"] for b in adm.get("/api/batches").json()}


# ---- batches and cards without an owner
def _old_batch(env, by, ts=None):
    """A batch from before v0.4.3: only the initials in the history say who scanned it."""
    ui = env["ui"]
    b = "idold" + uuid.uuid4().hex[:6]
    cid = mk(ui, env["store"], first_name="Old", last_name="Batch", by=by)
    ui.set_meta(cid, batch=b, batch_label=b)
    if ts:
        with ui.db() as c:
            c.execute("UPDATE card_history SET ts=? WHERE card_id=?", (ts, cid))
            c.execute("UPDATE cards SET created=? WHERE id=?", (ts, cid))
    return b, cid


def test_an_old_batch_is_settled_once(env):
    """The repair ran at every start: a batch nobody owned went to whoever had the same initials by then."""
    ui = env["ui"]
    uid, un = _add("Quinn Vale", initials="QV")
    mine, _ = _old_batch(env, "QV")
    nobody, cid = _old_batch(env, "ZZ9")
    with ui.db() as c:
        ui._migrate_batch_owners(c)
    assert ui.batch_owner_id(mine) == uid and ui.batch_owner_id(nobody) == 0
    later, un2 = _add("Zed Zimmer", initials="ZZ9")
    with ui.db() as c:
        ui._migrate_batch_owners(c)  # the next start
    u2, c2 = _user(later), _sign_in(un2)
    assert ui.batch_owner_id(nobody) == 0 and nobody not in ui.own_batches(u2)
    assert c2.get(f"/api/cards/{cid}").status_code == 404
    assert ui._batch_refused(nobody, u2) and not ui._batch_refused(mine, _user(uid))
    assert env["adm"].get(f"/api/cards/{cid}").status_code == 200
    files = {"image": ("a.jpg", IMG, "image/jpeg")}
    r = c2.post("/api/jobs", files=files, data={"batch": nobody, "batch_label": nobody})  # nor can it be taken over
    assert r.status_code == 403 and r.json()["need"] == "not_your_batch"


def test_nothing_is_merged_into_a_batch_of_nobody(env):
    """A merge edits the card it goes into; user number 0 must not read as 'no owner, so no objection', for admins too."""
    from app import auth

    ui, st = env["ui"], env["store"]
    b = "idnob" + uuid.uuid4().hex[:6]
    two = [mk(ui, st, first_name="Nell", last_name="Obody", email="nell@obody.example", by="ZX7") for _ in range(2)]
    for cid in two:
        ui.set_meta(cid, batch=b, batch_label=b)
    with ui.db() as c:
        ui._migrate_batch_owners(c)
    assert ui.batch_owner_id(b) == 0
    new, old = (st.get(cid) for cid in reversed(two))
    admin = next(u for u in auth.list_users() if u["role"] == "admin")
    r = ui.merge_refusal(new, new["fields"], old, admin)
    assert r and r["need"] == "merge_other_user" and "no known owner" in r["error"]
    # so the page doesn't offer it, and names nobody as the owner
    twins = env["adm"].get(f"/api/cards/{two[1]}").json()["dupes"]["queue"]
    assert [x["can_same"] for x in twins if x["card_id"] == two[0]] == [False]
    row = next(x for x in env["adm"].get("/api/batches").json() if x["batch"] == b)
    assert not row["own"] and not row.get("owner")


def test_same_is_offered_only_in_your_own_batch(env):
    """An admin got a "Same" button in a reviewer's batch, and it always failed."""
    ui, st = env["ui"], env["store"]
    b = "idsame" + uuid.uuid4().hex[:6]
    uid, un = _add("Sam Same", initials="SX8")
    two = [mk(ui, st, first_name="Sal", last_name="Twin", email="sal@twin.example", by="SX8") for _ in range(2)]
    for cid in two:
        ui.set_meta(cid, batch=b, batch_label=b)
    ui.claim_batch(b, _user(uid))
    for c, offered in ((_sign_in(un), True), (env["adm"], False)):
        q = c.get(f"/api/cards/{two[1]}").json()["dupes"]["queue"]
        assert [x["can_same"] for x in q if x["card_id"] == two[0]] == [offered]


def test_an_account_made_after_the_scan_is_somebody_else(env):
    ui = env["ui"]
    b, cid = _old_batch(env, "ZY8", ts=time.time() - 3 * 86400)
    alone = mk(ui, env["store"], first_name="No", last_name="Batch", by="ZY8")
    with ui.db() as c:
        c.execute("UPDATE card_meta SET batch=NULL WHERE card_id=?", (alone,))
        c.execute("UPDATE cards SET created=? WHERE id=?", (time.time() - 3 * 86400, alone))
    uid, un = _add("Zoe Yates", initials="ZY8")
    with ui.db() as c:
        ui._migrate_batch_owners(c)
    c2 = _sign_in(un)
    assert ui.batch_owner_id(b) == 0 and c2.get(f"/api/cards/{cid}").status_code == 404
    assert c2.get(f"/api/cards/{alone}").status_code == 404  # a card with no batch goes by initials: same rule
    now = mk(ui, env["store"], first_name="Own", last_name="Card", by="ZY8")
    with ui.db() as c:
        c.execute("UPDATE card_meta SET batch=NULL WHERE card_id=?", (now,))
    assert c2.get(f"/api/cards/{now}").status_code == 200


def test_a_phone_batch_belongs_to_the_user_number(env, monkeypatch):
    """Phone batches had no owner until the next start: who owned them was worked out from the initials."""
    from app import auth, phone

    ui = env["ui"]
    auth.set_setting("phone_mode_allowed", "1")
    monkeypatch.setattr(phone, "start_server", lambda: "127.0.0.1")
    b = env["rev"].post("/api/phone/start", json={}).json()["batch"]
    try:
        me = env["rev"].get("/api/me").json()
        r = ui.db().execute("SELECT user_id FROM batch_owners WHERE batch=?", (b,)).fetchone()
        assert r and r[0] == me["id"]
    finally:
        phone.revoke_all()


# ---- the command line
def _reset(monkeypatch, capsys, un, *typed):
    from app import admin

    it = iter(typed)
    monkeypatch.setattr(admin.getpass, "getpass", lambda *a: next(it))
    return admin.main(["reset-password", un]), capsys.readouterr().out


def test_command_line_reset_does_what_the_admin_button_does(env, monkeypatch, capsys):
    """It took a 1-character password and left everyone who was signed in with the old one signed in."""
    uid, un = _add("Cora Line")
    c = _sign_in(un)
    code, out = _reset(monkeypatch, capsys, un, "x", "x")
    assert code == 1 and "at least 10 characters" in out and c.get("/api/me").status_code == 200
    new = "another-pass-2"
    assert _reset(monkeypatch, capsys, un.upper(), new, new)[0] == 0
    assert c.get("/api/me").status_code == 401
    assert _user(uid)["must_change"] == 1  # as with the button: whoever typed it is not always the person
    _sign_in(un, new)


def test_command_line_reset_lifts_the_wrong_password_lock(env, monkeypatch, capsys):
    """The count of wrong passwords is in the running app, which a command in another window can't reach."""
    from app import auth, main

    uid, un = _add("Lock Out")
    c = Client(main.app)
    sign_in = lambda pw: c.post("/api/auth/login", json={"username": un, "password": pw}).status_code
    try:
        assert [sign_in("wrong-password") for _ in range(6)] == [401] * 5 + [429] and sign_in(PW) == 429
        monkeypatch.setattr(auth, "_clear_fails", lambda un_: None)  # the command has its own, empty count
        assert _reset(monkeypatch, capsys, un, "another-pass-2", "another-pass-2")[0] == 0
        monkeypatch.undo()
        assert sign_in(PW) == 401 and sign_in("another-pass-2") == 200
    finally:
        auth._clear_fails(un)


def test_command_line_reset_leaves_a_deactivated_person_out(env, monkeypatch, capsys):
    from app import auth

    uid, un = _add("Left Office")
    with auth.db() as c:
        c.execute("UPDATE users SET active=0 WHERE id=?", (uid,))
    before = _user(uid)
    code, out = _reset(monkeypatch, capsys, un)  # said before any password is asked for
    assert code == 1 and "deactivated" in out and _user(uid) == before
    n = auth.db().execute("SELECT COUNT(*) FROM auth_log").fetchone()[0]
    code, out = _reset(monkeypatch, capsys, "nobody.here")
    assert code == 1 and "No such user" in out
    assert auth.db().execute("SELECT COUNT(*) FROM auth_log").fetchone()[0] == n


def test_command_line_list_shows_every_account(env, capsys):
    """It stopped after the first account, so a leftover sign-in went unnoticed."""
    from app import admin, auth

    uid, un = _add("Last Account")
    assert admin.main(["list"]) == 0
    names = [line.split()[0] for line in capsys.readouterr().out.splitlines()]
    assert un in names and names == [u["username"] for u in auth.list_users()] and len(names) > 1


def test_command_line_new_admin_with_a_short_password(env, monkeypatch, capsys):
    from app import admin

    monkeypatch.setattr(admin.getpass, "getpass", lambda *a: "short")
    assert admin.main(["create-admin", "cl.admin", "Clio Admin"]) == 1
    assert "at least 10 characters" in capsys.readouterr().out
    assert admin.main(["create-admin"]) == 1 and admin.main(["reset-password"]) == 1  # no name: the help text


# ---- phone mode
def test_codes_with_special_characters_are_refused_politely(env, monkeypatch):
    """hmac.compare_digest takes text only when it is plain English: 'é' in a code gave an error page."""
    from fastapi.testclient import TestClient
    from app import auth, phone

    auth.set_setting("phone_mode_allowed", "1")
    monkeypatch.setattr(phone, "start_server", lambda: "127.0.0.1")
    tok = env["rev"].post("/api/phone/start", json={}).json()["url"].split("t=")[1]
    try:
        pc = TestClient(phone.phone_app, base_url="http://127.0.0.1:8766")
        assert pc.get("/m", params={"t": "café…"}).status_code == 403
        assert pc.get("/m", params={"t": tok}).status_code == 200  # the code itself still works
        up = lambda csrf: pc.post(
            "/m/api/upload",
            files={"image": ("a.jpg", b"x", "image/jpeg")},
            headers={"Origin": "http://127.0.0.1:8766", "X-CSRF-Token": csrf},
        )
        r = up("café".encode("latin-1"))
        assert r.status_code == 403 and "Security token" in r.json()["error"]
        pc.cookies.clear()
        r = pc.get("/m/api/state", headers={"Cookie": (phone.COOKIE + "=café").encode("latin-1")})
        assert r.status_code == 401
        r = env["rev"].post("/api/cards-bulk", json={"ids": []}, headers={"X-CSRF-Token": "café".encode("latin-1")})
        assert r.status_code == 403 and r.json()["need"] == "reload"
    finally:
        phone.revoke_all()


@pytest.fixture
def listeners(monkeypatch):
    """phone.start_server with a stand-in for the web server, so the test needs neither a port nor a second network."""
    import uvicorn
    from app import phone

    made = []

    class Server:
        def __init__(self, cfg):
            self.host, self.started, self.should_exit = cfg.host, False, False
            made.append(self)

        def run(self):
            self.started = True
            while not self.should_exit:
                time.sleep(0.01)

    monkeypatch.delenv("PHONE_HOST", raising=False)
    monkeypatch.setattr(uvicorn, "Server", Server)
    net = types.SimpleNamespace(ips=["192.168.1.20"], made=made, phone=phone)
    monkeypatch.setattr(phone, "lan_candidates", lambda: list(net.ips))
    phone.stop_server()
    yield net
    phone.stop_server()


def test_the_phone_code_follows_the_computer_to_another_network(listeners):
    """The listener kept the address it started with, so the QR code pointed to one that no longer worked."""
    n, phone = listeners, listeners.phone
    assert phone.start_server() == "192.168.1.20" and phone.start_server() == "192.168.1.20" and len(n.made) == 1
    n.ips = ["10.0.0.7", "192.168.1.20"]  # a second network: phones paired on the first one keep working
    assert phone.start_server() == "192.168.1.20" and len(n.made) == 1
    n.ips = ["10.0.0.7"]
    assert phone.start_server() == "10.0.0.7"
    assert [s.host for s in n.made] == ["192.168.1.20", "10.0.0.7"]
    assert n.made[0].should_exit and not n.made[1].should_exit and phone.running()


def test_the_new_listener_still_closes_by_itself(listeners, monkeypatch):
    """The thread that closes the listener after the last code belongs to one listener, so a new one brings its own."""
    n, phone = listeners, listeners.phone
    naps = threading.Semaphore(0)
    monkeypatch.setattr(phone, "time", types.SimpleNamespace(time=time.time, sleep=lambda s: naps.acquire(timeout=5)))
    phone.TOKENS.clear()
    phone.start_server()
    n.ips = ["10.0.0.7"]
    phone.start_server()
    for _ in range(4):
        naps.release()
    end = time.time() + 5
    while phone.running() and time.time() < end:
        time.sleep(0.02)
    assert not phone.running() and all(s.should_exit for s in n.made)


# ---- public demo
def test_many_demo_uploads_at_once_stop_at_the_limit(env, monkeypatch):
    """The limit was read when an upload arrived, before the others that arrived with it counted: 8 of 8 got in with room
    for 2."""
    from app import demo, formats

    ui, store = env["ui"], env["store"]
    there = store.db().execute("SELECT COUNT(*) FROM cards").fetchone()[0]
    with ui.JLOCK:
        others = dict(ui.JOBS)
        ui.JOBS.clear()
    monkeypatch.setenv("GAC_DEMO", "1")
    monkeypatch.setenv("GAC_DEMO_MAX_CARDS", str(there + 2))
    monkeypatch.setattr(ui.POOL, "submit", lambda *a, **k: None)  # they stay in line
    monkeypatch.setattr(ui, "_check_image", lambda data: None)
    gate = threading.Barrier(8)
    monkeypatch.setattr(formats, "prepare_for_ocr", lambda d: gate.wait(20) and d or d)  # all 8 past the first check
    got = []

    def send(i):
        got.append(ui._enqueue_one(b"photo %d" % i, f"p{i}.jpg", "auto", "", "", "", "DEMO", None))

    try:
        ts = [threading.Thread(target=send, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        refused = [r for r in got if not isinstance(r, dict)]
        assert len(got) == 8 and len(refused) == 6 and all(r.status_code == 429 for r in refused)
        assert demo.capacity_left() == 0
    finally:
        with ui.JLOCK:
            mine = list(ui.JOBS)
            ui.JOBS.clear()
            ui.JOBS.update(others)
        for jid in mine:
            ui._inbox_clear(jid)


def test_the_script_address_is_off_in_the_demo(monkeypatch):
    """/api/scan makes its card without a line to count, so many at once would pass the limit; no page uses it."""
    from app import demo

    monkeypatch.setenv("GAC_DEMO", "1")
    req = types.SimpleNamespace(url=types.SimpleNamespace(path="/api/scan"), method="POST", headers={})
    assert demo.refuse(req).status_code == 403


# ---- small things
def test_one_card_two_cards(env):
    ui = env["ui"]
    assert [f"{n} {ui._s(n, 'card')}" for n in (0, 1, 2)] == ["0 cards", "1 card", "2 cards"]


def test_the_signature_comes_from_the_sign_in(env):
    """The pages sent the reviewer's initials with each save, and the server has long ignored them; now they don't."""
    ui, rev = env["ui"], env["rev"]
    cid = mk(ui, env["store"], first_name="Sig", last_name="Ned")
    r = rev.post(
        f"/api/cards/{cid}", json={"fields": env["store"].get(cid)["fields"] | {"title": "CEO"}, "reviewer": "ZZ"}
    )
    assert r.status_code == 200, r.text
    me = rev.get("/api/me").json()["initials"]
    assert [h["reviewer"] for h in ui.history(cid) if h["action"] == "edited"] == [me] != ["ZZ"]


def test_dialogs_and_messages_import_no_page():
    """ui/toast.js imported the header, which imports every page. The header registers its Undo with it instead."""
    import glob, re

    ui = os.path.join(ROOT, "app", "static", "ui", "ui")
    files = glob.glob(os.path.join(ui, "*.js"))
    bad = [
        (os.path.basename(p), m)
        for p in files
        for m in re.findall(r'^import .* from "([^"]+)"', open(p, encoding="utf-8").read(), re.M)
        if not m.startswith(("./", "../core/"))
    ]
    assert files and not bad, bad


def test_benchmark_photos_come_from_the_category(tmp_path, monkeypatch, capsys):
    """The script read its titles from a file that was never in the repository, so it stopped at its first line. The list
    comes from Wikimedia Commons now. Made-up answers here; nothing is downloaded."""
    import importlib.util, io, json, urllib.error, urllib.parse, urllib.request

    spec = importlib.util.spec_from_file_location("fetch_commons", os.path.join(ROOT, "bench", "fetch_commons.py"))
    fc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fc)
    assert os.path.normpath(fc.OUT) == os.path.join(ROOT, "bench", "real")  # git-ignored: real people's cards
    page = lambda n: {
        "title": f"File:Card {n}.jpg",
        "imageinfo": [
            {
                "thumburl": f"https://upload.example/{n}.jpg",
                "url": "https://upload.example/big.jpg",
                "descriptionurl": f"https://commons.example/{n}",
                "extmetadata": {"LicenseShortName": {"value": "CC0"}},
            }
        ],
    }
    asked = []

    def urlopen(req, timeout):
        u = req.full_url
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(u).query))
        if "upload.example" in u:
            if u.endswith("/2.jpg"):
                raise urllib.error.HTTPError(u, 404, "Not Found", {}, None)
            return io.BytesIO(b"photo " + u.encode())
        asked.append(q)
        part = [{"1": page(1), "9": {"title": "File:Later.jpg"}}, {"2": page(2), "3": page(3)}]["gcmcontinue" in q]
        a = {"query": {"pages": part}} | (
            {} if "gcmcontinue" in q else {"continue": {"gcmcontinue": "x", "continue": "-"}}
        )
        return io.BytesIO(json.dumps(a).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    (tmp_path / "wc_04.jpg").write_bytes(b"from before")
    assert fc.main(str(tmp_path)) == 0
    src = json.loads((tmp_path / "SOURCES.json").read_text())
    assert asked[0]["gcmtitle"] == "Category:Business cards" and len(asked) == 2
    assert {k: v["title"] for k, v in src.items()} == {"wc_05.jpg": "File:Card 1.jpg", "wc_06.jpg": "File:Card 3.jpg"}
    assert src["wc_05.jpg"]["license"] == "CC0" and (tmp_path / "wc_04.jpg").read_bytes() == b"from before"
    assert "FAIL File:Card 2.jpg" in capsys.readouterr().err
    assert fc.main(str(tmp_path)) == 0 and len(list(tmp_path.glob("wc_*"))) == 3  # again: nothing twice

    def busy(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 429, "Too many requests", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", busy)
    assert fc.main(str(tmp_path)) == 1 and "Try again later" in capsys.readouterr().err
    assert json.loads((tmp_path / "SOURCES.json").read_text()) == src
