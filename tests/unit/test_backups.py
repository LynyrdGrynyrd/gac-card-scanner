"""Audit 2026-12: backups that can be trusted. Making them, which ones are kept, when they are made, what an admin sees, and
restoring: round trips, damaged archives, a restore that is killed at every single step. All in temporary folders."""

import datetime, io, json, os, shutil, sqlite3, subprocess, sys, tarfile, time, types
import pytest
from app import backup, paths, restore

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCHEMA = """
CREATE TABLE cards(id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, fields TEXT);
CREATE TABLE card_history(id INTEGER PRIMARY KEY, card_id INTEGER, ts REAL, action TEXT);
CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE, role TEXT, active INTEGER DEFAULT 1);
CREATE TABLE sessions(token TEXT PRIMARY KEY, user_id INTEGER);
CREATE TABLE auth_log(id INTEGER PRIMARY KEY, ts REAL, username TEXT, event TEXT, ip TEXT);
"""


def sql(db, *stmts):
    """Run statements and close (Windows can't move an open file) -> the rows of the last one."""
    c = sqlite3.connect(db)
    try:
        for s in stmts:
            rows = c.execute(*((s,) if isinstance(s, str) else s)).fetchall()
        c.commit()
        return rows
    finally:
        c.close()


def scan(db, *ids):
    for i in ids:
        sql(
            db,
            ("INSERT INTO cards(id,created,fields) VALUES(?,?,?)", (i, 1000.0 + i, f"card {i}")),
            ("INSERT INTO card_history(card_id,ts,action) VALUES(?,?,'scanned')", (i, 1000.5 + i)),
        )


def ids(db):
    return [r[0] for r in sql(db, "SELECT id FROM cards ORDER BY id")]


class Box:
    """A data folder like the desktop app's, with 3 cards, and its backup folder."""

    def __init__(self, root):
        self.data, self.bk = str(root / "data"), str(root / "data Backups")
        self.db = os.path.join(self.data, "cards.db")
        os.makedirs(os.path.join(self.data, "uploads"))
        c = sqlite3.connect(self.db)
        c.executescript(SCHEMA)
        c.close()
        sql(self.db, "INSERT INTO users(username,role) VALUES('ada','admin'),('rae','reviewer')")
        scan(self.db, 1, 2, 3)
        self.put("uploads/1.jpg", "photo 1")

    def put(self, rel, text):
        p = os.path.join(self.data, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def make(self, **kw):
        return backup.make(**{"dest": self.bk, "data": self.data, "db": self.db, **kw})

    def tree(self, folder=None):
        """{relative path: content} of the data folder; the database as its card numbers. Without safety copies inside it."""
        folder, out = folder or self.data, {}
        for dp, dns, fns in os.walk(folder):
            dns[:] = [d for d in dns if not d.startswith("before-restore-")]
            for fn in fns:
                p = os.path.join(dp, fn)
                if fn.startswith("cards.db"):
                    if fn == "cards.db":
                        out[fn] = ids(p)
                elif fn != ".workers.lock":
                    with open(p, errors="replace") as fh:
                        out[os.path.relpath(p, folder).replace(os.sep, "/")] = fh.read()
        return out


@pytest.fixture
def box(tmp_path, monkeypatch):
    b = Box(tmp_path)
    monkeypatch.setenv("GAC_DATA_DIR", b.data)
    monkeypatch.setenv("GAC_BACKUP_DIR", b.bk)
    monkeypatch.delenv("GAC_DB", raising=False)
    monkeypatch.setattr(backup, "STATE", dict.fromkeys(backup.STATE))
    monkeypatch.setattr(backup, "_busy_since", 0)
    return b


@pytest.fixture
def cards_now(monkeypatch):
    """The number of cards the running scanner has."""
    from app import store

    n = [3]

    class Db:
        def execute(self, q):
            return self

        def fetchone(self):
            return n

    monkeypatch.setattr(store, "db", Db)
    monkeypatch.setattr(backup, "_alog", lambda e: n.append(e))
    return n


def changed(box):
    """Work done after the backup: another card, another photo, the first photo gone."""
    scan(box.db, 4)
    box.put("uploads/4.jpg", "photo 4")
    os.remove(os.path.join(box.data, "uploads", "1.jpg"))


# ---------------------------------------------------------------- restore: round trips
def test_round_trip_and_the_data_from_before_is_kept(box):
    os.utime(os.path.join(box.data, "uploads", "1.jpg"), (5000, 5000))
    old = box.tree()
    p = box.make()
    changed(box)
    box.put("mctrade_contacts.csv", "members")  # never in a backup: the uploaded one stays
    box.put("ai-helper/model.gguf", "3 GB")
    box.put("server.log", "still open on Windows")
    box.put("corrections/card1_a.jpg", "copy of photo 1")
    box.put("inbox/w.bin", "waiting")
    now, inode = box.tree(), os.stat(box.data).st_ino
    r = restore.restore_backup(p, box.data)
    assert r["ok"] and r["cards"] == 3 and abs(r["made_at"] - time.time()) < 60
    stays = {
        "mctrade_contacts.csv": "members",
        "ai-helper/model.gguf": "3 GB",
        "server.log": "still open on Windows",
        "corrections/card1_a.jpg": "copy of photo 1",
    }
    assert box.tree() == old | stays
    assert box.tree(r["safety_copy"]) == {k: v for k, v in now.items() if k not in stays}
    assert r["safety_copy"].startswith(box.data + ".before-restore-") and r["safety_copy"] in r["message"]
    assert restore.safety_copies(box.data) == [r["safety_copy"]]
    assert os.path.getmtime(os.path.join(box.data, "uploads", "1.jpg")) == 5000  # retention counts on
    assert os.path.isdir(os.path.join(box.data, "inbox")) and not os.listdir(os.path.join(box.data, "inbox"))
    assert os.stat(box.data).st_ino == inode  # the folder itself is never replaced: in Docker it is a mount point
    # and the restore can be undone the same way, from a backup of the safety copy
    p2 = backup.make(dest=box.bk, data=r["safety_copy"], db=os.path.join(r["safety_copy"], "cards.db"))
    assert restore.restore_backup(p2, box.data)["cards"] == 4 and "uploads/4.jpg" in box.tree()


def test_restore_without_keeping_the_current_data(box):
    p = box.make()
    changed(box)
    r = restore.restore_backup(p, box.data, keep_current=False)
    assert r["ok"] and r["safety_copy"] is None and "kept" not in r["message"] and restore.safety_copies(box.data) == []
    assert ids(box.db) == [1, 2, 3]


def test_restore_on_a_new_computer(box, tmp_path):
    p = box.make()
    new = str(tmp_path / "other" / "GAC Card Scanner")
    r = restore.restore_backup(p, new)
    assert r["ok"] and r["safety_copy"] is None and ids(os.path.join(new, "cards.db")) == [1, 2, 3]


def test_restore_in_a_folder_that_has_no_place_beside_it(box, monkeypatch):
    """Docker: data/ is a volume; the safety copy stays inside it, and is not put in the next backup."""
    p = box.make()
    changed(box)
    real = os.rename

    def rename(src, dst):
        if os.path.dirname(dst) == os.path.dirname(box.data):
            raise OSError(18, "Invalid cross-device link")
        real(src, dst)

    monkeypatch.setattr(restore.os, "rename", rename)
    r = restore.restore_backup(p, box.data)
    assert r["ok"] and os.path.dirname(r["safety_copy"]) == box.data and ids(box.db) == [1, 2, 3]
    assert restore.safety_copies(box.data) == [r["safety_copy"]]
    with tarfile.open(box.make()) as t:
        assert not [n for n in t.getnames() if "before-restore" in n]
    assert restore.restore_backup(p, box.data)["ok"]  # again: the first safety copy is left alone
    assert len(restore.safety_copies(box.data)) == 2


def test_database_outside_the_data_folder(box, tmp_path, monkeypatch):
    """GAC_DB: the current database used to be overwritten without a copy."""
    db = str(tmp_path / "db" / "cards.db")
    os.makedirs(os.path.dirname(db))
    shutil.move(box.db, db)
    monkeypatch.setenv("GAC_DB", db)
    p = box.make(db=db)
    scan(db, 4)
    r = restore.restore_backup(p, box.data)
    assert r["ok"] and ids(db) == [1, 2, 3] and not os.path.exists(box.db)
    (kept,) = [f for f in os.listdir(os.path.dirname(db)) if f != "cards.db"]
    assert ids(os.path.join(os.path.dirname(db), kept)) == [1, 2, 3, 4] and kept in r["message"]
    assert [os.path.basename(p) for p in restore.safety_copies(box.data)][-1] == kept  # named in Settings too


def test_backup_folder_inside_the_data_folder(box, monkeypatch):
    """Every backup used to hold all earlier ones (twice the size each night), and a restore moved its own archive away."""
    bk = os.path.join(box.data, "my backups")
    monkeypatch.setenv("GAC_BACKUP_DIR", bk)
    sizes = [os.path.getsize(box.make(dest=bk)) for _ in range(4)]
    assert max(sizes) < 1.2 * min(sizes)
    p = backup.listing(bk)[0]
    changed(box)
    assert restore.restore_backup(p, box.data)["ok"] and ids(box.db) == [1, 2, 3]
    assert len(backup.listing(bk)) == 4  # still where they were
    loose = shutil.copy(p, os.path.join(box.data, "gac-backup-20260101-000000.tgz"))
    assert restore.restore_backup(loose, box.data)["ok"] and os.path.exists(loose)


def older_format(box, dest):
    """A backup as made before 2026-12: the manifest last, nothing about unread files, helper and test copies included."""
    with tarfile.open(box.make()) as t:
        man, db = json.load(t.extractfile("MANIFEST.json")), t.extractfile("cards.db").read()
    files = {"uploads/1.jpg": b"photo 1", "corrections/card1_a.jpg": b"copy", "backups/gac-backup-1.tgz": b"nested"}
    with tarfile.open(dest, "w:gz") as t:
        backup._add(t, "cards.db", db)
        for k, v in files.items():
            backup._add(t, "data/" + k, v)
        backup._add(
            t, "MANIFEST.json", {**{k: man[k] for k in ("made", "cards", "cards_db_sha256")}, "files": len(files)}
        )


def test_backups_of_older_versions_still_work(box, tmp_path):
    p = str(tmp_path / "gac-backup-20260901-023000.tgz")
    older_format(box, p)
    assert backup.info(p)["cards"] == 3 and backup.verify(p)["files"] == 3
    new = str(tmp_path / "n" / "data")
    assert restore.restore_backup(p, new)["ok"]
    assert box.tree(new) == {"cards.db": [1, 2, 3], "uploads/1.jpg": "photo 1"}


# ---------------------------------------------------------------- restore: refused, and nothing has changed
def rewrite(src, dst, change):
    """Copy an archive member by member; change(name, body) -> [(TarInfo or name, body), ...]"""
    with tarfile.open(src) as a, tarfile.open(dst, "w:gz") as b:
        for m in a:
            for ti, body in change(m.name, a.extractfile(m).read()):
                if isinstance(ti, str):
                    ti = tarfile.TarInfo(ti)
                ti.size = len(body)
                b.addfile(ti, io.BytesIO(body))


def refused(box, p):
    before = box.tree()
    r = restore.restore_backup(str(p), box.data)
    assert r["ok"] is False and r["cards"] is r["made_at"] is r["safety_copy"] is None
    assert box.tree() == before and not [n for n in os.listdir(box.data) if n.startswith((".restore", "before"))]
    assert restore.safety_copies(box.data) == []
    return r["message"]


def test_damaged_archives_are_refused_before_anything_changes(box, tmp_path):
    box.put("uploads/big.jpg", "".join(str(i * i) for i in range(60000)))
    p = box.make()
    with open(p, "rb") as fh:
        raw = fh.read()
    bad = tmp_path / "bad.tgz"
    n = len(raw)
    for cut in (0, 1, 40, n // 3, n // 2, n - 200, n - 9, n - 1):  # a copy that was cut off
        bad.write_bytes(raw[:cut])
        assert "damaged" in refused(box, bad), cut
    for at in (n // 4, n // 2, 3 * n // 4, n - 6):  # one flipped byte, in a photo too
        b = bytearray(raw)
        b[at] ^= 0xFF
        bad.write_bytes(b)
        assert "damaged" in refused(box, bad), at
    bad.write_bytes(b"not an archive at all" * 50)
    assert "damaged" in refused(box, bad)
    same = lambda n, b: [(n, b)]
    for name, change in {
        "no end": lambda n, b: [] if n == "CONTENTS.json" else same(n, b),
        "no manifest": lambda n, b: [] if n == "MANIFEST.json" else same(n, b),
        "no database": lambda n, b: [] if n == "cards.db" else same(n, b),
        "another database": lambda n, b: [(n, b[:-1] + b"x")] if n == "cards.db" else same(n, b),
        "a file is missing": lambda n, b: [] if n.endswith("1.jpg") else same(n, b),
        "a file twice": lambda n, b: same(n, b) * (1 + n.endswith("1.jpg")),
        "manifest is a list": lambda n, b: [(n, b"[1]")] if n == "MANIFEST.json" else same(n, b),
    }.items():
        rewrite(p, bad, change)
        assert "damaged" in refused(box, bad), name
    assert "no backup file" in refused(box, tmp_path / "nothing.tgz")
    assert ids(box.db) == [1, 2, 3]


def test_a_database_that_is_damaged_inside_is_refused(box, tmp_path):
    import hashlib

    p, bad = box.make(), tmp_path / "bad.tgz"
    with tarfile.open(p) as t:
        db = bytearray(t.extractfile("cards.db").read())
        man = json.load(t.extractfile("MANIFEST.json"))
    db[4096 : 2 * 4096] = b"\x55" * 4096
    man["cards_db_sha256"] = hashlib.sha256(db).hexdigest()  # damaged before the backup was made
    new = {"cards.db": bytes(db), "MANIFEST.json": json.dumps(man).encode()}
    rewrite(p, bad, lambda n, b: [(n, new.get(n, b))])
    assert "damaged" in refused(box, bad)


def test_a_backup_from_a_newer_scanner_is_refused(box):
    """It was put in place, and then the scanner refused to start with it."""
    sql(box.db, "PRAGMA user_version=99")
    p = box.make()
    sql(box.db, "PRAGMA user_version=0")
    assert "newer version" in refused(box, p)


def test_restore_says_which_photos_were_still_waiting(box):
    p = box.make()
    assert "waiting" not in restore.restore_backup(p, box.data)["message"]
    for f in ("a.bin", "a.json", "b.pdf", "b.json", "b.reading"):
        box.put("inbox/" + f, "x")
    assert "2 photos or PDFs that were still waiting" in restore.restore_backup(p, box.data)["message"]


@pytest.mark.parametrize(
    "name", ["data/../evil.txt", "data//etc/evil", "/evil.txt", "evil.txt", "data/a/../../evil", "data/a\\evil"]
)
def test_files_outside_the_data_folder_are_refused(box, tmp_path, name):
    bad = tmp_path / "bad.tgz"
    rewrite(box.make(), bad, lambda n, b: [(n, b)] + ([(name, b"x")] if n == "cards.db" else []))
    assert "not a scanner backup" in refused(box, bad)
    assert not [f for _, _, fs in os.walk(tmp_path) for f in fs if "evil" in f]


def test_links_in_an_archive_are_never_made(box, tmp_path):
    link = tarfile.TarInfo("data/uploads/link.jpg")
    link.type, link.linkname = tarfile.SYMTYPE, str(tmp_path / "secret.txt")
    p, bad = box.make(), tmp_path / "bad.tgz"

    def change(n, b):
        if n == "CONTENTS.json":
            b = json.dumps(json.loads(b) | {"files": 2}).encode()
        return [(n, b)] + ([(link, b"")] if n == "cards.db" else [])

    rewrite(p, bad, change)
    assert restore.restore_backup(str(bad), box.data)["ok"]
    assert os.listdir(os.path.join(box.data, "uploads")) == ["1.jpg"]


def test_an_empty_backup_is_refused(box):
    sql(box.db, "DELETE FROM cards")
    p = box.make()
    scan(box.db, 1)
    assert "no cards" in refused(box, p)


def test_restore_while_the_scanner_runs_is_refused(box):
    p = box.make()
    fd = os.open(os.path.join(box.data, ".workers.lock"), os.O_RDWR | os.O_CREAT)
    try:
        assert paths.try_lock(fd)
        assert "still running" in refused(box, p)
    finally:
        os.close(fd)
    assert restore.restore_backup(p, box.data)["ok"]


def test_disk_full_while_unpacking(box, monkeypatch):
    p = box.make()
    real = restore._copy

    def copy(src, dst=None):
        if dst and dst.endswith(".jpg"):
            raise OSError(28, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(restore, "_copy", copy)
    assert "No space left" in refused(box, p)


def test_a_file_that_cannot_be_moved_puts_everything_back(box, monkeypatch):
    """Windows: another program has a photo open. Whichever move fails, the data is as it was."""
    p = box.make()
    changed(box)
    real, n = restore._move, 0
    for fail in range(1, 40):
        calls = []

        def move(src, dst):
            calls.append(src)
            if len(calls) == fail:
                raise PermissionError(13, "in use", src)
            real(src, dst)

        monkeypatch.setattr(restore, "_move", move)
        if len(calls) < fail and restore.safety_copies(box.data):
            break
        before = box.tree()
        r = restore.restore_backup(p, box.data)
        if r["ok"]:
            break
        assert "as it was" in r["message"] and box.tree() == before, fail
        assert not [x for x in os.listdir(box.data) if x.startswith((".restore", "before"))], fail
        n += 1
    assert n >= 5 and ids(box.db) == [1, 2, 3]


# ---------------------------------------------------------------- restore: killed at any point
class Killed(BaseException):
    pass


def killed_at(monkeypatch, k, fn):
    """Run fn; the process 'dies' at the k-th change of the disk: nothing after it happens, clean-up code included."""
    n = [0]
    with monkeypatch.context() as m:
        for mod, names in ((os, ("rename", "replace", "remove", "rmdir", "makedirs")), (shutil, ("rmtree",))):
            for name in names:
                real = getattr(mod, name)

                def step(*a, _real=real, **kw):
                    n[0] += 1
                    if n[0] >= k:
                        raise Killed
                    return _real(*a, **kw)

                m.setattr(mod, name, step)
        try:
            return fn()
        except Killed:
            return Killed


def test_a_restore_killed_at_any_step_ends_well(box, tmp_path, monkeypatch):
    p = box.make()
    new = box.tree()
    changed(box)
    box.put("deleted_cards.json", "{}")
    old, seen, start = box.tree(), set(), str(tmp_path / "start")
    shutil.copytree(box.data, start)
    for k in range(1, 200):
        shutil.rmtree(box.data)
        shutil.copytree(start, box.data)
        for c in restore.safety_copies(box.data):
            shutil.rmtree(c)
        done = killed_at(monkeypatch, k, lambda: restore.restore_backup(p, box.data))
        if done is not Killed:
            break
        if k % 3 == 0:  # and killed again while the next start finishes it
            killed_at(monkeypatch, 1 + k % 7, lambda: restore.finish_interrupted(box.data))
        for d in ("uploads", "thumbs"):  # importing the app makes these before it looks at an interrupted restore
            os.makedirs(os.path.join(box.data, d), exist_ok=True)
        r = restore.finish_interrupted(box.data)
        t = box.tree()
        assert t in (old, new), (k, t)
        seen.add(t == new)
        if t == new:
            (kept,) = restore.safety_copies(box.data)
            assert box.tree(kept) == old, k
            assert r is None or r["ok"] and r["safety_copy"] == kept
        else:
            assert r is None and restore.safety_copies(box.data) == [], k
        assert not [n for n in os.listdir(box.data) if n.startswith(".restore")], k
        assert restore.finish_interrupted(box.data) is None
    assert done["ok"] and k > 20 and seen == {True, False}


def test_a_restore_in_a_process_that_is_killed(box):
    """The same with a real process that ends without any clean-up, half-way through the moves."""
    p = box.make()
    new = box.tree()
    changed(box)
    old = box.tree()
    code = (
        "import os, sys\nfrom app import restore\nreal, n = os.rename, []\n"
        "def rename(a, b):\n    n.append(a)\n    os._exit(9) if len(n) == 4 else real(a, b)\n"
        "os.rename = rename\nrestore.restore_backup(sys.argv[1], sys.argv[2])"
    )
    r = subprocess.run([sys.executable, "-c", code, p, box.data], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 9, r.stderr
    with pytest.raises(RuntimeError, match="interrupted"):  # no backup of a half-restored folder
        box.make()
    r = restore.finish_interrupted(box.data)
    assert r["ok"] and r["cards"] == 3 and box.tree() == new and box.tree(r["safety_copy"]) == old


def test_unpacked_files_that_are_gone_bring_the_old_data_back(box, monkeypatch):
    p = box.make()
    changed(box)
    old, real, n = box.tree(), restore._move, []

    def move(src, dst):
        n.append(src)
        if len(n) == 4:
            raise Killed
        real(src, dst)

    monkeypatch.setattr(restore, "_move", move)
    with pytest.raises(Killed):
        restore.restore_backup(p, box.data)
    (work,) = [x for x in os.listdir(box.data) if x.startswith(".restore-")]
    shutil.rmtree(os.path.join(box.data, work))
    r = restore.finish_interrupted(box.data)
    assert r["ok"] is False and "taken back" in r["message"] and box.tree() == old


def test_the_server_finishes_a_restore_before_anything_else(monkeypatch):
    import asyncio
    from app import main

    seen = []
    monkeypatch.setattr(main._restore, "finish_interrupted", lambda d: seen.append(d))
    monkeypatch.setattr(main, "_startup_checks", lambda: (_ for _ in ()).throw(RuntimeError("stop here")))
    with pytest.raises(RuntimeError, match="stop here"):
        asyncio.run(main._lifespan(main.app).__aenter__())
    assert seen == [paths.DATA]


def test_the_scanner_does_not_start_during_a_restore(box):
    os.makedirs(os.path.join(box.data, ".restore-1"))
    fd = os.open(os.path.join(box.data, ".workers.lock"), os.O_RDWR | os.O_CREAT)
    try:
        assert paths.try_lock(fd)
        with pytest.raises(restore.RestoreError, match="restore is running"):
            restore.finish_interrupted(box.data)
    finally:
        os.close(fd)
    assert restore.finish_interrupted(box.data) is None and not os.path.exists(os.path.join(box.data, ".restore-1"))


# ---------------------------------------------------------------- restore: what must not be undone by it
def delete_on_request(db, cid):
    sql(
        db,
        ("DELETE FROM cards WHERE id=?", (cid,)),
        ("INSERT INTO card_history(card_id,ts,action) VALUES(?,9999,'deleted_on_request')", (cid,)),
    )


@pytest.mark.parametrize("listed", [None, '{"2": {"dele', "[]", '{"2": {"deleted": 9999, "created": 1002.0}}'])
def test_people_removed_on_request_stay_removed(box, listed):
    """The list of removed cards may be damaged, or miss the last one (a crash just after the delete): the history of the
    current database makes up for it."""
    p = box.make()
    delete_on_request(box.db, 2)
    scan(box.db, 4)
    delete_on_request(box.db, 4)  # not in the backup: nothing to remember
    if listed:
        box.put("deleted_cards.json", listed)
    assert restore.restore_backup(p, box.data)["ok"]
    with open(os.path.join(box.data, "deleted_cards.json")) as fh:
        assert json.load(fh) == {"2": {"deleted": 9999, "created": 1002.0}}  # the scanner deletes it when it starts


def test_another_card_with_the_same_number_is_not_deleted(box, tmp_path):
    """A backup of another scanner: its card 2 was scanned at another moment."""
    p = box.make()
    sql(box.db, "UPDATE card_history SET ts=ts+5 WHERE card_id=2")
    delete_on_request(box.db, 2)
    assert restore.restore_backup(p, box.data)["ok"]
    assert not os.path.exists(os.path.join(box.data, "deleted_cards.json"))


def test_staff_deactivated_after_the_backup_stay_deactivated(box):
    sql(box.db, "INSERT INTO sessions VALUES('t1',1),('t2',2)")
    p = box.make()
    scan(box.db, 4, 5)
    sql(
        box.db,
        "UPDATE users SET active=0 WHERE username='rae'",
        "INSERT INTO users(username,role) VALUES('new','admin')",
    )
    r = restore.restore_backup(p, box.data)
    assert sql(box.db, "SELECT username, active FROM users ORDER BY id") == [("ada", 1), ("rae", 0)]
    assert sql(box.db, "SELECT token FROM sessions") == [("t1",)]
    assert "Still deactivated: rae." in r["message"] and "Admin > Reviewers" in r["message"]
    ((who, what),) = sql(box.db, "SELECT username, event FROM auth_log")
    assert who == "restore" and "(3 cards)" in what
    sql(box.db, "INSERT INTO cards(created) VALUES(1)")
    assert ids(box.db)[-1] == 6  # numbers used since the backup are not given out again


def test_a_restore_never_leaves_the_scanner_without_an_admin(box):
    p = box.make()
    sql(box.db, "UPDATE users SET active=0", "INSERT INTO users(username,role) VALUES('new','admin')")
    r = restore.restore_backup(p, box.data)
    assert sql(box.db, "SELECT username, active FROM users ORDER BY id") == [("ada", 1), ("rae", 0)]
    assert "Still deactivated: rae." in r["message"]


def test_a_damaged_current_database_is_no_obstacle(box):
    p = box.make()
    box.put("cards.db", "this is no longer a database" * 500)
    r = restore.restore_backup(p, box.data)
    assert r["ok"] and ids(box.db) == [1, 2, 3] and "can't be read" in r["message"]


# ---------------------------------------------------------------- making backups
def leftovers(folder):
    return [f for f in os.listdir(folder) if not f.endswith(".tgz")]


def test_a_backup_needs_a_database(box):
    """A missing database used to be created on the spot and backed up as a success with 0 cards."""
    os.remove(box.db)
    with pytest.raises(RuntimeError, match="no cards database"):
        box.make()
    assert not os.path.exists(box.db)


def test_a_failed_backup_leaves_no_copy_of_the_database(box, monkeypatch):
    with open(box.db, "r+b") as fh:  # damaged pages
        fh.seek(4096)
        fh.write(b"\x55" * 8192)
    for _ in range(3):
        with pytest.raises(RuntimeError, match="database"):
            box.make()
    assert os.listdir(box.bk) == []
    rc, out = cli(box)
    assert rc == 1 and "Traceback" not in out


def test_leftovers_of_a_killed_backup_are_removed_but_not_a_running_one(box):
    os.makedirs(box.bk)
    for f, age in ((".cards-1.db", 3), ("gac-backup-1.tgz.part", 3), (".cards-2.db", 1), ("notes.txt", 99)):
        p = os.path.join(box.bk, f)
        open(p, "w").close()
        os.utime(p, (time.time() - age * 3600,) * 2)
    box.make()
    assert sorted(leftovers(box.bk)) == [".cards-2.db", "notes.txt"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no file modes")
def test_backups_are_private_files_from_the_first_byte(box, monkeypatch):
    modes, real = [], backup.sqlite3.connect

    def connect(p, *a, **kw):
        if ".cards-" in p:
            modes.append(os.stat(p).st_mode & 0o777)
        return real(p, *a, **kw)

    monkeypatch.setattr(backup.sqlite3, "connect", connect)
    assert os.stat(box.make()).st_mode & 0o777 == 0o600 and modes == [0o600]


def test_no_space_and_no_drive_are_said_in_plain_words(box, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(backup.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**9, 10**9, 1000))
        with pytest.raises(RuntimeError, match="not enough free space"):
            box.make()
    assert leftovers(box.bk) == []
    c = sqlite3.connect(box.db)  # new cards wait in cards.db-wal, which can be much larger than cards.db
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("INSERT INTO cards(fields) VALUES(?)", ("x" * 300_000,))
    c.commit()
    with monkeypatch.context() as m:
        m.setattr(backup.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**9, 10**9, 300_000))
        with pytest.raises(RuntimeError, match="not enough free space"):
            box.make()
    c.close()
    with pytest.raises(RuntimeError, match="check that the drive is connected"):
        box.make(dest=os.path.join(box.db, "a file is no folder"))


def test_a_failing_backup_drive_is_not_reported_as_a_damaged_database(box, monkeypatch):
    real = sqlite3.connect

    class Full(sqlite3.Connection):  # a real "database or disk is full"
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.execute("PRAGMA max_page_count=1")

    connect = lambda p, *a, **kw: real(p, *a, **kw, **({"factory": Full} if ".cards-" in p else {}))
    monkeypatch.setattr(backup.sqlite3, "connect", connect)
    with pytest.raises(RuntimeError, match="could not be copied to .*full"):
        box.make()


@pytest.mark.skipif(os.name == "nt", reason="not possible in a Windows file name")
def test_a_file_name_that_a_restore_refuses_does_not_stop_the_backup(box):
    box.put("uploads/a\\b.jpg", "x")
    man = backup.verify(box.make())
    assert (man["files"], man["unread_names"]) == (1, ["uploads/a\\b.jpg"])


def test_an_unreadable_file_is_skipped_and_named(box, monkeypatch, cards_now):
    """Windows: a photo locked by another program used to stop the whole backup, night after night."""
    box.put("uploads/2.jpg", "photo 2")

    def locked(p, *a, **kw):
        if str(p).endswith("1.jpg"):
            raise PermissionError(13, "in use")
        return open(p, *a, **kw)

    monkeypatch.setattr(backup, "open", locked, raising=False)
    man = backup.verify(box.make())
    assert (man["files"], man["unread"], man["unread_names"]) == (1, 1, ["uploads/1.jpg"])
    backup.run()
    assert "uploads/1.jpg" in backup.status()["problem"]["text"]


def test_corrected_test_cards_and_stray_databases_are_left_out(box):
    box.put("corrections/card1_a.jpg", "a copy of a card photo")
    box.put("backup-status.json", "{}")
    box.put("before-restore-20260101-000000/uploads/old.jpg", "old")
    with tarfile.open(box.make()) as t:
        assert t.getnames() == ["MANIFEST.json", "cards.db", "data/uploads/1.jpg", "CONTENTS.json"]
    out = os.path.join(
        box.bk, "db.sqlite"
    )  # GAC_DB elsewhere: the stale data/cards.db must not replace it in a restore
    shutil.copy(box.db, out)
    with tarfile.open(box.make(db=out)) as t:
        assert "data/cards.db" not in t.getnames()


# ---------------------------------------------------------------- which backups are kept
def fake(folder, *cards, days_ago=None):
    """One backup file per number of cards, a day apart, the last one today."""
    os.makedirs(folder, exist_ok=True)
    for i, n in enumerate(cards):
        t = datetime.datetime.now() - datetime.timedelta(days=(len(cards) - 1 - i) if days_ago is None else days_ago)
        p = os.path.join(folder, f"gac-backup-{t:%Y%m%d-%H%M%S}.tgz")
        with tarfile.open(p, "w:gz") as f:
            backup._add(f, "MANIFEST.json", {"made": t.timestamp(), "cards": n})
    return p


def kept(folder):
    return [backup.info(p)["cards"] for p in backup.listing(folder)]


@pytest.mark.parametrize(
    "cards, left",
    [
        ([500] * 9, [500] * 7),
        ([500] * 7 + [0] * 9, [500] * 7 + [0] * 7),  # a wiped data folder pushes out nothing
        ([510, 500, 500] + [3, 4, 5, 6, 7, 8, 9], [500, 3, 4, 5, 6, 7, 8, 9]),  # and people went on scanning
        ([500] + [300] * 8, [300] * 7),  # a normal change
        ([5, 5, 1, 1, 1, 1, 1, 1, 1], [1] * 7),  # a handful of test cards is no loss
        ([500] + [200, 210, 220, 230, 240, 250, 260], [200, 210, 220, 230, 240, 250, 260]),  # caught up
    ],
)
def test_which_backups_are_kept(tmp_path, cards, left):
    fake(str(tmp_path), *cards)
    backup.prune(str(tmp_path), 7)
    assert kept(str(tmp_path)) == left


def test_the_backup_from_before_a_drop_goes_after_30_days(tmp_path):
    fake(str(tmp_path), 500, days_ago=31)
    fake(str(tmp_path), *[3] * 7)
    backup.prune(str(tmp_path), 7)
    assert kept(str(tmp_path)) == [3] * 7


def test_no_backup_is_kept_for_more_than_30_days_but_the_newest_with_cards_stays(tmp_path):
    """The office uses the scanner around events: seven backups could be a year old, with everybody deleted since."""
    d = str(tmp_path)
    for days in (300, 200, 100, 31, 29, 3):
        fake(d, 500 + days, days_ago=days)
    backup.prune(d, 7)
    assert kept(d) == [529, 503]
    os.remove(backup.listing(d)[0])
    os.remove(backup.listing(d)[0])
    fake(d, 540, days_ago=200)
    fake(d, 520, days_ago=100)
    fake(d, 0, days_ago=90)
    backup.prune(d, 7)
    assert kept(d) == [520], "the newest one with cards"
    fake(d, 0, days_ago=60)  # nothing but this is known to be readable
    os.remove(backup.listing(d)[0])
    backup.prune(d, 7)
    assert kept(d) == [0]


def test_after_a_long_break_a_few_new_cards_do_not_push_out_the_last_good_backup(tmp_path):
    """The scanner is opened again after the summer with an empty data folder, and three cards are scanned."""
    d = str(tmp_path)
    for days in (62, 61, 60):
        fake(d, 500, days_ago=days)
    fake(d, 3)
    backup.prune(d, 7)
    assert kept(d) == [500, 3]
    for days in range(1, 7):
        fake(d, 3, days_ago=days)
    backup.prune(d, 7)
    assert kept(d) == [3] * 7


def test_a_clock_that_jumped_back_does_not_delete_the_new_backup(box):
    for i in range(7):
        shutil.copy(box.make(), os.path.join(box.bk, f"gac-backup-2099010{i + 1}-023000.tgz"))
        os.remove(backup.listing(box.bk)[0])
    p = box.make()
    assert os.path.exists(p) and len(backup.listing(box.bk)) == 8


def test_list_of_backups(box):
    p = box.make()
    sql(box.db, "DELETE FROM cards")
    shutil.copy(box.make(), os.path.join(box.bk, "gac-backup-20260102-023000.tgz"))
    with open(os.path.join(box.bk, "gac-backup-20260101-023000.tgz"), "w") as fh:
        fh.write("damaged")
    got = [(b["cards"], b["ok"]) for b in restore.list_backups(box.bk)]
    assert got == [(0, False), (3, True), (0, False), (None, False)]
    b = restore.list_backups(box.bk)[1]
    assert b["path"] == p and abs(b["made_at"] - time.time()) < 60
    assert restore.list_backups(os.path.join(box.bk, "nothing here")) == []


# ---------------------------------------------------------------- when they are made
def at(day, h, m=0):
    return datetime.datetime(2027, 1, day, h, m)  # 4 January 2027 is a Monday


@pytest.mark.parametrize(
    "made, now, due",
    [
        (None, at(5, 9), True),
        (at(4, 9, 10), at(5, 9), True),  # yesterday morning's: this is the PC that is off at night
        (at(5, 9, 10), at(5, 16), False),
        (at(5, 9, 10), at(6, 2, 20), False),
        (at(5, 9, 10), at(6, 2, 31), True),
        (at(5, 2, 31), at(5, 9), False),  # a PC that is always on
        (at(9, 9), at(5, 9), True),  # dated in the future: the clock was wrong for a while
    ],
)
def test_when_a_backup_is_due(box, made, now, due):
    if made:
        os.makedirs(box.bk)
        open(os.path.join(box.bk, f"gac-backup-{made:%Y%m%d-%H%M%S}.tgz"), "w").close()
    assert backup.due(now) is due


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the time zone can't be changed here")
def test_one_backup_in_the_night_the_clocks_go_forward(box, monkeypatch):
    """02:30 doesn't exist then; it counted as 03:30, so three more backups were made and three good ones deleted."""
    os.makedirs(box.bk)
    open(os.path.join(box.bk, "gac-backup-20270314-030000.tgz"), "w").close()
    try:
        with monkeypatch.context() as m:
            m.setenv("TZ", "America/New_York")
            time.tzset()
            assert not any(backup.due(datetime.datetime(2027, 3, 14, 3, k)) for k in (0, 10, 20, 30, 40))
            assert backup.due(datetime.datetime(2027, 3, 15, 2, 40))
    finally:
        time.tzset()


@pytest.mark.parametrize("asleep", [False, True])
def test_office_computer_makes_a_backup_every_working_day(monkeypatch, asleep):
    """The real loop on a virtual clock: on from 9 to 17, Monday to Friday, then shut down (or a laptop that is closed)."""
    now, made = [at(4, 9)], []
    on = lambda t: t.weekday() < 5 and 9 <= t.hour < 17

    class Off(BaseException):
        pass

    def sleep(s):
        for _ in range(int(s // 60)):
            now[0] += datetime.timedelta(minutes=1)
            if not on(now[0]):
                while not on(now[0]):
                    now[0] += datetime.timedelta(minutes=1)
                if not asleep:
                    raise Off
        if now[0] > at(30, 0):
            raise KeyboardInterrupt

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0]

    monkeypatch.setattr(backup, "_busy_since", 0)
    monkeypatch.setattr(backup, "listing", lambda dest=None: made)
    monkeypatch.setattr(backup, "made_at", lambda t: t.timestamp())
    monkeypatch.setattr(backup, "run", lambda: made.append(now[0]))
    monkeypatch.setattr(backup, "datetime", type("D", (), {"datetime": Clock, "timedelta": datetime.timedelta}))
    monkeypatch.setattr(backup, "time", type("T", (), {"sleep": staticmethod(sleep), "time": time.time}))
    while now[0] < at(30, 0):
        try:
            backup._loop()
        except Off:
            continue
        except KeyboardInterrupt:
            break
    assert [t.day for t in made] == [d for d in range(4, 30) if at(d, 9).weekday() < 5]


# ---------------------------------------------------------------- what an admin sees
def restarted(monkeypatch):
    monkeypatch.setattr(backup, "STATE", dict.fromkeys(backup.STATE))


def test_a_failure_survives_a_restart_and_goes_after_a_good_backup(box, monkeypatch, cards_now):
    backup.run()
    good = backup.status()
    assert good["problem"] is None and good["last_at"]
    monkeypatch.setenv("GAC_BACKUP_DIR", os.path.join(box.db, "drive that is not connected"))
    for _ in range(3):
        backup.run()
    restarted(monkeypatch)
    st = backup.status()
    assert "check that the drive is connected" in st["last_error"] and st["last_at"] >= good["last_at"]
    assert "last good backup is from " + time.strftime("%Y-") in st["problem"]["text"]
    assert len([e for e in cards_now[1:] if "FAILED" in e]) == 1  # one line in the audit log, not one per try
    monkeypatch.setenv("GAC_BACKUP_DIR", box.bk)
    box.make(dest=box.bk)  # by hand
    assert backup.status()["last_error"] is None
    backup.run()
    restarted(monkeypatch)
    assert backup.status()["problem"] is None


def one_look(monkeypatch):
    """The schedule wakes up once."""
    waits = iter([None])

    class Off(BaseException):
        pass

    def sleep(s):
        if next(waits, Off) is Off:
            raise Off

    with monkeypatch.context() as m:
        m.setattr(backup.time, "sleep", sleep)
        with pytest.raises(Off):
            backup._loop()


def test_a_backup_folder_that_cannot_be_opened_is_a_problem(box, monkeypatch, cards_now):
    """Docker with a USB folder that belongs to root: no backups were made, and the page about it answered 500."""
    monkeypatch.setenv("GAC_BACKUP", "1")
    box.make()
    real = os.listdir

    def listdir(p="."):
        if p == box.bk:
            raise PermissionError(13, "Permission denied", p)
        return real(p)

    with monkeypatch.context() as m:
        m.setattr(os, "listdir", listdir)
        assert box.bk in backup.status()["problem"]["text"]  # also before the first try
        one_look(m)
        one_look(m)
        restarted(m)
        text = backup.status()["problem"]["text"]
        assert box.bk in text and "Permission denied" in text and backup.status()["last_error_at"]
    assert len([e for e in cards_now[1:] if "FAILED" in e]) == 1
    assert backup.status()["problem"] is None  # the folder is back, with today's backup in it


def test_no_backup_for_days_is_a_problem(box, monkeypatch, cards_now):
    assert backup.status()["problem"] is None  # a new install
    backup._record(since=time.time() - 4 * 86400)
    assert "no good backup yet" in backup.status()["problem"]["text"]
    fake(box.bk, 3, days_ago=2)
    assert backup.status()["problem"] is None  # a weekend
    shutil.rmtree(box.bk)
    fake(box.bk, 3, days_ago=4)
    assert "more than 3 days" in backup.status()["problem"]["text"]
    monkeypatch.setenv("GAC_BACKUP", "0")
    assert backup.status()["problem"] is None  # switched off on purpose


def test_no_alarm_after_a_long_weekend(box, monkeypatch, cards_now):
    """The backup is minutes away: the red bar showed up every Monday morning, so nobody would have read it any more."""
    monkeypatch.setenv("GAC_BACKUP", "1")
    fake(box.bk, 3, days_ago=4)
    seen = []

    def look():
        seen.append((backup.status()["problem"] or {}).get("key", "")[:3])

    with monkeypatch.context() as m:
        m.setattr(backup, "due", lambda: look() or True)  # the wait is over, the backup begins
        m.setattr(backup, "run", lambda: (m.setattr(backup, "_busy_since", backup._busy_since - 3600), look()))  # hangs
        one_look(m)
        look()  # waiting again, as after a start or when a closed laptop is opened
    assert seen == ["", "old", ""]


def short_days(monkeypatch, *days):
    """The scanner is started on these days of January and closed after 8 minutes: the real start() and loop.
    -> the days on which the admin is told to leave it open"""
    told = []

    class Closed(BaseException):
        pass

    def closed(seconds):
        assert seconds > 8 * 60
        raise Closed

    class Thread:
        def __init__(self, target, **kw):
            self.start = target

    for d in days:
        clock = types.SimpleNamespace(**vars(time))
        clock.time, clock.sleep = at(d, 9).timestamp, closed
        with monkeypatch.context() as m:
            m.setattr(backup, "time", clock)
            m.setattr(backup, "threading", types.SimpleNamespace(Thread=Thread))
            restarted(m)
            with pytest.raises(Closed):
                backup.start()
            if p := backup.status()["problem"]:
                assert "leave it open until then" in p["text"]
                told.append(d)
    return told


@pytest.mark.parametrize("backups", [0, 1])
def test_a_scanner_that_is_never_open_for_10_minutes_is_a_problem(box, monkeypatch, cards_now, backups):
    """It never got another backup, and nobody was told."""
    if backups:
        os.rename(fake(box.bk, 3), os.path.join(box.bk, "gac-backup-20270104-120000.tgz"))
    assert short_days(monkeypatch, *range(4, 14)) == list(range(8, 14))


def test_short_starts_after_a_holiday_are_no_problem_yet(box, monkeypatch, cards_now):
    os.rename(fake(box.bk, 3), os.path.join(box.bk, "gac-backup-20270104-120000.tgz"))
    assert short_days(monkeypatch, 4, 20, 20, 20, 21, 22) == [22]


def test_far_fewer_cards_than_in_a_backup_is_a_problem(box, cards_now):
    p = fake(box.bk, 500)
    cards_now[0] = 0
    pr = backup.status()["problem"]
    assert "has 0 cards" in pr["text"] and "has 500" in pr["text"] and os.path.basename(p) in pr["key"]
    cards_now[0] = 400
    assert backup.status()["problem"] is None


def test_the_public_demo_makes_no_backups(box, monkeypatch):
    """It promises to wipe what visitors upload; backups kept it."""
    started = []
    monkeypatch.setattr(
        backup.threading, "Thread", lambda **kw: started.append(kw["name"]) or type("T", (), {"start": lambda s: 0})()
    )
    monkeypatch.setenv("GAC_DEMO", "1")
    backup.start()
    assert started == [] and backup.status()["enabled"] is False  # Settings doesn't promise a first backup either
    monkeypatch.setenv("GAC_DEMO", "0")
    backup.start()
    assert started == ["nightly-backup"]


# ---------------------------------------------------------------- command line and Docker
def cli(box, *a):
    r = subprocess.run(
        [sys.executable, "-m", "app.backup", *a], cwd=ROOT, env=dict(os.environ), capture_output=True, text=True
    )
    return r.returncode, r.stdout + r.stderr


def test_command_line(box):
    rc, out = cli(box)
    assert rc == 0 and "3 cards from " + box.data in out
    p = out.strip().splitlines()[-1]
    with open(os.path.join(box.bk, "gac-backup-20260101-023000.tgz"), "w") as fh:
        fh.write("damaged")
    rc, out = cli(box, "--list")  # one damaged file used to end the list with a traceback
    assert rc == 0 and "3 cards  " + p in out and "DAMAGED" in out
    changed(box)
    rc, out = cli(box, "--restore", os.path.basename(p))  # the name is enough: in Docker nobody knows the path
    assert rc == 0 and "Restored 3 cards" in out and ids(box.db) == [1, 2, 3]
    rc, out = cli(box, "--restore", "gac-backup-20260101-023000.tgz")
    assert rc == 1 and "damaged" in out and "Traceback" not in out and ids(box.db) == [1, 2, 3]


@pytest.mark.skipif(os.name == "nt", reason="the container's start script")
def test_the_container_runs_a_given_command(tmp_path):
    """'docker compose run --rm scanner python -m app.backup --restore F' used to start the web server."""
    r = subprocess.run(
        ["sh", os.path.join(ROOT, "docker-entrypoint.sh"), "echo", "restore this"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert r.stdout == "restore this\n"


# ---------------------------------------------------------------- the pilot zip and the public repository
def git(repo, *a):
    who = ("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run(["git", "-C", repo, *who, *a], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout


PRIVATE = (
    "data.before-restore-20261224-161121/uploads/REAL_0001.jpg",
    "data.before-restore-20261224-161121/inbox/WAITING_1.jpg",
    "data.before-restore-20261224-161121/mctrade_contacts.csv",
    "data.before-restore-20261224-161121/deleted_cards.json",
    "data.old/corrections/gt.json",
    "data Backups/gac-backup-20261224-023000.tgz",
    "data/before-restore-20261224-161121/uploads/REAL_0002.jpg",
    "data/ai-helper/api-key",
    "data/deleted_cards.json",
    "backups/gac-backup-20261224-023000.tgz",
    "mctrade_contacts.xlsx",
    ".env",
    "bench/real/card.jpg",
    "bench/real_gt.json",
)


def test_private_files_are_never_in_the_pilot_zip_or_offered_to_git(tmp_path):
    import zipfile

    repo = str(tmp_path / "scanner")
    tracked = {
        "scripts/build_zip.py": None,
        ".gitignore": None,
        "start.command": "run",
        "data/existing_contacts.csv": "sample",
    }
    for rel, text in tracked.items():
        p = os.path.join(repo, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if text is None:
            shutil.copy(os.path.join(ROOT, *rel.split("/")), p)
        else:
            with open(p, "w") as fh:
                fh.write(text)
    build = lambda: subprocess.run(
        [sys.executable, os.path.join(repo, "scripts", "build_zip.py")], capture_output=True, text=True
    )
    out = tmp_path / "gac-card-scanner-pilot.zip"
    r = build()
    assert r.returncode == 1 and "git checkout" in r.stderr and not out.exists()  # not: pack the folder then
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "first")
    for rel in PRIVATE:
        p = os.path.join(repo, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write("PRIVATE")
    with open(os.path.join(repo, "data", "existing_contacts.csv"), "w") as fh:
        fh.write("PRIVATE")  # the sample replaced by a real contacts export
    assert git(repo, "status", "--porcelain", "-uall").split() == ["M", "data/existing_contacts.csv"]
    r = build()
    assert r.returncode == 0 and "not committed" in r.stdout, r.stderr
    with zipfile.ZipFile(out) as z:
        names = {n.removeprefix("gac-card-scanner-pilot/") for n in z.namelist() if not n.endswith("/")}
        assert names == set(tracked) | {"COMMIT"}
        assert not [n for n in z.namelist() if b"PRIVATE" in z.read(n) and not n.endswith(".py")]
        assert "gac-card-scanner-pilot/data/uploads/" in z.namelist()
