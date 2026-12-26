"""Backups and passwords, for the person at the scanner computer (2026-12).

The desktop app had no way to put a backup back or to get in again when no admin can sign in: both needed a command line it
doesn't have. The window "Backups and passwords" (packaging/launcher.py) calls this module directly. None of it is a web
address, so nobody on the network can reach it; whoever sits at the computer can open the data folder anyway.

A restore needs a stopped scanner, so the window only writes down which backup to use. The next start of the desktop app puts
it back before anything opens the database (apply_request)."""

import contextlib, json, os, secrets, time
from . import auth, backup, restore, store

REQUEST = "restore-request.json"  # also in backup.SKIP_FILES: it is part of no backup, and a restore leaves it alone
WAIT = 30  # seconds the app that was just closed gets to end, when it is opened again at once


# ---------------------------------------------------------------- backups
def backups():
    """The backups in the backup folder, newest first, as the window shows them."""
    return [_shown(b["path"], b["made_at"], b["cards"]) for b in restore.list_backups(backup.backup_dir())]


def backup_file(path):
    """The same for one file from anywhere (a USB drive, another computer)."""
    man = backup.info(path) or {}
    return _shown(path, man.get("made") or backup.made_at(path), man.get("cards"))


def _shown(path, made_at, cards):
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(made_at))
    return {"path": path, "when": when, "cards": cards, "size": backup._size(path)}


def request_restore(path, data_dir):
    """Use this backup at the next start. It is read from end to end first: a person who has closed the scanner should not
    have to hear then that the file is damaged. (Only the restore itself opens the database in it, so a backup from a newer
    version is refused there.) Raises RestoreError with a text for the person; then nothing is asked for."""
    path = os.path.abspath(path)
    man = restore.read_archive(path)
    if not man.get("cards"):
        raise restore.RestoreError("This backup has no cards in it. Choose another backup.")
    restore._write_json(os.path.join(data_dir, REQUEST), {"archive": path})


def apply_request(data_dir):
    """Before the scanner starts: put the backup back that was asked for, or finish a restore that was cut off.
    -> what restore.restore_backup returns, None when there was nothing to do."""
    p = os.path.join(data_dir, REQUEST)
    _wait_until_closed(data_dir, p)
    archive = None
    try:
        with contextlib.suppress(OSError, ValueError, AttributeError), open(p, encoding="utf-8") as fh:
            archive = json.load(fh).get("archive")
        os.remove(p)  # first: a restore that fails, or crashes the app, must not come back at every start
    except FileNotFoundError:  # nothing was asked for; or the app was opened twice, and the other copy does it
        with contextlib.suppress(restore.RestoreError):  # can't be finished yet: the server says so when it starts
            return restore.finish_interrupted(data_dir)
        return None
    except OSError as e:
        return restore._no(f"The backup was not put back, because {p} could not be removed: {e}")
    if not isinstance(archive, str):
        return restore._no("The backup was not put back: choose it again.")
    return restore.restore_backup(archive, data_dir)


def _wait_until_closed(data_dir, request):
    until = time.monotonic() + WAIT
    while os.path.exists(request) and time.monotonic() < until:
        with contextlib.suppress(restore.RestoreError):
            with restore._stopped(data_dir, "still running"):
                return
        time.sleep(0.25)


# ---------------------------------------------------------------- passwords
def admins():
    """The people whose password the window can reset: the admins who may sign in."""
    return [
        {"username": u["username"], "display": u["display"]}
        for u in auth.list_users()
        if u["role"] == "admin" and u["active"]
    ]


def account(username):
    """The user with this name; raises ValueError with the reason why the password can't be reset."""
    u = auth.db().execute("SELECT id, username, active FROM users WHERE username=?", (username.strip(),)).fetchone()
    if not u:
        raise ValueError("No such user.")
    if not u["active"]:  # 2026-12: a reset used to switch the account back on, without a word
        raise ValueError(
            "This account is deactivated and stays that way. An admin can reactivate it in Admin > Reviewers."
        )
    return u


def reset_password(username, password=None, how="on the scanner computer"):
    """The same steps as Reset password in Admin (auth.edit_user): a password that must be changed at the next sign-in, and
    everybody signed in with the old one is signed out. -> the new password, made here unless one is given. The line in the
    sign-in log is written with it or not at all. auth.login lifts the wrong-password lock."""
    from . import ui

    u = account(username)
    if password is None:  # 12 characters that can't be taken for each other when they are copied by hand
        password = "-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in "1234") for _ in "123")
    if problem := auth.pw_problem(password):
        raise ValueError(problem)
    pw = auth.hash_pw(password)
    with ui.WRITE_LOCK, store.tx() as c:
        c.execute("UPDATE users SET pw=?, must_change=1 WHERE id=?", (pw, u["id"]))
        c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        auth.alog(u["username"], f"password reset {how}")
    return password
