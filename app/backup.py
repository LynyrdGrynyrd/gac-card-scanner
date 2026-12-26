"""Round 8 (manager-r8 L-r8-2): scheduled nightly backup + tested restore.

A backup is ONE file: backups/gac-backup-YYYYmmdd-HHMMSS.tgz holding
  MANIFEST.json    when, card count, sha256 of cards.db (first, so a list of backups doesn't read all the photos)
  cards.db         a consistent copy made with SQLite's online backup API (safe while the scanner runs)
  data/...         card photos (uploads/), stored export files (exports/), the MC Trade template, settings files
  CONTENTS.json    how many files, and which could not be read (last: a copy that was cut off has none)
The MC Trade contacts export (data/mctrade_contacts.*) is NOT backed up: it is GAC's member list, kept only as long as an
admin leaves it uploaded (see Admin > Settings). Thumbnails, the AI/job inbox, corrected test cards and lock files are not
backed up either.
Seven backups are kept (BACKUP_KEEP), for up to 30 days; older ones are deleted, but never the last one with cards
(see prune). Put GAC_BACKUP_DIR on another disk (a USB drive, a synced folder) so a dead disk doesn't take the backups with it.

    python -m app.backup              make a backup now
    python -m app.backup --list       list backups
    python -m app.backup --verify F   read F completely and check it
    python -m app.backup --restore F  restore F, a path or a name from --list (the scanner must be stopped; the current data
                                      is kept). The work is done by app/restore.py.
"""

import os, sys, io, re, json, time, sqlite3, tarfile, hashlib, shutil, datetime, threading

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
KEEP = int(os.environ.get("BACKUP_KEEP", "7"))
KEEP_S = 30 * 86400  # a backup still holds the photos and the people that were deleted after it was made
# audit 2026-10 P0-9: never back up the AI helper (~3 GB model), the desktop window's browser profile (holds the session
# cookie), caches, logs or lock/instance files: only the cards database, photos, stored exports and admin uploads matter.
# corrections/ (the desktop app keeps it in the data folder) holds extra copies of card photos, only for measuring accuracy
# cloud/ holds the API key of cloud reading: an admin enters it again after a restore
SKIP_DIRS = {
    "thumbs",
    "inbox",
    "jobs_done",
    "__pycache__",
    "ai-helper",
    "webview",
    ".ruff_cache",
    "corrections",
    "cloud",
}
STATUS_FILE = "backup-status.json"
SKIP_FILES = {"app.log", "app.log.1", "instance.json", "restore-request.json", STATUS_FILE}
OWN = ("gac-backup-", ".cards-")  # backups (being made) themselves, when they are kept inside the data folder
RESTORE = ("before-restore-", ".restore")  # what app/restore.py keeps there: older data, unpacked files


def _skip(name):
    return (
        name.startswith(("mctrade_contacts.", ".workers", *OWN, *RESTORE))
        or name in SKIP_FILES
        or name.endswith((".db-wal", ".db-shm", ".db-journal", ".part", ".tmp", ".log", ".before-upgrade"))
    )


def _skip_dir(name):
    return name in SKIP_DIRS or name.startswith(RESTORE)


def left_out(rel):
    """True for a file (path inside the data folder, with /) that is never put in a backup."""
    *dirs, name = rel.split("/")
    # the database is in the backup as cards.db; a data/cards.db next to it is a stale one (GAC_DB points elsewhere)
    return rel == "cards.db" or _skip(name) or any(map(_skip_dir, dirs))


def data_dir():
    return os.environ.get("GAC_DATA_DIR") or os.path.join(ROOT, "data")


def db_path():
    if os.environ.get("GAC_DB"):
        return os.environ["GAC_DB"]
    if os.environ.get("GAC_DATA_DIR"):
        return os.path.join(os.environ["GAC_DATA_DIR"], "cards.db")
    try:
        from . import store

        return os.path.abspath(store.DB)
    except Exception:
        return os.path.join(data_dir(), "cards.db")


def backup_dir():
    """Audit 2026-10 P0-8: GAC_BACKUP_DIR if set. A packaged desktop app (GAC_DATA_DIR set) keeps them NEXT TO its data
    folder ('<data folder> Backups'), never inside the installed program, which an upgrade replaces and may be read-only.
    A source/developer install keeps <repo>/backups."""
    if os.environ.get("GAC_BACKUP_DIR"):
        return os.environ["GAC_BACKUP_DIR"]
    if os.environ.get("GAC_DATA_DIR"):
        return os.path.abspath(os.environ["GAC_DATA_DIR"]).rstrip("\\/") + " Backups"
    return os.path.join(ROOT, "backups")


def _files(data, dest, unread):
    """(path, path inside the data folder) of every file to back up; folders that can't be opened go to unread."""
    for dp, dns, fns in os.walk(data, onerror=lambda e: unread.append(os.path.relpath(e.filename, data))):
        # a backup folder inside the data folder: with it, every backup would hold all earlier ones
        dns[:] = [d for d in dns if not _skip_dir(d) and not _same(os.path.join(dp, d), dest)]
        for fn in fns:
            rel = os.path.relpath(os.path.join(dp, fn), data).replace(os.sep, "/")
            if left_out(rel):
                continue
            if "\\" in rel:  # possible on a Mac or Linux; a restore refuses such a name, so nothing could be restored
                unread.append(rel)
            else:
                yield os.path.join(dp, fn), rel


def _same(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def _owner_only(path, flags):
    return os.open(path, flags, 0o600)


def _no_folder(e, dest=None):
    return RuntimeError(
        f"the backup folder {dest or backup_dir()} can't be used ({e.strerror or e}): check that the drive is connected "
        "and that the scanner may open the folder"
    )


def make(dest=None, data=None, db=None, keep=KEEP):
    """-> path of the new backup file."""
    return _make(dest, data, db, keep)[0]


def _make(dest=None, data=None, db=None, keep=KEEP):
    """-> (path of the new backup file, its manifest)"""
    data, db, dest = data or data_dir(), db or db_path(), dest or backup_dir()
    if not os.path.isfile(db):  # sqlite3.connect would make an empty one, and the backup would look like a success
        raise RuntimeError(f"there is no cards database at {db}")
    if os.path.exists(os.path.join(data, ".restore.json")):
        raise RuntimeError("a restore was interrupted: start the scanner, it finishes the restore first")
    try:
        os.makedirs(dest, exist_ok=True)
        _clean(dest)
        free = shutil.disk_usage(dest).free
    except OSError as e:
        raise _no_folder(e, dest) from e
    unread = []
    need = 2 * (os.path.getsize(db) + _size(db + "-wal"))  # the copy, then the .tgz
    need += sum(_size(p) for p, _ in _files(data, dest, []))
    if free < need:  # checked first: a disk that is filled to the last byte stops the scanner from saving cards
        raise RuntimeError(f"not enough free space in {dest}: {need / 1e6:.0f} MB needed, {free / 1e6:.0f} MB free")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(dest, f"gac-backup-{stamp}.tgz")
    k = 1
    while os.path.exists(out):
        k += 1
        out = os.path.join(dest, f"gac-backup-{stamp}-{k}.tgz")
    tmp = f"{out}.{os.getpid()}.part"
    snap = os.path.join(dest, f".cards-{stamp}-{os.getpid()}.db")
    src = dst = None
    try:
        with open(snap, "xb", opener=_owner_only):  # it holds every contact in plain text: nobody else reads it
            pass
        src, dst = sqlite3.connect(db), sqlite3.connect(snap)
        with dst:
            src.backup(dst)
        n = (
            dst.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
            if dst.execute("SELECT name FROM sqlite_master WHERE name='cards'").fetchone()
            else 0
        )
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        dst.close()
        if ok != "ok":
            raise RuntimeError("database integrity check failed: " + ok)
        with open(snap, "rb") as fh:
            sha = hashlib.file_digest(fh, "sha256").hexdigest()
        files = 0
        with open(tmp, "xb", opener=_owner_only) as raw:
            with tarfile.open(fileobj=raw, mode="w:gz") as t:
                _add(t, "MANIFEST.json", {"made": time.time(), "cards": n, "cards_db_sha256": sha})
                t.add(snap, "cards.db")
                for p, rel in _files(data, dest, unread):
                    if os.path.basename(p) == os.path.basename(db):
                        continue
                    try:
                        with open(p, "rb") as fh:  # read first: a file that fails half-way would spoil the archive
                            body, mtime = fh.read(), os.fstat(fh.fileno()).st_mtime
                    except FileNotFoundError:
                        continue  # deleted meanwhile (retention, a removal request): not an error
                    except OSError as e:  # locked by another program, a bad sector: the rest is still worth keeping
                        print(f"backup: {rel} can't be read: {e}", flush=True)
                        unread.append(rel)
                        continue
                    _add(t, "data/" + rel, body, mtime)
                    files += 1
                _add(t, "CONTENTS.json", {"files": files, "unread": len(unread), "unread_names": unread[:20]})
            raw.flush()
            os.fsync(raw.fileno())
        try:
            man = verify(tmp)
        except RuntimeError as e:
            raise RuntimeError(f"the new backup can't be read back; is the drive {dest} failing?") from e
        os.replace(tmp, out)
    except sqlite3.DatabaseError as e:
        if getattr(e, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise RuntimeError(f"the cards database can't be read completely ({e})") from e
        raise RuntimeError(f"the cards database could not be copied to {dest} ({e})") from e  # e.g. a failing USB stick
    finally:
        for c in (src, dst):  # before deleting: Windows can't delete an open file
            if c:
                c.close()
        for p in (snap, snap + "-journal", snap + "-wal", snap + "-shm", tmp):
            if os.path.exists(p):
                os.remove(p)
    prune(dest, keep, new=out)
    return out, man


def _add(t, name, body, mtime=None):
    if isinstance(body, dict):
        body = json.dumps(body, indent=1).encode()
    ti = tarfile.TarInfo(name)
    ti.size, ti.mtime = len(body), time.time() if mtime is None else mtime
    t.addfile(ti, io.BytesIO(body))


def _size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0


def _clean(dest):
    """Leftovers of a backup that was killed (power cut): a full, readable copy of the database, or half an archive.
    Not the files of a backup that is being made right now by another process: those are younger."""
    for fn in os.listdir(dest):
        p = os.path.join(dest, fn)
        if fn.startswith(".cards-") or fn.startswith("gac-backup-") and fn.endswith(".part"):
            try:
                if time.time() - os.path.getmtime(p) > 2 * 3600:
                    os.remove(p)
            except OSError as e:
                print("leftover of a backup not deleted:", e, flush=True)


def made_at(path):
    """When a backup was made: from its name (a copied file, or a network drive with another clock, has another date)."""
    m = re.match(r"gac-backup-(\d{8}-\d{6})", os.path.basename(path))
    try:
        return datetime.datetime.strptime(m[1], "%Y%m%d-%H%M%S").timestamp()
    except (TypeError, ValueError):
        return os.path.getmtime(path)


def listing(dest=None):
    dest = dest or backup_dir()
    if not os.path.isdir(dest):
        return []
    fs = [os.path.join(dest, f) for f in os.listdir(dest) if f.startswith("gac-backup-") and f.endswith(".tgz")]
    return sorted(fs, key=lambda p: (made_at(p), os.stat(p).st_mtime_ns, p))  # oldest first


_INFO = {}


def info(path):
    """The manifest of a backup, None if it can't be read. Quick: it comes first in the file, the rest is not checked (see
    verify). Backups made before 2026-12 have it at the end, so they are read once and remembered."""
    try:
        st = os.stat(path)
        k = (path, st.st_mtime_ns, st.st_size)
        if k not in _INFO:
            with tarfile.open(path, "r:gz") as t:
                _INFO[k] = json.load(t.extractfile(next(m for m in t if m.name == "MANIFEST.json")))
        return _INFO[k]
    except Exception:  # damaged in any way
        return None


def _before_drop(bs, now):
    """The newest of the backups bs with far more cards than now: probably cards were lost, or it's another data folder."""
    for p in reversed(bs):
        n = (info(p) or {}).get("cards") or 0
        if n > 2 * now and (n >= now + 10 or not now):
            return p


def prune(dest=None, keep=KEEP, new=None):
    """Keep the newest `keep` backups, and none older than 30 days: a scanner that is used now and then kept seven copies of
    people deleted long ago. But always the newest one with cards. Audit 2026-12: seven backups of an empty database (a wiped
    or wrong data folder) used to push out every good one. So empty ones are counted apart, and the last backup from before a
    big drop in the number of cards stays for 30 days, and in any case for the next `keep` backups: after a long break the last
    good one is older than that. Never the new one itself: the clock may be wrong."""
    if keep <= 0:
        return
    cards = {p: (info(p) or {}).get("cards") or 0 for p in listing(dest)}
    good, empty = [p for p in cards if cards[p]], [p for p in cards if not cards[p]]
    old = lambda p: time.time() - made_at(p) > KEEP_S
    stay = [p for p in good[-keep:] if not old(p)] or good[-1:]
    drop = [p for p in good if p not in stay]
    # one that can't be read counts as empty: by age it goes only when there is a good one
    drop += [p for p in empty if p in empty[:-keep] or (good and old(p))]
    spare = _before_drop([p for p in good if p in drop], max((cards[p] for p in stay), default=0))
    if spare and old(spare) and len(good) - good.index(spare) > keep:
        spare = None
    for p in drop:
        if p not in (new, spare):
            try:
                os.remove(p)
            except OSError as e:  # e.g. a sync program has it open: next time
                print("old backup not deleted:", e, flush=True)


def verify(path):
    """-> manifest dict; raises if the backup is damaged. Reads all of it: gzip's checksum covers the photos too."""
    from . import restore

    return restore.read_archive(path)


def restore(path, data=None, db=None):
    """Restore a backup over data/ (the scanner must be stopped); raises when it can't. -> dict(manifest, moved_aside).
    The command line and the app use restore.restore_backup, which returns a message for the person instead."""
    from . import restore as R

    data = os.path.abspath(data or data_dir())
    r = R._restore(os.path.abspath(path), data, os.path.abspath(db or db_path()))
    return {"manifest": info(path), "moved_aside": r["safety_copy"]}


# ---------------------------------------------------------------- nightly schedule (runs inside the scanner)
STATE = {"last_ok": None, "last_path": None, "last_error": None, "last_error_at": None}


def _saved():
    """The result of the last scheduled backup, kept in the data folder: it survives a restart, a damaged database and an
    unplugged backup drive (audit 2026-12). {} on a new install."""
    try:
        with open(os.path.join(data_dir(), STATUS_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _record(**kw):
    STATE.update({k: v for k, v in kw.items() if k in STATE})
    p = os.path.join(data_dir(), STATUS_FILE)
    try:
        with open(p + ".tmp", "w", encoding="utf-8") as fh:
            json.dump({**_saved(), **kw}, fh)
        os.replace(p + ".tmp", p)
    except OSError as e:
        print("backup status not saved:", e, flush=True)


def status():
    """For Admin > Settings and the bar on every page: the newest backup, the last error, where they go."""
    try:
        bs, unusable = listing(), None
    except OSError as e:  # it exists but can't be opened: that is what the admin has to hear, not an error 500
        bs, unusable = [], str(_no_folder(e))
    last = bs[-1] if bs else None
    st = os.stat(last) if last else None
    saved = {**_saved(), **{k: v for k, v in STATE.items() if v}}
    # no file: the drive is not connected, or the files were moved; say when the last good one was made all the same
    last_at = made_at(last) if last else saved.get("last_ok")
    err = saved.get("last_error")
    if err and st and ((saved.get("last_error_at") or 0) < st.st_mtime or not due()):
        err = None  # a backup was made by hand since, or the drive with today's backup is connected again
    err_at = saved.get("last_error_at") if err else None
    if unusable and not err:
        err, err_at = unusable, time.time()
    r = {
        "dir": backup_dir(),
        "count": len(bs),
        "last_file": os.path.basename(last) if last else None,
        "last_at": last_at,
        "last_size": st.st_size if st else None,
        "last_error": err,
        "last_error_at": err_at,
        "enabled": os.environ.get("GAC_BACKUP", "1") == "1" and not _demo(),
    }
    from . import restore

    r["safety_copies"] = restore.safety_copies(data_dir())
    return r | {"problem": _problem(r, bs, saved) if r["enabled"] else None}


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _problem(st, bs, saved):
    """What an admin should know now -> {"key", "text"} or None. The key changes when it should be shown again after an
    admin has dismissed it: every day, or for another backup."""
    when = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
    now = time.time()
    today, last = _day(now), st["last_at"] or saved.get("since") or now
    good = f"The last good backup is from {when(st['last_at'])}." if st["last_at"] else "There is no good backup yet."
    if st["last_error"]:
        return {
            "key": "failed " + today,
            "text": f"The last backup failed ({when(st['last_error_at'])}): {st['last_error'].rstrip('.')}. {good} "
            "The scanner tries again every 10 minutes.",
        }
    # Not while the schedule waits: after a long weekend the backup is made 10 minutes after the start (or it fails, see
    # above). An alarm every Monday teaches people to ignore this bar. Left: a schedule that doesn't run, or that hangs.
    old = now - last > 3 * 86400
    if old and now - _busy_since > 1800:
        return {
            "key": "old " + today,
            "text": f"No backup for more than 3 days. {good} Close the scanner and start it again: it makes a backup about "
            "10 minutes later.",
        }
    # But a scanner that is always closed again within 10 minutes never gets a backup: say so on the third day of use
    # without one. After a weekend or a holiday it is the first.
    days = saved.get("days") or []
    if old and len(days) == 3 and days[0] > _day(last):
        return {
            "key": "short " + today,
            "text": f"No backup for more than 3 days. {good} The scanner makes one about 10 minutes after it starts: leave "
            "it open until then.",
        }
    try:
        from . import store

        n = store.db().execute("SELECT COUNT(*) FROM cards").fetchone()[0]
    except Exception:  # a damaged database shows itself elsewhere
        n = None
    if n is not None and (p := _before_drop(bs, n)):
        return {
            "key": "fewer " + os.path.basename(p),
            "text": f"The scanner has {n} cards, but the backup from {when(made_at(p))} has {info(p)['cards']}. If cards "
            "are missing, stop scanning and restore that backup.",
        }
    if saved.get("unread"):
        return {
            "key": "unread " + today,
            "text": f"The last backup is without {saved['unread']} file(s) that could not be read, for example "
            f"{(saved.get('unread_names') or ['?'])[0]}.",
        }


def _next_run(now=None, hour=None):
    hour = int(os.environ.get("BACKUP_HOUR", "2")) if hour is None else hour
    now = now or datetime.datetime.now()
    t = now.replace(hour=hour, minute=30, second=0, microsecond=0)
    return t if t > now else t + datetime.timedelta(days=1)


def due(now=None):
    """No backup since the last 02:30? An office computer is off at night, so it makes the day's backup in the morning
    (it used to wait until the newest one was 26 hours old: every second working day). A backup with a date in the future
    (the clock was wrong for a while) doesn't count."""
    now = now or datetime.datetime.now()
    since = _next_run(now) - datetime.timedelta(days=1)
    try:
        # clock times, not timestamps: in the night the clocks go forward there is no 02:30
        return not any(since <= datetime.datetime.fromtimestamp(made_at(p)) <= now for p in listing())
    except OSError as e:
        raise _no_folder(e) from e


def run():
    """One scheduled backup. Audit 2026-10 P1: a failure is retried in 10 minutes and shown to admins, not only printed."""
    try:
        p, man = _make()
    except Exception as e:
        return _failed(e)
    print("nightly backup:", p, flush=True)
    _record(
        last_ok=time.time(),
        last_path=p,
        last_error=None,
        last_error_at=None,
        unread=man.get("unread"),
        unread_names=man.get("unread_names"),
    )
    _alog(f"nightly backup made ({os.path.basename(p)}; {len(listing())} kept)")


def _failed(e):
    before = _saved().get("last_error")
    err = (str(e) or type(e).__name__)[:300]
    print("backup error:", err, flush=True)
    _record(last_error=err, last_error_at=time.time())
    if err != before:  # one line in the audit log, not one every 10 minutes for as long as a drive is unplugged
        _alog(f"backup FAILED: {err[:200]} (retrying every 10 minutes)")


def _alog(event):
    try:
        from . import auth

        auth.alog("backup", event)
    except Exception:
        pass


_busy_since = 0  # when the schedule last began to work: inf while it waits for its next look, 0 when it isn't running


def _loop():
    global _busy_since
    while True:
        _busy_since = float("inf")
        # short steps: sleep() doesn't count the time a laptop is closed, so the clock on the wall decides each time
        time.sleep(600)
        _busy_since = time.time()
        try:
            if os.environ.get("GAC_BACKUP", "1") == "1" and due():
                run()
        except Exception as e:  # e.g. a backup folder that can't be opened: a failure like any other
            _failed(e)


def same_disk():
    """Round 9 (manager-r9 L-r9-5): True when the backups sit on the same disk as the data (set GAC_BACKUP_DIR)."""
    try:
        d = backup_dir()
        os.makedirs(d, exist_ok=True)
        return os.stat(d).st_dev == os.stat(data_dir()).st_dev
    except Exception:
        return None


def _demo():
    from . import demo

    return demo.enabled()


def start():
    if _demo():
        return  # the demo promises to wipe what visitors upload; a backup would keep it
    saved, today = _saved(), _day(time.time())
    days = [d for d in saved.get("days") or [] if d != today][-2:] + [today]
    _record(since=saved.get("since") or time.time(), days=days)  # days: the last three on which it was started
    if same_disk():
        print(
            "!! Backups are on the SAME disk as the data (" + backup_dir() + "). Set GAC_BACKUP_DIR to another disk "
            "(USB drive, network share) so a disk failure can't take both.",
            flush=True,
        )
    threading.Thread(target=_loop, daemon=True, name="nightly-backup").start()


def main(a):
    from . import restore as R

    if a[:1] == ["--list"]:
        for b in R.list_backups(backup_dir()):
            n = "DAMAGED" if b["cards"] is None else f"{b['cards']} card{'s' * (b['cards'] != 1)}"
            print(time.strftime("%Y-%m-%d %H:%M", time.localtime(b["made_at"])), n, b["path"], sep="  ")
    elif a[:1] == ["--restore"] and len(a) == 2:
        f = a[1] if os.path.exists(a[1]) else os.path.join(backup_dir(), a[1])
        r = R.restore_backup(f, data_dir())
        print("restored" if r["ok"] else "NOT restored", f)
        print(r["message"])
        return 0 if r["ok"] else 1
    elif a[:1] == ["--verify"] and len(a) == 2:
        print(verify(a[1]))
    elif a:
        print(__doc__)
        return 2
    else:
        p, man = _make()
        n = man["cards"]  # 0, or another folder than expected: GAC_DATA_DIR isn't the server's
        print(f"{n} card{'s' * (n != 1)} from {data_dir()}")
        print(p)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, OSError) as e:
        sys.exit(f"{e}")
