"""Restore a backup: the one function behind `python -m app.backup --restore` and any screen that offers a restore.

Audit 2026-12. A restore has to work where the data folder can't be renamed (in Docker it is a mount point), must not touch
anything before the backup has proved to be good, and must survive a crash or a power cut at any moment:

  1. unpack the whole backup into <data>/.restore-<time>/ and check it there
  2. write <data>/.restore.json: which files go out (into a safety copy) and which come in
  3. do those moves; each one is a rename on the same disk, and going through the list again is harmless
  4. delete .restore.json

Stopped before 2, nothing has changed. Stopped after it, the next start of the scanner carries on (finish_interrupted).
"""

import contextlib, errno, glob, hashlib, json, os, shutil, sqlite3, tarfile, time, zlib
from . import backup, paths, store

WORK, JOURNAL, SAFETY = ".restore-", ".restore.json", "before-restore-"
FOLDERS = ("uploads", "exports", "inbox", "jobs_done", "thumbs")  # the scanner expects these


class RestoreError(RuntimeError):
    """The text is for the person who asked for the restore."""


def restore_backup(archive_path, data_dir, *, keep_current=True):
    """Put a backup in place of the data in data_dir. The scanner must be stopped. The backup is checked completely first,
    so with ok=False nothing has changed.

    -> {"ok": bool, "message": sentences for the person, "cards": number of cards restored,
        "made_at": when the backup was made (epoch seconds),
        "safety_copy": folder with the data from before, None with keep_current=False or when there was none}
    ok=False: cards, made_at and safety_copy are None."""
    data = os.path.abspath(data_dir)
    try:
        return _restore(os.path.abspath(archive_path), data, _db_path(data), keep_current)
    except RestoreError as e:
        return _no(str(e))
    except (OSError, sqlite3.Error) as e:
        return _no(f"The backup could not be restored: {e}")


def list_backups(backup_dir):
    """The backups in a folder, newest first -> [{"path", "made_at" (epoch seconds), "cards", "ok"}].
    A quick look at the start of each file. ok=False: can't be restored, because it can't be read (cards is None) or has
    no cards in it (cards is 0). restore_backup checks the whole file before it changes anything."""
    out = []
    for p in reversed(backup.listing(backup_dir)):
        man = backup.info(p) or {}
        n = man.get("cards")
        out.append({"path": p, "made_at": man.get("made") or backup.made_at(p), "cards": n, "ok": bool(n)})
    return out


def finish_interrupted(data_dir):
    """Called before the scanner opens its database: carry on with a restore that was cut off (crash, power cut).
    -> None when there was nothing to do, else a result like restore_backup's (ok=False: it was taken back).
    Raises RestoreError when it can't be finished now; the scanner must not start on half-restored data."""
    data = os.path.abspath(data_dir)
    if not os.path.isdir(data) or not any(n.startswith((WORK, JOURNAL)) for n in os.listdir(data)):
        return None
    with _stopped(data, "A restore is running on this data folder. Start the scanner when it has finished."):
        try:
            return _finish(data)
        except OSError as e:
            raise RestoreError(f"A restore was interrupted and can't be finished yet: {e}. Try again.") from e


def safety_copies(data_dir):
    """Folders with the data from before a restore, and database files if GAC_DB is outside the data folder. Nothing
    deletes them by itself, so Admin > Settings names them."""
    data = os.path.abspath(data_dir)
    folders = [
        p
        for pre in (os.path.join(data, SAFETY), data + "." + SAFETY)
        for p in glob.glob(glob.escape(pre) + "*")
        if os.path.isdir(p)
    ]
    return sorted(folders + glob.glob(glob.escape(_db_path(data) + "." + SAFETY) + "*"))


# ---------------------------------------------------------------- reading a backup
def read_archive(path, new=None, new_db=None):
    """Read a backup from end to end, which also checks the checksum gzip keeps of everything in it -> its manifest.
    With new and new_db: unpack the files into new/ and the database to new_db."""
    man, n, sha = {}, 0, None
    try:
        with tarfile.open(path, "r:gz") as t:
            for m in t:
                if m.name in ("MANIFEST.json", "CONTENTS.json"):
                    man.update(json.load(t.extractfile(m)))
                elif m.name == "cards.db":
                    sha = _copy(t.extractfile(m), new_db)
                elif not m.isdir():
                    rel = _safe(m.name)
                    n += 1
                    # links are never followed; what isn't backed up today isn't taken out of an older backup either
                    if new and m.isreg() and not backup.left_out(rel):
                        p = os.path.join(new, *rel.split("/"))
                        _copy(t.extractfile(m), p)
                        os.utime(p, (m.mtime, m.mtime))  # the retention clock of a photo without a card runs on this
            while t.fileobj.read(1 << 20):
                pass
    except RestoreError:
        raise
    except OSError as e:
        if e.errno not in (None, errno.EIO):  # None: gzip's own checksum error
            raise RestoreError(f"The backup could not be unpacked: {e.strerror or e}. Nothing was changed.") from e
        raise _damaged(e) from e
    except (tarfile.TarError, EOFError, zlib.error, ValueError, TypeError, AttributeError) as e:
        raise _damaged(e) from e
    if not sha or sha != man.get("cards_db_sha256") or n != man.get("files") or not isinstance(man.get("made"), float):
        raise _damaged("something is missing in it")
    return man


def _damaged(why):
    return RestoreError(
        f"This backup is damaged or incomplete ({str(why) or type(why).__name__}). Nothing was changed. "
        "Choose another backup."
    )


def _safe(name):
    """'data/uploads/x.jpg' -> 'uploads/x.jpg'. Anything that could land outside the data folder is refused."""
    rel = name[5:]
    if (
        not name.startswith("data/")
        or any(p in ("", ".", "..") for p in rel.split("/"))
        or "\\" in rel
        or (os.name == "nt" and ":" in rel)
    ):
        raise RestoreError(f"This is not a scanner backup: it has an unexpected file ({name}). Nothing was changed.")
    return rel


def _copy(src, dst=None):
    """Copy an open archive member to dst (if given) and on to the disk itself -> its sha256."""
    h = hashlib.sha256()
    if dst:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") if dst else contextlib.nullcontext() as out:
        while chunk := src.read(1 << 20):
            h.update(chunk)
            if out:
                out.write(chunk)
        if out:
            out.flush()
            os.fsync(out.fileno())  # the swap must not reach the disk before the files do
    return h.hexdigest()


def _count_cards(db):
    """The number of cards in an unpacked database, after SQLite's own check of it."""
    c = sqlite3.connect(db)
    try:
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise _damaged(ok)
        n = c.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        store.version(c)
    except store.NewerDatabase as e:  # the scanner would not start with it
        raise RestoreError(
            "This backup was made by a newer version of the scanner. Nothing was changed. Install the newest version first."
        ) from e
    except sqlite3.DatabaseError as e:
        raise _damaged(e) from e
    finally:
        c.close()
    if not n:
        raise RestoreError("This backup has no cards in it. Nothing was changed. Choose another backup.")
    return n


def _waiting(data):
    """Photos sent but not read yet belong to the data from before, so nobody reads them now. The message says so."""
    n = len(glob.glob(os.path.join(glob.escape(data), "inbox", "*.json")))
    what = "1 photo or PDF that was" if n == 1 else f"{n} photos or PDFs that were"
    return f" {what} still waiting to be read did not become a card: scan again." if n else ""


# ---------------------------------------------------------------- the restore itself
def _restore(archive, data, db, keep_current=True):
    if not os.path.isfile(archive):
        raise RestoreError(f"There is no backup file {archive}.")
    os.makedirs(data, exist_ok=True)
    with _stopped(data, "The scanner is still running on this data folder. Close it first, then restore again."):
        _finish(data)  # a restore that was cut off comes first
        stamp = t = time.strftime("%Y%m%d-%H%M%S")
        k = 1
        while any(t in p for p in safety_copies(data)):
            k += 1
            t = f"{stamp}-{k}"
        work, inside = WORK + t, _rel(db, data)
        new = os.path.join(data, work, "new")
        # GAC_DB outside the data folder: its new version waits next to it (a rename can't cross disks)
        new_db = os.path.join(new, inside) if inside else db + WORK + t
        try:
            os.makedirs(new)
            os.chmod(os.path.join(data, work), 0o700)
            man = read_archive(archive, new, new_db)
            cards = _count_cards(new_db)
            for d in FOLDERS:
                os.makedirs(os.path.join(new, d), exist_ok=True)
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(man["made"]))
            notes = _carry_over(data, db, new, new_db, f"restored the backup of {when} ({cards} cards)")
            stay = {_top(archive, data), _top(backup.backup_dir(), data)}  # backups kept inside the data folder
            out = [n for n in sorted(os.listdir(data)) if not (_stays(n) or n in stay)]
            j = {
                "work": work,
                "safety": SAFETY + t,
                "out": [[n, os.path.join(SAFETY + t, n)] for n in out],
                "in": [[os.path.join(work, "new", n), n] for n in sorted(os.listdir(new)) if n not in stay],
                "keep": keep_current,
                "cards": cards,
                "made_at": man["made"],
                "message": f"Restored {cards} {'card' if cards == 1 else 'cards'} from the backup of {when}. "
                "Cards and changes made after that are not in it." + _waiting(data) + notes,
            }
            if not inside:
                kept = db + "." + SAFETY + t
                j["out"] += [[db + s, kept + s] for s in ("", "-wal", "-shm", "-journal") if os.path.exists(db + s)]
                j["in"].append([new_db, db])
            _write_json(os.path.join(data, JOURNAL), j)
        except BaseException:
            _drop(data, db)
            raise
        try:
            _swap(data, j)
        except OSError as e:  # e.g. Windows: another program has one of the files open
            j["undo"] = True
            try:
                _write_json(os.path.join(data, JOURNAL), j)
                _undo(data, j)
            except OSError as e2:
                raise RestoreError(
                    f"The restore stopped half-way ({e}) and could not be taken back yet ({e2}). Close every program that "
                    "has a scanner file open, then start the scanner: it puts the old data back first."
                ) from e
            _drop(data, db)
            raise RestoreError(
                f"The restore stopped: {e}. The data is as it was. Is a file from the data folder open in another program?"
            ) from e
        return _done(data, j)


def _finish(data):
    """Carry on with what .restore.json says, then remove what an interrupted restore left behind."""
    try:
        with open(os.path.join(data, JOURNAL), encoding="utf-8") as fh:
            j = json.load(fh)
    except FileNotFoundError:
        j = None
    res = None
    if j and not j.get("undo") and os.path.isdir(os.path.join(data, j["work"])):
        _swap(data, j)
        res = _done(data, j)
    elif j:
        _write_json(os.path.join(data, JOURNAL), j | {"undo": True})  # cut off again: still back, not forward
        _undo(data, j)
        res = _no("A restore was interrupted and has been taken back: the cards are as they were before it.")
    _drop(data, _db_path(data))
    return res


def _swap(data, j):
    """The old files out, then the new ones in. Repeating it, after a crash at any point, ends in the same state."""
    p = lambda x: os.path.join(data, x)  # (an absolute path stays as it is: a GAC_DB outside the data folder)
    for cur, kept in j["out"]:
        if os.path.lexists(p(cur)) and not os.path.lexists(p(kept)):
            _move(p(cur), p(kept))
    _sync(data)
    for new, cur in j["in"]:
        if not os.path.lexists(p(new)):
            continue  # already in place
        if os.path.lexists(p(cur)):  # not the old one (that is out): e.g. an empty folder a scanner made while starting
            _aside(p(cur), p(j["safety"]))
        _move(p(new), p(cur))
    _sync(data)


def _undo(data, j):
    """Back to the state before the first move; can be repeated like _swap."""
    p = lambda x: os.path.join(data, x)
    if all(os.path.lexists(p(kept)) for _, kept in j["out"]):  # else no new file is in place yet
        for new, cur in j["in"]:
            if not os.path.lexists(p(new)) and os.path.lexists(p(cur)):
                _move(p(cur), p(new))
    for cur, kept in j["out"]:
        if os.path.lexists(p(kept)):
            if os.path.lexists(p(cur)):
                _aside(p(cur), p(j["work"]))
            _move(p(kept), p(cur))
    _sync(data)
    with contextlib.suppress(OSError):
        os.rmdir(p(j["safety"]))


def _done(data, j):
    try:
        os.remove(os.path.join(data, JOURNAL))
    except OSError as e:  # everything is in place; with the list still there the next start goes through it once more
        raise RestoreError(f"The backup is in place, but not finished ({e}). Start the scanner: it finishes it.") from e
    shutil.rmtree(os.path.join(data, j["work"]), ignore_errors=True)
    kept = os.path.join(data, j["safety"])
    outside = [k for _, k in j["out"] if os.path.isabs(k)]
    if not j["keep"]:
        shutil.rmtree(kept, ignore_errors=True)
        for k in outside:
            with contextlib.suppress(OSError):
                os.remove(k)
    if not os.path.isdir(kept):
        kept = None
    else:
        with contextlib.suppress(OSError):  # Docker: a mount point has no place beside it, so it stays inside
            os.rename(kept, data + "." + j["safety"])
            kept = data + "." + j["safety"]
    msg = j["message"]
    if j["keep"] and (kept or outside):
        msg += (
            f" The data from before is kept in {' and '.join(filter(None, [kept, *outside[:1]]))}. It holds contact "
            "details, so delete it once you have checked the cards."
        )
    return {"ok": True, "message": msg, "cards": j["cards"], "made_at": j["made_at"], "safety_copy": kept}


CLOUD = "key IN ('read_source','cloud_base_url','cloud_model')"


def _carry_over(data, db, new, new_db, event):
    """What was decided after the backup was made and must not be undone by it: people removed on request stay removed,
    staff who were deactivated stay deactivated, card numbers are not given out twice, cloud reading stays as it is now.
    -> sentences for the message"""
    listed = {}
    for folder in (new, data):  # the current list wins; a damaged one is made up for from the history below
        with (
            contextlib.suppress(OSError, ValueError, TypeError),
            open(os.path.join(folder, "deleted_cards.json")) as fh,
        ):
            listed.update(json.load(fh))
    notes = " Accounts and passwords are as they were then too: check Admin > Reviewers."
    c = sqlite3.connect(new_db)
    try:
        has = lambda t, db_="main": c.execute(f"SELECT 1 FROM {db_}.sqlite_master WHERE name=?", (t,)).fetchone()
        if has("auth_log"):
            c.execute("INSERT INTO auth_log(ts,username,event) VALUES(?,?,?)", (time.time(), "restore", event))
        if has("settings"):  # who gets the cards is decided on this computer, with a tick; never by an old backup
            c.execute(f"DELETE FROM settings WHERE {CLOUD}")
        c.commit()
        try:
            if os.path.isfile(db):
                c.execute("ATTACH DATABASE ? AS cur", (db,))
                if has("card_history") and has("card_history", "cur"):
                    listed = _deleted_since(c) | listed
                if has("users") and has("users", "cur"):
                    notes += _keep_deactivated(c)
                if has("settings") and has("settings", "cur"):
                    c.execute(f"INSERT INTO settings(key,value) SELECT key, value FROM cur.settings WHERE {CLOUD}")
                if has("sqlite_sequence") and has("sqlite_sequence", "cur"):
                    c.execute(
                        "UPDATE sqlite_sequence SET seq=MAX(seq, COALESCE((SELECT seq FROM cur.sqlite_sequence "
                        "WHERE name='cards'), 0)) WHERE name='cards'"
                    )
                c.commit()
        except sqlite3.DatabaseError as e:
            c.rollback()
            print("restore: the current database can't be read:", e, flush=True)
            notes += (
                " The current database can't be read, so staff who left and people who asked to be removed after that"
                " date may be back: check both."
            )
    finally:
        c.close()
    if listed:
        _write_json(os.path.join(new, "deleted_cards.json"), listed)
    return notes


def _deleted_since(c):
    """Deletes on request, from the current history: the list in deleted_cards.json can be damaged, or miss the last one.
    The card must have been scanned at the same moment in both databases, so a different card is never hit."""
    return {
        str(cid): {"deleted": ts, "created": created}
        for cid, ts, created in c.execute(
            "SELECT h.card_id, h.ts, k.created FROM cur.card_history h JOIN main.cards k ON k.id=h.card_id "
            "WHERE h.action='deleted_on_request' AND EXISTS (SELECT 1 FROM cur.card_history a JOIN main.card_history b "
            "ON b.card_id=a.card_id AND b.ts=a.ts AND b.action=a.action WHERE a.card_id=h.card_id AND a.action='scanned')"
        )
    }


def _keep_deactivated(c):
    gone = c.execute(
        "SELECT u.id, u.username, u.role FROM main.users u JOIN cur.users o ON o.username=u.username "
        "WHERE u.active=1 AND o.active=0"
    ).fetchall()
    left = {r[0] for r in c.execute("SELECT id FROM main.users WHERE active=1 AND role='admin'")} - {r[0] for r in gone}
    if not left:  # nobody could manage the scanner any more: leave the admins as they are in the backup
        gone = [r for r in gone if r[2] != "admin"]
    for uid, _, _ in gone:
        c.execute("UPDATE main.users SET active=0 WHERE id=?", (uid,))
        c.execute("DELETE FROM main.sessions WHERE user_id=?", (uid,))
    return f" Still deactivated: {', '.join(r[1] for r in gone)}." if gone else ""


# ---------------------------------------------------------------- helpers
def _no(message):
    return {"ok": False, "message": message, "cards": None, "made_at": None, "safety_copy": None}


def _db_path(data):
    """The database that belongs to this data folder: GAC_DB counts for the configured folder only."""
    db = os.environ.get("GAC_DB")
    if db and os.path.realpath(data) == os.path.realpath(backup.data_dir()):
        return os.path.abspath(db)
    return os.path.join(data, "cards.db")


@contextlib.contextmanager
def _stopped(data, why):
    """Holds the scanner's own lock: it isn't running now, and its workers can't start until we are done."""
    fd = os.open(os.path.join(data, ".workers.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not paths.try_lock(fd):
            raise RestoreError(why)
        yield
    finally:
        os.close(fd)


def _stays(name):
    """Not in a backup and not tied to its cards, so it stays where it is: the AI helper (3 GB), the app window's profile,
    corrected test cards (they have their own retention), logs (still open on Windows), the MC Trade contacts, backups."""
    return (
        name in backup.SKIP_DIRS.difference(FOLDERS)
        or name in backup.SKIP_FILES
        or name.endswith(".log")
        or name.startswith(("mctrade_contacts.", ".workers", SAFETY, WORK, JOURNAL, *backup.OWN))
    )


def _rel(path, folder):
    """path relative to folder, None when it isn't inside it."""
    try:
        r = os.path.relpath(os.path.realpath(path), os.path.realpath(folder))
    except ValueError:  # Windows: another drive
        return None
    return None if r in (".", "..") or r.startswith(".." + os.sep) else r


def _top(path, folder):
    r = _rel(path, folder)
    return r and r.split(os.sep)[0]


def _move(src, dst):
    """One rename. Windows: a virus scanner can hold a file it has just seen for a moment -> try again."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    for k in range(6):
        try:
            return os.rename(src, dst)
        except PermissionError:
            if os.name != "nt" or k == 5:
                raise
            time.sleep(0.5 * (k + 1))


def _aside(path, folder):
    """Make room at path: an empty folder goes, anything else is kept in folder under a free name."""
    with contextlib.suppress(OSError):
        os.rmdir(path)
        return
    k = 1
    while os.path.lexists(dst := os.path.join(folder, f"{os.path.basename(path)}.extra-{k}")):
        k += 1
    _move(path, dst)


def _write_json(p, obj):
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(obj, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(p + ".tmp", p)
    _sync(os.path.dirname(p))


def _sync(folder):
    """Renames reach the disk before the next step (Windows has no such call for a folder)."""
    with contextlib.suppress(OSError):
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _drop(data, db):
    """Remove unpacked files that are not needed (any more), and the list of moves with them."""
    for n in os.listdir(data):
        if n.startswith(JOURNAL):
            os.remove(os.path.join(data, n))
        elif n.startswith(WORK):
            shutil.rmtree(os.path.join(data, n), ignore_errors=True)
    for p in glob.glob(glob.escape(db + WORK) + "*"):
        with contextlib.suppress(OSError):
            os.remove(p)
