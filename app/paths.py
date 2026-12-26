"""Where runtime data lives. Default: <repo>/data (developer/Docker installs, unchanged).
Packaged desktop builds set GAC_DATA_DIR (e.g. %LOCALAPPDATA%\\GAC Card Scanner, ~/Library/Application Support/GAC Card Scanner)."""

import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA = os.path.abspath(os.environ.get("GAC_DATA_DIR") or os.path.join(ROOT, "data"))
os.makedirs(DATA, 0o700, exist_ok=True)


def data(*p):
    return os.path.join(DATA, *p)


def keep_private():
    """2026-12: other accounts on this Mac or Linux computer must not read the cards. Called when the server starts: a data
    folder with the rights every new folder gets is closed to them. Rights somebody chose (0750 for a backup group, say) stay,
    and so does a folder that holds no card database. Windows: the desktop app's folder is private to the account already."""
    if os.name != "posix" or not os.path.exists(data("cards.db")):
        return
    try:
        if os.stat(DATA).st_mode & 0o7777 in (0o755, 0o775):
            os.chmod(DATA, 0o700)
    except OSError:
        pass  # someone else's folder, or a disk without rights: as before


def try_lock(fd):
    """Non-blocking exclusive lock on an open fd (flock on macOS/Linux, msvcrt on Windows). True if taken."""
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except ImportError:
        import msvcrt

        try:
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    except OSError:
        return False
