"""The database knows its version (PRAGMA user_version): numbered upgrade steps that run once, in one transaction, after a
safety copy; a database from a newer app is refused, in the desktop app too."""

import hashlib, json, os, sqlite3, subprocess, sys, threading, time
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# the tables as v0.2.1 made them: no AUTOINCREMENT, no batch_owners or drafts, several columns missing, no indexes
V021 = """
CREATE TABLE cards(id INTEGER PRIMARY KEY, created REAL, status TEXT DEFAULT 'pending', engine TEXT, raw_text TEXT,
  fields TEXT, image TEXT, reviewer TEXT, note TEXT, decided REAL);
CREATE TABLE card_meta(card_id INTEGER PRIMARY KEY, batch TEXT, batch_label TEXT, filename TEXT, sha256 TEXT,
  archived INTEGER DEFAULT 0, dup_resolution TEXT, crm_action TEXT, exported REAL, field_sources TEXT, image_deleted REAL,
  ai_status TEXT, ai_detail TEXT, override TEXT, reexport REAL, back_image TEXT, kept_apart TEXT, ai_rejected TEXT);
CREATE TABLE card_history(id INTEGER PRIMARY KEY, card_id INTEGER, ts REAL, reviewer TEXT, action TEXT, from_status TEXT,
  to_status TEXT, detail TEXT);
CREATE TABLE actions(id INTEGER PRIMARY KEY, ts REAL, user_id INTEGER, username TEXT, label TEXT, snapshot TEXT, undone REAL);
CREATE TABLE exports(id INTEGER PRIMARY KEY, ts REAL, username TEXT, initials TEXT, kind TEXT, filter TEXT, count INTEGER,
  filename TEXT, card_ids TEXT, stored TEXT, batch_label TEXT);
CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE, display TEXT, initials TEXT,
  role TEXT DEFAULT 'reviewer', pw TEXT, active INTEGER DEFAULT 1, created REAL, must_change INTEGER DEFAULT 0);
CREATE TABLE sessions(token TEXT PRIMARY KEY, user_id INTEGER, created REAL, expires REAL, ip TEXT);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE auth_log(id INTEGER PRIMARY KEY, ts REAL, username TEXT, event TEXT, ip TEXT);
"""


def _sql(path, q, *args):
    c = sqlite3.connect(path)
    try:
        with c:
            return c.execute(q, args).fetchall()
    finally:
        c.close()


def _old_db(path):
    """Cards 1-3 of Rita (RR) in batch b1; card 2 was exported and is pending again, card 9 was deleted on request."""
    c = sqlite3.connect(path)
    c.executescript(V021)
    for i, (st, ex) in enumerate((("approved", 5.0), ("pending", 6.0), ("pending", None)), 1):
        f = json.dumps({"first_name": f"Ann{i}", "last_name": "Lee", "emails": [f"ann{i}@schema.example.com"]})
        c.execute("INSERT INTO cards VALUES(?,?,?,'t','raw',?,'','RR','a note',NULL)", (i, float(i), st, f))
        c.execute("INSERT INTO card_meta(card_id,batch,batch_label,exported) VALUES(?,'b1','Expo',?)", (i, ex))
        c.execute("INSERT INTO card_history(card_id,ts,reviewer,action) VALUES(?,?,'RR','scanned')", (i, float(i)))
    c.execute("INSERT INTO card_history(card_id,ts,reviewer,action) VALUES(9,9.0,'AA','deleted_on_request')")
    c.execute(
        "INSERT INTO users(username,display,initials,role,created) "
        "VALUES('ada','Ada A','AA','admin',0.1),('rita','Rita R','RR','reviewer',0.2)"
    )
    c.commit()
    c.close()


def _rows(path):
    return {t: _sql(path, f"SELECT * FROM {t} ORDER BY 1") for t in ("cards", "users", "settings", "exports")}


def _bytes(path):
    """The database file and its write-ahead log, where SQLite puts a change first."""
    h = hashlib.sha256()
    for p in (path, path + "-wal"):
        if os.path.exists(p):
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app import store

    p = str(tmp_path / "cards.db")
    monkeypatch.setattr(store, "DB", p)
    yield p
    if c := getattr(store._LOCAL, "conn", None):  # Windows can't delete the folder while this thread has it open
        c[1]._c.close()
        store._LOCAL.conn = None


def _restart(monkeypatch):
    """Forget what this process knows about databases, like a new start of the app."""
    from app import store

    monkeypatch.setattr(store, "_READY", set())


def _version(p):
    return _sql(p, "PRAGMA user_version")[0][0]


def test_an_old_database_is_upgraded_once(db, monkeypatch):
    from app import auth, store, ui

    _old_db(db)
    before = _rows(db)
    assert store.get(1)["fields"]["first_name"] == "Ann1"
    assert _rows(db) == before, "no card, user, setting or export changes"
    assert _version(db) == len(store.STEPS) >= 1
    assert ui.meta(3)["needs_admin"] is None and ui.db().execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 0
    assert _sql(db, "SELECT user_id FROM batch_owners WHERE batch='b1'") == [(2,)]  # the one RR
    assert ui.meta(2)["reexport"] and [h["action"] for h in ui.history(2)].count("reexport_needed") == 1
    assert store.add("t", "", {}, "") == 10, "above every number ever used"
    copy = db + ".before-upgrade"
    assert _rows(copy) == before and _version(copy) == 0
    if os.name != "nt":
        assert os.stat(copy).st_mode & 0o077 == 0

    # the next start: nothing left to do
    store.update(3, status="approved")
    ui.set_meta(3, exported=1.0)
    store.update(3, status="pending")  # moved back, not edited: a restart used to mark it "Edited after export"
    state, made = _bytes(db), os.stat(copy).st_mtime_ns
    _restart(monkeypatch)
    monkeypatch.setattr(store, "STEPS", [lambda c: pytest.fail("a step ran twice")] * len(store.STEPS))
    assert ui.db() and auth.db() and _bytes(db) == state and os.stat(copy).st_mtime_ns == made
    assert ui.meta(3)["reexport"] is None


def test_a_batch_that_two_people_may_have_scanned_gets_no_owner(db):
    """The owner is looked up before the shared initials are told apart: after that, RR would mean the first of the two."""
    from app import auth, ui

    _old_db(db)
    _sql(db, "INSERT INTO users(username,display,initials,created) VALUES('rob','Rob R','RR',0.3)")
    assert ui.db() and auth.db()
    assert _sql(db, "SELECT batch, user_id FROM batch_owners") == [("b1", 0)], "nobody's: for admins only"
    assert _sql(db, "SELECT initials FROM users ORDER BY id") == [("AA",), ("RR",), ("RR2",)]


def test_people_can_go_on_working_with_an_old_database(db):
    """Sign in, approve, export, delete on request: the statements of the app of today on tables that were made by the oldest."""
    from app import auth, main, ui
    from conftest import Client
    from openpyxl import load_workbook
    from test_protect_export import export, record

    _old_db(db)
    _sql(db, "UPDATE users SET pw=?", auth.hash_pw("made-up-pass-1"))
    rita, ada = Client(main.app), Client(main.app)
    for c, name in ((rita, "rita"), (ada, "ada")):
        r = c.post("/api/auth/login", json={"username": name, "password": "made-up-pass-1"})
        assert r.status_code == 200, r.text
    body = {"fields": {"first_name": "Orla"}, "status": "approved", "crm_action": "create_new"}  # "Ann3" is a misread
    r = rita.post("/api/cards/3", json=body)
    assert r.status_code == 200, r.text
    stored = record({"store": ui.store}, export(rita, "b1"))["stored"]
    wb = load_workbook(os.path.join(ui.EXP, stored))
    names = {c.value for row in wb.active.iter_rows(min_row=2) for c in row}
    wb.close()
    assert "Orla" in names and ui.meta(3)["exported"]
    r = ada.post("/api/admin/cards/3/delete", json={"confirm": 3})
    assert r.status_code == 200 and r.json()["export_copies_deleted"] == 1, r.text
    tables = [t for (t,) in _sql(db, "SELECT name FROM sqlite_master WHERE type='table'")]
    said = {t: str(_sql(db, f"SELECT * FROM {t}")).lower() for t in tables}
    assert not [t for t, x in said.items() if "orla" in x or "ann3" in x]
    assert not os.path.exists(os.path.join(ui.EXP, stored)) and not os.path.exists(db + ".before-upgrade")
    assert ui.store.get(1)["status"] == "approved" and rita.get("/api/cards/2").status_code == 200


def test_only_the_missing_steps_run_and_in_order(db, monkeypatch):
    from app import store

    assert store.db()  # a new database gets the number at once, and there is nothing to copy
    assert _version(db) == len(store.STEPS) and not os.path.exists(db + ".before-upgrade")
    ran = []

    def step(n, sql):
        return lambda c: ran.append(n) or c.execute(sql)

    more = [step("a", "ALTER TABLE cards ADD COLUMN x TEXT"), step("b", "UPDATE cards SET x='1'")]
    n = len(store.STEPS) + 2
    _restart(monkeypatch)
    monkeypatch.setattr(store, "STEPS", [lambda c: pytest.fail("a released step ran again")] * len(store.STEPS) + more)
    assert store.get(store.add("t", "", {}, ""))["x"] is None  # upgraded first, then the card was added
    assert ran == ["a", "b"] and _version(db) == n and _version(db + ".before-upgrade") == n - 2


def test_no_copy_is_kept_when_only_the_number_is_new(db, monkeypatch):
    """A database of the last version before the number has all tables: nothing in it changes."""
    from app import store

    store.add("t", "", {}, "")
    _sql(db, "PRAGMA user_version=0")
    _restart(monkeypatch)
    assert store.get(1) and _version(db) == len(store.STEPS)
    assert not [f for f in os.listdir(os.path.dirname(db)) if "before-upgrade" in f]


def _in_use(monkeypatch, name, times):
    """Windows while a virus scanner or a person has the safety copy open: os.<name> on it fails that many times."""
    real, left = getattr(os, name), [times]

    def call(*a):
        if str(a[-1]).endswith(".before-upgrade") and left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use", a[-1])
        return real(*a)

    monkeypatch.setattr(os, name, call)
    return left


def test_a_copy_that_is_in_use_does_not_stop_the_start(db, monkeypatch, capsys):
    from app import store

    store.add("t", "", {}, "")
    _sql(db, "PRAGMA user_version=0")
    _restart(monkeypatch)
    replace, remove = _in_use(monkeypatch, "replace", 2), _in_use(monkeypatch, "remove", 1)
    assert store.get(1) and _version(db) == len(store.STEPS) and replace == remove == [0]
    assert "could not be deleted" in capsys.readouterr().out


def test_a_failed_step_leaves_the_database_as_it_was(db, monkeypatch):
    from app import store

    _old_db(db)
    before, tables = _rows(db), _sql(db, "SELECT name, sql FROM sqlite_master ORDER BY name")

    def broken(c):
        c.execute("UPDATE cards SET fields='{}'")
        raise ValueError("no such thing")

    def full_disk(c):  # SQLite rolls back by itself, the step hides the error, and something is written after that
        c.rollback()
        c.execute("UPDATE cards SET fields='{}'")

    steps = store.STEPS
    for bad, why in ((broken, "no such thing"), (broken, "no such thing"), (full_disk, "it stopped half-way")):
        monkeypatch.setattr(store, "STEPS", steps + [bad])
        with pytest.raises(RuntimeError, match="left as it was: " + why):  # every start tries again
            store.db()
    assert _rows(db) == before and _version(db) == 0
    assert _sql(db, "SELECT name, sql FROM sqlite_master ORDER BY name") == tables
    monkeypatch.setattr(store, "STEPS", steps)
    assert store.get(3) and _rows(db) == before and _version(db) == len(steps)


@pytest.mark.parametrize("when", ["in a step", "while copying"])
def test_killed_in_the_middle(db, when):
    """The process is gone at the worst moment (power cut): the next start finds the old database and upgrades it."""
    from app import store

    _old_db(db)
    before = _rows(db)
    code = f"""
import os, sys
sys.path.insert(0, {ROOT!r})
from app import store
store.DB = {db!r}
def die(*a):
    print("dying", flush=True)
    os._exit(9)
if {when!r} == "in a step":
    store.STEPS.append(die)
else:
    os.replace = die
store.db()
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 9 and "dying" in r.stdout, r.stderr
    assert os.path.exists(db + ".before-upgrade" + (".part" if when == "while copying" else ""))
    assert _rows(db) == before and _version(db) == 0
    assert _sql(db, "PRAGMA integrity_check") == [("ok",)]
    assert store.get(3) and _rows(db) == before and _version(db) == len(store.STEPS)
    assert sorted(f for f in os.listdir(os.path.dirname(db)) if "before" in f) == ["cards.db.before-upgrade"]


def test_two_copies_of_the_app_start_at_once(db, monkeypatch):
    from app import store

    _old_db(db)
    ran, errors = [], []
    monkeypatch.setattr(store, "STEPS", store.STEPS + [lambda c: ran.append(1) or time.sleep(0.3)])

    def start():
        c = store.connect()
        try:
            store._upgrade(c)
        except Exception as e:
            errors.append(e)
        finally:
            c.close()

    ts = [threading.Thread(target=start) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert ran == [1] and not errors and _version(db) == len(store.STEPS)
    assert os.path.exists(db + ".before-upgrade"), (
        "the second one must not delete the copy"
    )  # sqlite3 would make a new file
    assert _version(db + ".before-upgrade") == 0, "the second one must not replace the copy"


def test_a_column_added_to_the_table_set_up_still_arrives(db, monkeypatch):
    """Table set-up looks for missing tables and columns at every start, also in a database that has its number."""
    from app import ui

    assert ui.db()
    init = ui._init_ui
    monkeypatch.setattr(ui, "_init_ui", lambda c: (init(c), ui._add_column(c, "card_meta", "later", "TEXT")))
    _restart(monkeypatch)
    assert "later" in {r[1] for r in ui.db().execute("PRAGMA table_info(card_meta)")}


# ---------------------------------------------------------------- a database from a newer version
def _newer(p):
    _old_db(p)
    _sql(p, "PRAGMA journal_mode=WAL")
    _sql(p, "PRAGMA user_version=99")


def test_a_newer_database_is_refused_and_not_touched(db, monkeypatch):
    from app import auth, main, store, ui
    from fastapi.testclient import TestClient

    _newer(db)
    state, files = _bytes(db), os.listdir(os.path.dirname(db))

    def tx():
        with store.tx():
            pass

    def start():
        with TestClient(main.app):
            pass

    monkeypatch.setattr(main, "_ai_banner", lambda: pytest.fail("the start went on"))
    for use in (store.db, ui.db, auth.db, tx, start):
        with pytest.raises(store.NewerDatabase, match="newer version.*Nothing was changed.*Install the newest version"):
            use()
    assert _bytes(db) == state and os.listdir(os.path.dirname(db)) == files


FAKE = """
import os, sys, types, webbrowser
def create_window(title, html):
    if os.environ.get("NO_WEBVIEW"):
        raise RuntimeError("no runtime")
    print("WINDOW " + html, flush=True)
    return types.SimpleNamespace(events=types.SimpleNamespace(closed=[]), expose=lambda *f: None)
sys.modules["webview"] = types.SimpleNamespace(create_window=lambda t, html, **kw: create_window(t, html), start=lambda: None)
webbrowser.open = lambda url: print("BROWSER " + url, flush=True)
"""


def _launch(tmp_path, **env):
    d = tmp_path / "data"
    d.mkdir()
    _newer(str(d / "cards.db"))
    code = (
        f"{FAKE}\nimport runpy\nrunpy.run_path({os.path.join(ROOT, 'packaging', 'launcher.py')!r}, run_name='__main__')"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "GAC_DATA_DIR": str(d), "GAC_DB": "", **env}, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert r.returncode == 3 and _version(str(d / "cards.db")) == 99, r.stderr
    return r.stdout, d


def test_the_desktop_app_says_why_it_does_not_start(tmp_path):
    """After 30 seconds it opened the page of a server that was gone."""
    out, _ = _launch(tmp_path)
    page = out.split("WINDOW ")[1]
    assert "could not start" in page and "newer version of the GAC Card Scanner" in page and "releases/latest" in page


def test_the_desktop_app_without_a_window_says_it_in_the_browser(tmp_path):
    out, d = _launch(tmp_path, NO_WEBVIEW="1")
    assert "BROWSER file:" in out and "newer version" in (d / "start-problem.html").read_text(encoding="utf-8")


def test_the_command_line_says_it_without_a_traceback(tmp_path):
    p = str(tmp_path / "cards.db")
    _newer(p)
    r = subprocess.run(
        [sys.executable, "-m", "app.admin", "list"],
        env={**os.environ, "GAC_DB": p, "GAC_DATA_DIR": str(tmp_path)}, cwd=ROOT, capture_output=True, text=True,
    )  # fmt: skip
    assert r.returncode == 1 and r.stderr.startswith("The cards on this computer") and "Traceback" not in r.stderr


# ---------------------------------------------------------------- the safety copy holds contact details
def _copy():
    from app import store

    p = store.DB + ".before-upgrade"
    with open(p, "wb") as fh:
        fh.write(b"x")
    return p


def test_delete_on_request_removes_the_safety_copy(env):
    cid = env["store"].add("t", "", {"first_name": "Gone"}, "")
    p = _copy()
    assert env["adm"].post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}).status_code == 200
    assert not os.path.exists(p)


def test_the_safety_copy_is_kept_for_30_days(env):
    from app import auth, privacy

    p = _copy()
    old = auth.get_setting("retention_enabled")
    auth.set_setting("retention_enabled", "0")
    try:
        privacy.purge(time.time() + 29 * 86400)
        assert os.path.exists(p)
        privacy.purge(time.time() + 31 * 86400)
        assert not os.path.exists(p)
    finally:
        auth.set_setting("retention_enabled", old)


def test_a_copy_that_is_in_use_does_not_stop_the_photo_clean_up(env, monkeypatch):
    from app import privacy, store, ui

    p = _copy()
    os.utime(p, (1, 1))
    with open(os.path.join(ui.UP, "schema_old.jpg"), "wb") as fh:
        fh.write(b"x")
    cid = store.add("t", "", {"first_name": "Old"}, "schema_old.jpg")
    _sql(store.DB, "UPDATE cards SET created=1, status='approved' WHERE id=?", cid)
    left = _in_use(monkeypatch, "remove", 1)
    privacy.purge()
    assert left == [0] and os.path.exists(p) and not os.path.exists(os.path.join(ui.UP, "schema_old.jpg"))
    # a request to delete a card goes through, and the answer says that something is left
    left[0] = 1
    assert privacy._hard_delete(cid, {"username": "adm", "initials": "AD"})["files_left"] == 1
    assert store.get(cid) is None and os.path.exists(p)
    privacy.purge()  # the next clean-up gets it
    assert not os.path.exists(p)


def test_the_safety_copy_is_not_backed_up(db):
    import tarfile
    from app import backup, store

    d = os.path.dirname(db)
    store.db()
    _copy()
    out = backup.make(dest=os.path.join(d, "b"), data=d, db=db)
    with tarfile.open(out) as t:
        assert not [n for n in t.getnames() if "before-upgrade" in n] and "cards.db" in t.getnames()
