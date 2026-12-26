"""2026-12: a backup and a forgotten admin password from the desktop app itself, and the line that says a new version is out.
The window is packaging/recovery.html + launcher.Recovery (in a browser: tests/e2e/test_recovery_window.py)."""

import importlib.util, json, os, re, sqlite3, subprocess, sys, threading, time, types
import pytest
from app import backup, recovery, restore, updates
from conftest import Client
from test_backups import Box, box, ids, scan, sql  # noqa: F401 (box is a fixture)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PW = "first-pass-12"


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


def launcher():
    spec = importlib.util.spec_from_file_location("launcher", os.path.join(ROOT, "packaging", "launcher.py"))
    L = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(L)
    return L


# ---------------------------------------------------------------- restore
def test_the_backup_is_put_back_at_the_next_start_and_only_once(box):  # noqa: F811
    p = box.make()
    scan(box.db, 4, 5)
    assert [(b["path"], b["cards"]) for b in recovery.backups()] == [(p, 3)] and recovery.backups()[0]["size"] > 0
    recovery.request_restore(p, box.data)
    assert ids(box.db) == [1, 2, 3, 4, 5]  # only asked for: the scanner is still running
    r = recovery.apply_request(box.data)
    assert r["ok"] and "Restored 3 cards" in r["message"] and ids(box.db) == [1, 2, 3]
    assert ids(os.path.join(r["safety_copy"], "cards.db")) == [1, 2, 3, 4, 5]
    scan(box.db, 6)
    assert recovery.apply_request(box.data) is None and ids(box.db) == [1, 2, 3, 6]


def test_a_restore_that_fails_is_not_tried_again(box):  # noqa: F811
    p = box.make()
    scan(box.db, 4)
    recovery.request_restore(p, box.data)
    os.remove(p)  # e.g. on a USB drive that is not connected any more
    before = box.tree()
    r = recovery.apply_request(box.data)
    assert not r["ok"] and "no backup file" in r["message"]
    assert recovery.apply_request(box.data) is None
    before.pop(recovery.REQUEST)
    assert box.tree() == before


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"archive": 5}'])
def test_a_damaged_request_changes_nothing(box, text):  # noqa: F811
    box.put(recovery.REQUEST, text)
    r = recovery.apply_request(box.data)
    assert not r["ok"] and "choose it again" in r["message"] and ids(box.db) == [1, 2, 3]
    assert recovery.apply_request(box.data) is None


def test_a_backup_that_can_not_be_used_is_refused_before_the_scanner_closes(box, tmp_path):  # noqa: F811
    p = box.make()
    with open(p, "rb") as fh:
        body = fh.read()
    half = str(tmp_path / "half.tgz")
    with open(half, "wb") as fh:
        fh.write(body[: len(body) // 2])
    empty = Box(tmp_path / "other")
    with pytest.raises(restore.RestoreError, match="damaged"):
        recovery.request_restore(half, box.data)
    sql(empty.db, "DELETE FROM cards")
    with pytest.raises(restore.RestoreError, match="no cards"):
        recovery.request_restore(empty.make(), box.data)
    with pytest.raises(restore.RestoreError):
        recovery.request_restore(str(tmp_path / "gone.tgz"), box.data)
    assert not os.path.exists(os.path.join(box.data, recovery.REQUEST))
    assert recovery.backup_file(str(half))["cards"] in (3, None) and recovery.backup_file(p)["cards"] == 3


def test_opened_again_before_the_old_one_has_ended(box, monkeypatch):  # noqa: F811
    """'The scanner closes now. Open it again': people are quicker than the app that is closing."""
    recovery.request_restore(box.make(), box.data)
    scan(box.db, 4)
    held, go = threading.Event(), threading.Event()

    def old():
        with restore._stopped(box.data, "?"):
            held.set()
            go.wait(20)

    t = threading.Thread(target=old)
    t.start()
    held.wait(20)
    threading.Timer(0.6, go.set).start()
    assert recovery.apply_request(box.data)["ok"] and ids(box.db) == [1, 2, 3]
    t.join()
    held.clear(), go.clear()
    t = threading.Thread(target=old)  # one that stays: said, and nothing is touched
    t.start()
    held.wait(20)
    monkeypatch.setattr(recovery, "WAIT", 0.3)
    recovery.request_restore(recovery.backups()[0]["path"], box.data)
    r = recovery.apply_request(box.data)
    go.set()
    t.join()
    assert not r["ok"] and "still running" in r["message"]


def test_the_app_opened_twice(box):  # noqa: F811
    """Nothing appears while the app waits for the old copy, so people click the icon again. The second copy then said that
    the backup was not put back, although the first one had done it."""
    recovery.request_restore(box.make(), box.data)
    scan(box.db, 4)
    with restore._stopped(box.data, "?"):
        threading.Timer(0.6, os.remove, [os.path.join(box.data, recovery.REQUEST)]).start()  # the first copy takes it
        t = time.monotonic()
        assert recovery.apply_request(box.data) is None and time.monotonic() - t < recovery.WAIT / 2
    assert ids(box.db) == [1, 2, 3, 4]  # left to the first copy


def test_a_restore_that_was_cut_off_is_finished_and_said(box, monkeypatch):  # noqa: F811
    recovery.request_restore(box.make(), box.data)
    scan(box.db, 4)

    def cut(*a):
        raise KeyboardInterrupt

    monkeypatch.setattr(restore, "_done", cut)
    with pytest.raises(KeyboardInterrupt):
        recovery.apply_request(box.data)
    monkeypatch.undo()
    r = recovery.apply_request(box.data)
    assert r["ok"] and "Restored 3 cards" in r["message"] and ids(box.db) == [1, 2, 3]


def test_the_request_is_in_no_backup(box):  # noqa: F811
    assert recovery.REQUEST in backup.SKIP_FILES
    recovery.request_restore(box.make(), box.data)
    old = box.tree()
    r = restore.restore_backup(box.make(), box.data)
    assert r["ok"] and box.tree()[recovery.REQUEST] == old[recovery.REQUEST]  # neither moved aside nor replaced


# ---------------------------------------------------------------- passwords
def _add(name, role="admin"):
    from app import auth

    un = re.sub(r"\W+", ".", name.lower())
    return auth.create_user(un, name, PW, role), un


def _try(un, pw):
    from app import main

    c = Client(main.app)
    return c, c.post("/api/auth/login", json={"username": un, "password": pw}).status_code


def test_reset_at_the_computer(env):
    from app import auth

    uid, un = _add("Rita Recover")
    c, code = _try(un, PW)
    assert code == 200 and {"username": un, "display": "Rita Recover"} in recovery.admins()
    pw = recovery.reset_password(un)
    assert re.fullmatch(r"[a-z2-9]{4}(-[a-z2-9]{4}){2}", pw) and recovery.reset_password(un) != pw
    pw = recovery.reset_password(un)
    assert c.get("/api/me").status_code == 401  # whoever was signed in is out
    assert _try(un, PW)[1] == 401
    c, code = _try(un, pw)
    assert code == 200 and c.get("/api/me").json()["must_change"] == 1
    rows = [r["event"] for r in auth.db().execute("SELECT event FROM auth_log WHERE username=? ORDER BY id", (un,))]
    assert rows.count("password reset on the scanner computer") == 3
    log = env["adm"].get("/api/admin/audit", params={"q": "reset on the scanner computer"})
    assert un in log.text  # the real admin sees it


def test_reset_offers_only_admins_who_may_sign_in(env):
    from app import auth

    uid, gone = _add("Gone Admin")
    with auth.db() as c:
        c.execute("UPDATE users SET active=0 WHERE id=?", (uid,))
    _, rev = _add("Rob Reviewer", "reviewer")
    names = {a["username"] for a in recovery.admins()}
    assert names and not names & {gone, rev}
    with pytest.raises(ValueError, match="deactivated"):
        recovery.reset_password(gone)
    with pytest.raises(ValueError, match="No such user"):
        recovery.reset_password("nobody.here")


def test_a_reset_without_its_log_line_does_not_happen(env, monkeypatch):
    from app import auth

    uid, un = _add("Lena Logged")
    c, _ = _try(un, PW)
    monkeypatch.setattr(auth, "alog", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        recovery.reset_password(un)
    monkeypatch.undo()
    assert c.get("/api/me").status_code == 200 and _try(un, PW)[1] == 200


# ---------------------------------------------------------------- the window
class Window:
    def __init__(self, url=None, html=None, **kw):
        self.url, self.html, self.exposed, self.gone, self.shown = url, html, {}, 0, 0
        self.events = types.SimpleNamespace(closed=[])

    def expose(self, *fs):
        self.exposed.update({f.__name__: f for f in fs})

    def destroy(self):
        self.gone += 1
        for f in self.events.closed:
            f()

    def show(self):
        self.shown += 1

    restore = lambda self: None


# pywebview adds with +=; a list takes a list
class Closed(list):
    def __iadd__(self, f):
        self.append(f)
        return self


@pytest.fixture
def web(monkeypatch):
    """Stands in for pywebview -> the windows that were made."""
    made = []

    def create_window(title, url=None, html=None, **kw):
        w = Window(url, html)
        w.events.closed = Closed()
        made.append(w)
        return w

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(create_window=create_window))
    return made


def test_nothing_of_it_has_a_web_address():
    """The reset asks for no password, so it may only be reached from the window on this computer."""
    from app import main, phone

    def addresses(router):
        for r in router.routes:
            yield from [r.path] if hasattr(r, "path") else addresses(r.original_router)

    paths = {*addresses(main.app), *addresses(phone.phone_app)}
    assert "/api/auth/login" in paths  # the list is complete
    assert [p for p in paths if re.search(r"recover|restore|backup", p)] == ["/api/admin/backup-status"]
    L = launcher()
    assert L.Api.PAGE == ("save_file", "pick_folder", "open_url")  # what the scanner's own page can call
    assert not set(L.Api.PAGE) & set(L.Recovery.FOR_WINDOW)
    for dp, _, fs in os.walk(os.path.join(ROOT, "app", "static")):
        assert "recovery.html" not in fs
    assert '"packaging", "recovery.html"' in read("packaging", "gac.spec")  # it is in the installed app


def test_the_window_asks_and_the_scanner_closes(box, web, monkeypatch):  # noqa: F811
    L = launcher()
    p = box.make()
    monkeypatch.setattr(recovery, "admins", lambda: [{"username": "ada", "display": "Ada"}])
    rec = L.Recovery(box.data)
    rec.main = web_main = Window()
    web_main.events.closed = Closed([rec.close])
    rec.open()
    rec.open()  # a second click in the menu shows the one that is there
    assert len(web) == 1 and web[0].shown == 1 and set(web[0].exposed) == set(L.Recovery.FOR_WINDOW)
    call = web[0].exposed
    o = json.loads(json.dumps(call["overview"]()))  # as pywebview hands it to the window
    assert [b["path"] for b in o["backups"]] == [p] and o["admins"][0]["username"] == "ada" and o["folder"] == box.bk
    assert "damaged" in call["restore"](__file__)["error"] and not web_main.gone
    rec.CLOSE_AFTER = 0.05
    assert call["restore"](p) == {"ok": True} and os.path.exists(os.path.join(box.data, recovery.REQUEST))
    for _ in range(100):
        if web[0].gone:
            break
        time.sleep(0.05)
    assert web_main.gone == 1 and web[0].gone == 1
    rec.open()
    assert len(web) == 2  # closed windows are not brought back


def test_the_window_when_the_scanner_did_not_start(box, web, monkeypatch):  # noqa: F811
    """The database may be damaged or in the middle of a restore, so it is not opened; the backups are offered all the same."""
    L = launcher()
    p = box.make()
    monkeypatch.setattr(recovery, "admins", lambda: pytest.fail("the database was opened"))
    rec = L.Recovery(box.data, started=False)
    rec.open("The scanner could not start", "file is <b>not</b> a database {{TITLE}}")
    assert "file is &lt;b&gt;not&lt;/b&gt; a database {{TITLE}}" in web[0].html
    o = web[0].exposed["overview"]()
    assert [b["path"] for b in o["backups"]] == [p] and o["admins"] == []
    rec.close_scanner()
    assert web[0].gone == 1


def test_the_backups_are_offered_when_the_accounts_can_not_be_read(box, web):  # noqa: F811
    """A database that is damaged in one place: the scanner starts, but nobody can sign in. The window stayed empty."""
    from app import store

    p = box.make()
    c = sqlite3.connect(box.db)
    page, size = c.execute("SELECT rootpage FROM sqlite_master WHERE name='users'").fetchone()[0], 4096
    assert c.execute("PRAGMA page_size").fetchone()[0] == size
    c.close()
    with open(box.db, "r+b") as fh:
        fh.seek((page - 1) * size)
        fh.write(b"\xff" * size)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(store, "DB", box.db)
        m.setattr(store, "_READY", {(box.db, "auth"), (box.db, "cards")})  # it had started before
        o = launcher().Recovery(box.data).overview()
    assert [b["path"] for b in o["backups"]] == [p] and o["error"] == "" and o["admins"] == []
    assert "accounts can't be read" in o["admins_error"] and "malformed" in o["admins_error"]


def test_a_backup_drive_that_is_not_connected_is_said(box, web, monkeypatch):  # noqa: F811
    """It said "There are no backups": to someone who has just lost the cards that means all is gone."""
    monkeypatch.setenv("GAC_BACKUP_DIR", box.bk + " on a USB drive")
    r = launcher().Recovery(box.data, started=False).overview()
    assert "drive is not connected" in r["error"] and r["backups"] == []
    os.makedirs(box.bk)
    monkeypatch.setenv("GAC_BACKUP_DIR", box.bk)
    assert launcher().Recovery(box.data, started=False).overview()["error"] == ""  # there, and empty


def test_a_backup_folder_that_can_not_be_opened_is_said(box, web, monkeypatch):  # noqa: F811
    os.makedirs(box.bk)
    monkeypatch.setattr(recovery, "backups", lambda: os.listdir(box.db))
    r = launcher().Recovery(box.data, started=False).overview()
    assert "can't be opened" in r["error"] and r["backups"] == []


FAKE = """
import json, os, sys, threading, types, webbrowser
class Closed(list):
    def __iadd__(self, f):
        self.append(f); return self
made = []
class Window:
    def __init__(self, url, html):
        self.url, self.html, self.events = url, html, types.SimpleNamespace(closed=Closed())
        made.append(self)
    def expose(self, *f): pass
    def destroy(self):
        print("CLOSED " + str(made.index(self)), flush=True)
        for f in self.events.closed: f()
def start(menu=(), **kw):
    import urllib.request
    print("TITLES " + json.dumps([i.title for m in menu for i in m.items if hasattr(i, "title")]))
    for w in made: print("WINDOW " + json.dumps([w.url, w.html]), flush=True)
    made[0].destroy()
webview = types.ModuleType("webview")
webview.create_window = lambda title, url=None, html=None, **kw: Window(url, html)
webview.start, webview.settings = start, {}
menu = types.ModuleType("webview.menu")
class Item:
    def __init__(self, title="", items=()): self.title, self.items = title, items
class Sep: pass
menu.Menu, menu.MenuAction, menu.MenuSeparator = Item, Item, Sep
sys.modules.update({"webview": webview, "webview.menu": menu})
webbrowser.open = lambda url: print("BROWSER " + url, flush=True)
"""


def _start(data):
    """The desktop app in a process of its own, with a stand-in for the window -> (exit code, its output)."""
    code = (
        f"{FAKE}\nimport runpy\nrunpy.run_path({os.path.join(ROOT, 'packaging', 'launcher.py')!r}, run_name='__main__')"
    )
    env = {**os.environ, "GAC_DATA_DIR": data, "GAC_DB": "", "GAC_BACKUP": "0", "GAC_UPDATE_CHECK": "0"}
    env.pop("GAC_BACKUP_DIR", None)
    r = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert "BROWSER" not in r.stdout, r.stdout + r.stderr[-3000:]
    wins = [json.loads(x[7:]) for x in r.stdout.splitlines() if x.startswith("WINDOW ")]
    return r.returncode, r.stdout, wins


def test_the_app_with_a_damaged_database_from_start_to_finish(tmp_path):
    """The database is damaged: the app doesn't start, offers the backups, and the next start puts one back."""
    data = str(tmp_path / "data")
    db = os.path.join(data, "cards.db")
    code, out, wins = _start(data)  # a new, empty scanner
    assert code == 0 and len(wins) == 1 and wins[0][0].endswith("/ui"), out
    assert "Backups and passwords" in json.loads(out.split("TITLES ")[1].splitlines()[0])
    sql(db, *["INSERT INTO cards(created,fields) VALUES(1,'{}')"] * 3)
    p = backup.make(data + " Backups", data, db)
    for n in ("cards.db-wal", "cards.db-shm"):
        if os.path.exists(os.path.join(data, n)):
            os.remove(os.path.join(data, n))
    with open(db, "wb") as fh:
        fh.write(b"not a database at all. " * 500)
    with open(os.path.join(data, recovery.REQUEST), "w") as fh:
        json.dump({"archive": p + ".gone"}, fh)
    code, out, wins = _start(data)
    assert code == 3 and "The scanner could not start" in wins[0][1] and "Put back a backup" in wins[0][1], out
    assert "There is no backup file" in wins[0][1]  # what became of the restore is said there too
    recovery.request_restore(p, data)
    code, out, wins = _start(data)
    assert code == 0 and wins[0][0].endswith("/ui") and "Restored 3 cards" in wins[1][1], out
    assert "The backup is back" in wins[1][1] and ids(db) == [1, 2, 3]
    assert "CLOSED 1" in out  # a window left open would keep the app running
    code, out, wins = _start(data)
    assert code == 0 and len(wins) == 1, out  # said once


# ---------------------------------------------------------------- is there a newer version?
def test_the_version_is_checked_every_day_not_only_at_the_start(monkeypatch):
    """A scanner that stays on never heard of a new version."""
    clock, asked = [1_000_000.0], []
    monkeypatch.setattr(updates, "STATE", dict.fromkeys(updates.STATE))
    monkeypatch.setattr(updates, "time", types.SimpleNamespace(time=lambda: clock[0], sleep=lambda s: nap(s)))

    class Stop(BaseException):
        pass

    def nap(s):
        clock[0] += s
        if clock[0] > 1_000_000 + 3 * 86400:
            raise Stop

    def check():
        asked.append(clock[0])
        if len(asked) == 2:
            updates.STATE.update(checked=clock[0], error="URLError")  # no internet: again within the hour or so
            return
        if len(asked) == 4:
            raise RuntimeError("database is locked")  # must not end the thread
        updates.STATE.update(checked=clock[0], error=None)

    monkeypatch.setattr(updates, "check", check)
    with pytest.raises(Stop):
        updates._loop()
    gaps = [round((b - a) / 3600) for a, b in zip(asked, asked[1:])]
    assert asked[0] - 1_000_000 < 60 and gaps == [24, 1, 24, 1], gaps


def test_only_one_thread_checks_the_version(monkeypatch):
    monkeypatch.delenv("GAC_UPDATE_CHECK", raising=False)
    go = threading.Event()
    monkeypatch.setattr(updates, "_loop", lambda: go.wait(20))
    n = lambda: sum(t.name == "update-check" for t in threading.enumerate())
    before = n()
    updates.check_in_background()
    updates.check_in_background()
    try:
        assert n() == max(before, 1)
    finally:
        go.set()


def test_settings_can_say_when_the_check_did_not_work(env, monkeypatch):
    monkeypatch.setattr(updates, "STATE", dict.fromkeys(updates.STATE) | {"checked": 5.0, "error": "URLError"})
    u = env["adm"].get("/api/update").json()
    assert u["checked"] is False and u["update_available"] is False
    monkeypatch.setattr(updates, "STATE", dict.fromkeys(updates.STATE) | {"checked": 5.0, "latest": "v0.0.1"})
    assert env["adm"].get("/api/update").json()["checked"] is True


# ---------------------------------------------------------------- the guides
@pytest.mark.parametrize(
    "p",
    ["app/static/ui/help-admin.html", "DATA-TEAM-GUIDE.md", "docs/GO-LIVE-CHECKLIST.md", "HANDOFF.md", "QUICKSTART.md"],
)
def test_the_guides_name_the_way_that_exists_in_each_installation(p):
    """The admin guide sent people with the desktop app to a script and a command it doesn't have."""
    text = " ".join(re.sub(r"<[^>]+>|\*\*|`", "", read(*p.split("/"))).replace("&gt;", ">").split())
    assert "File > Backups and passwords" in text or "File → Backups and passwords" in text


def test_the_guides_ask_for_two_admins():
    for p in (("app", "static", "ui", "help-admin.html"), ("docs", "GO-LIVE-CHECKLIST.md"), ("QUICKSTART.md",)):
        assert re.search(r"at least two admins", read(*p), re.I), p
