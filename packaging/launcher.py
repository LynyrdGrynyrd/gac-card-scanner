"""Desktop launcher for the packaged GAC Card Scanner (PyInstaller entry point).
Runs the FastAPI app in a background thread on 127.0.0.1:<random free port> and shows it in a native window
(pywebview: Edge WebView2 on Windows, WKWebView on macOS). Closing the window stops the server (and the AI helper).
Single instance: a second launch asks the running one to bring its window to the front.
Data: %LOCALAPPDATA%\\GAC Card Scanner (Windows), ~/Library/Application Support/GAC Card Scanner (macOS).
  --headless   no window (CI smoke tests); stops on SIGTERM/Ctrl+C
  --port N     fixed port instead of a random free one"""

import argparse, base64, contextlib, html, json, mimetypes, os, pathlib, secrets, socket, sqlite3, sys, threading, time, urllib.request, webbrowser

APP = "GAC Card Scanner"
if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
# audit 2026-10: PDFs too (the app reads them)
IMG_EXT = (".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff", ".bmp", ".pdf")
# mimetypes doesn't know HEIC everywhere
MIME = {".heic": "image/heic", ".heif": "image/heif", ".pdf": "application/pdf"}
# audit 2026-10: a folder pick is read into memory and sent to the page as base64, so it is capped
PICK_MAX_FILES, PICK_MAX_FILE, PICK_MAX_TOTAL = 500, 25 * 1024 * 1024, 300 * 1024 * 1024
LOG_MAX = 5 * 1024 * 1024


def base_dir():
    return getattr(sys, "_MEIPASS", os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


def data_dir():
    if os.environ.get("GAC_DATA_DIR"):
        return os.environ["GAC_DATA_DIR"]
    if sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    elif sys.platform == "darwin":
        root = os.path.expanduser("~/Library/Application Support")
    else:
        root = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(root, APP)


def setup_env():
    b = base_dir()
    d = data_dir()
    os.makedirs(d, exist_ok=True)
    os.environ["GAC_DATA_DIR"] = d
    os.environ["GAC_DESKTOP"] = "1"
    os.environ.setdefault("CORRECTIONS_DIR", os.path.join(d, "corrections"))
    tess = os.path.join(b, "tesseract")
    if os.path.isdir(tess):  # bundled Tesseract (binary + tessdata)
        os.environ["PATH"] = tess + os.pathsep + os.environ.get("PATH", "")
        os.environ["TESSDATA_PREFIX"] = os.path.join(tess, "tessdata")
    elif sys.platform == "darwin":
        os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")
    return d


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _rotate_log(path, limit=LOG_MAX):
    """audit 2026-10: app.log grew forever. At start, a log over ~5 MB becomes app.log.1 (replacing the older one)."""
    try:
        if os.path.getsize(path) > limit:
            os.replace(path, path + ".1")
    except OSError:
        pass  # no log yet, or another copy still has it open (Windows)


def _log_to_file(d):
    if sys.stdout is None or sys.stderr is None or getattr(sys, "frozen", False):
        p = os.path.join(d, "app.log")
        _rotate_log(p)
        f = open(p, "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = f


def _instance_file(d):
    return os.path.join(d, "instance.json")


def _ping_existing(d):
    """If another copy is running, ask it to show its window and return True."""
    try:
        with open(_instance_file(d)) as fh:
            info = json.load(fh)
        req = urllib.request.Request(
            f"http://127.0.0.1:{info['port']}/__desktop/focus",
            b"",
            {"X-GAC-Instance": info["token"], "Origin": f"http://127.0.0.1:{info['port']}"},
        )
        return urllib.request.urlopen(req, timeout=2).status == 200
    except Exception:
        return False


def _watch_start(app):
    """-> a list that gets the error if the scanner can't start: the server runs in a thread and only logs it."""
    problem, lifespan = [], app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def watched(a):
        try:
            async with lifespan(a) as state:
                yield state
        except Exception as e:
            problem.append(e)
            raise

    app.router.lifespan_context = watched
    return problem


def _show_problem(problem, d, restored=None):
    """Say in a window why the scanner did not start. It used to wait 30 seconds and open the page of a server that was
    gone. The same window offers the backups: they are the way out of a damaged database."""
    why = str(problem[0]) or repr(problem[0]) if problem else "The reason is in the file app.log."
    if restored:  # a restore just before this: its result would be lost
        why = f"{restored['message']}\n\n{why}"
    text = f"{why}\n\nIf you need help, send the file app.log from this folder: {d}"
    rec = Recovery(d, started=False)
    try:
        import webview

        rec.open("The scanner could not start", text)
        webview.start()
    except Exception as e:  # no webview runtime: the default browser
        print("Native window unavailable:", repr(e), flush=True)
        p = pathlib.Path(d, "start-problem.html")
        p.write_text(rec.page("The scanner could not start", text), encoding="utf-8")
        webbrowser.open(p.absolute().as_uri())
    return 3


def _dlg(kind):
    try:
        import webview
    except ImportError:
        return kind  # no webview (tests): the dialog kind is only passed through
    fd = getattr(webview, "FileDialog", None)
    return getattr(fd, kind) if fd is not None else getattr(webview, kind + "_DIALOG")


class Api:
    """What the desktop window can do for the page and the menu. The page gets only the methods named in PAGE (as
    window.pywebview.api, see app/static/ui/desktop.js), never this object: see open_window."""

    PAGE = ("save_file", "pick_folder", "open_url")

    def __init__(self, url, d):
        self.url, self.d, self.win, self.last_dir = url, d, None, None
        self._lock = threading.Lock()

    def save_file(self, name, b64data):
        """Save one file through a native Save dialog. audit 2026-10: returns what really happened, so the page reports it:
        {"path": saved path} | {"cancelled": True} | {"error": message} (each with "name")."""
        # v0.2.1: one Save dialog at a time (an export saves 3 files back to back; parallel dialogs lost the companions),
        # each opening in the folder the previous one was saved to
        with self._lock:
            name = os.path.basename(name or "download") or "download"
            start = (
                self.last_dir if self.last_dir and os.path.isdir(self.last_dir) else os.path.expanduser("~/Downloads")
            )
            try:
                r = self.win.create_file_dialog(_dlg("SAVE"), directory=start, save_filename=name)
                if not r:
                    return {"cancelled": True, "name": name}
                path = r if isinstance(r, str) else r[0]
                with open(path, "wb") as f:
                    f.write(base64.b64decode(b64data))
                self.last_dir = os.path.dirname(path)
                return {"path": path, "name": name}
            except Exception as e:
                return {"error": str(e) or e.__class__.__name__, "name": name}

    def pick_folder(self):
        r = self.win.create_file_dialog(_dlg("FOLDER"))
        if not r:
            return {"files": []}
        return collect_folder(r if isinstance(r, str) else r[0])

    def open_in_browser(self):
        webbrowser.open(self.url)

    # v0.2.1: Help PDF links open in the system browser (webviews can't show/download PDFs reliably)
    def open_url(self, path):
        from urllib.parse import urlsplit

        path = str(path or "")
        if not path.startswith("/static/") or ".." in path or "//" in path:
            return False
        u = urlsplit(self.url)
        webbrowser.open(f"{u.scheme}://{u.netloc}{path}")
        return True

    def open_data_folder(self):
        _open_folder(self.d)


class Recovery:
    """The window "Backups and passwords" (recovery.html; the work is done by app/recovery.py). It gets the functions named
    in FOR_WINDOW, one by one as in open_window. The scanner's own page gets none of them, and they have no web address: a
    password can be reset at this computer only."""

    FOR_WINDOW = ("overview", "choose_file", "restore", "reset_password")
    CLOSE_AFTER = 4  # seconds to read that the scanner closes now

    def __init__(self, d, started=True):
        self.d, self.started, self.win, self.main = d, started, None, None
        self._lock = threading.Lock()

    def page(self, title, note=""):
        with open(os.path.join(base_dir(), "packaging", "recovery.html"), encoding="utf-8") as f:
            t = f.read()
        note = f'<p id="note">{html.escape(note)}</p>' if note else ""
        return t.replace("{{TITLE}}", html.escape(title)).replace("{{NOTE}}", note)

    def open(self, title="Backups and passwords", note=""):
        import webview

        with self._lock:  # a double click in the menu
            if self.win:
                self.win.restore()
                self.win.show()
                return
            self.win = webview.create_window(
                APP, html=self.page(title, note), width=820, height=680, min_size=(560, 400), text_select=True
            )
            self.win.events.closed += self._closed
            self.win.expose(*(getattr(self, n) for n in self.FOR_WINDOW))

    def _closed(self):
        self.win = None

    def close(self):
        if self.win:
            self.win.destroy()

    def close_scanner(self):
        """The main window takes this one with it (see main)."""
        if self.main:
            self.main.destroy()
        else:
            self.close()

    def overview(self):
        from app import backup, recovery

        r = {"folder": backup.backup_dir(), "backups": [], "error": "", "admins": [], "admins_error": ""}
        if not os.path.isdir(r["folder"]):  # not "no backups": after a loss that reads as if all of them are gone
            r["error"] = (
                "There is no backup folder yet, or its drive is not connected. If the backups are on a USB or network "
                "drive, connect it and open this window again."
            )
        try:
            r["backups"] = recovery.backups()
        except OSError as e:
            r["error"] = f"The backup folder can't be opened: {e.strerror or e}."
        if self.started:  # else the database may be damaged, or in the middle of a restore: leave it alone
            try:
                r["admins"] = recovery.admins()
            except sqlite3.Error as e:  # damaged in one place: the scanner starts, and the way out is a backup
                r["admins_error"] = f"The accounts can't be read ({e}). If this stays so, put back a backup."
        return r

    def choose_file(self):
        from app import backup, recovery

        r = self.win.create_file_dialog(_dlg("OPEN"), directory=backup.backup_dir(), file_types=("Backups (*.tgz)",))
        return recovery.backup_file(r if isinstance(r, str) else r[0]) if r else None

    def restore(self, path):
        from app import recovery, restore

        try:
            recovery.request_restore(path, self.d)
        except (restore.RestoreError, OSError) as e:
            return {"error": str(e)}
        print("Restore asked for at the next start:", path, flush=True)
        threading.Timer(self.CLOSE_AFTER, self.close_scanner).start()
        return {"ok": True}

    def reset_password(self, username):
        from app import recovery

        try:
            return {"password": recovery.reset_password(username)}
        except ValueError as e:
            return {"error": str(e)}


def collect_folder(root, max_files=PICK_MAX_FILES, max_file=PICK_MAX_FILE, max_total=PICK_MAX_TOTAL):
    """Photos/PDFs under root (recursive, hidden files and folders skipped) as [{name, type, b64}] for the page.
    audit 2026-10: everything is base64'd in memory, so files over max_file are skipped (counted in "skipped_big") and the
    pick stops at max_files files or max_total bytes ("capped": the page asks the person to pick fewer)."""
    out, big, total, capped = [], 0, 0, False
    for dp, dns, fs in os.walk(root):
        dns[:] = sorted(x for x in dns if not x.startswith("."))
        for n in sorted(fs):
            if n.startswith(".") or not n.lower().endswith(IMG_EXT):
                continue
            p = os.path.join(dp, n)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if size > max_file:
                big += 1
                continue
            if len(out) >= max_files or total + size > max_total:
                capped = True
                break
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            total += size
            out.append(
                {
                    "name": n,
                    "type": MIME.get(os.path.splitext(n)[1].lower()) or mimetypes.guess_type(n)[0] or "image/jpeg",
                    "b64": base64.b64encode(data).decode(),
                }
            )
        if capped:
            break
    return {
        "files": out,
        "skipped_big": big,
        "capped": capped,
        "bytes": total,
        "max_mb": max_total // (1024 * 1024),
        "max_file_mb": max_file // (1024 * 1024),
    }


def open_window(webview, api, url):
    """2026-12: the functions are exposed one by one and js_api is not used: with js_api the page gets an object and what that
    object leads to, not only the methods meant for it. An exposed function is found by its exact name only."""
    win = webview.create_window(APP, url, width=1280, height=860, min_size=(900, 600), text_select=True)
    win.expose(*(getattr(api, n) for n in api.PAGE))
    api.win = win
    return win


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--headless", action="store_true")
    a.add_argument("--port", type=int)
    args = a.parse_args(argv)
    d = setup_env()
    _log_to_file(d)
    if not args.headless and _ping_existing(d):
        return 0
    from app import recovery

    restored = recovery.apply_request(d)  # before app.main: nothing may have opened the database yet
    if restored:
        print("restored:" if restored["ok"] else "NOT restored:", restored["message"], flush=True)
    port = args.port or free_port()
    token = secrets.token_hex(16)
    url = f"http://127.0.0.1:{port}/ui"
    import uvicorn
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from app.main import app  # imported after setup_env so the data dir applies
    from app import ai_helper, reader

    api = Api(url, d)

    @app.post("/__desktop/focus", include_in_schema=False)
    def _focus(request: Request):  # loopback-only + per-run token; lets a second launch raise this window
        if request.headers.get("X-GAC-Instance") != token:
            return JSONResponse({}, 403)
        w = api.win
        if w:
            try:
                w.restore()
                w.show()
            except Exception:
                pass
            try:
                w.on_top = True
                w.on_top = False
            except Exception:
                pass
        return {"ok": True}

    # the auth middleware runs first; exempt this one loopback path (it checks its own token)
    from app import auth as _auth

    _auth.PUBLIC.add("/__desktop/focus")

    # nothing sits in front of the desktop app, so a client address in a header (X-Forwarded-For) is never believed
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", log_config=None, proxy_headers=False)
    )
    print(f"{APP}: serving {url} (data: {d})", flush=True)

    def stop_all():
        # first of all: photos still in line stay in the inbox for the next start. Python waits for its worker threads before
        # it ends, so without this the closed app went on reading its whole line (holding the data folder) in the background
        reader.stop_all()
        server.should_exit = True
        try:
            ai_helper.stop()
        except Exception:
            pass

    if args.headless:
        import signal

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop_all())
        server.run()
        ai_helper.stop()
        return 0

    problem = _watch_start(app)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(600):
        if server.started:
            break
        if not t.is_alive():
            return _show_problem(problem, d, restored)
        time.sleep(0.05)
    with open(_instance_file(d), "w") as fh:
        json.dump({"port": port, "token": token, "pid": os.getpid()}, fh)
    try:
        import webview
        from webview.menu import Menu, MenuAction, MenuSeparator

        rec = Recovery(d)
        menu = [
            Menu(
                "File",
                [
                    MenuAction("Open in browser", api.open_in_browser),
                    MenuAction("Open data folder", api.open_data_folder),
                    MenuSeparator(),
                    MenuAction("Backups and passwords", rec.open),
                    MenuSeparator(),
                    MenuAction("Quit", lambda: api.win and api.win.destroy()),
                ],
            )
        ]
        # pywebview cancels every download unless ALLOW_DOWNLOADS is set (edgechromium on_download_starting, cocoa, qt):
        # with it, a download the page can't route through desktop.js still gets a native Save dialog instead of vanishing
        webview.settings["ALLOW_DOWNLOADS"] = True
        rec.main = open_window(webview, api, url)
        rec.main.events.closed += stop_all
        rec.main.events.closed += rec.close  # a window left open would keep the app running without its server
        if restored:
            rec.open("The backup is back" if restored["ok"] else "The backup was not put back", restored["message"])
        webview.start(
            menu=menu,
            icon=os.path.join(base_dir(), "packaging", "icon.png"),
            private_mode=False,
            storage_path=os.path.join(d, "webview"),
        )
    except Exception as e:  # no webview runtime: fall back to the default browser and keep serving
        print("Native window unavailable, opening the browser instead:", repr(e), flush=True)
        webbrowser.open(url)
        try:
            while t.is_alive():
                t.join(1)
        except KeyboardInterrupt:
            pass
    stop_all()
    t.join(10)
    try:
        os.remove(_instance_file(d))
    except OSError:
        pass
    return 0


def _open_folder(p):
    import subprocess

    if sys.platform == "win32":
        os.startfile(p)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


if __name__ == "__main__":
    # v0.3: the capped reader child (PDF/HEIC/OCR), see app/reader.py
    if len(sys.argv) > 1 and sys.argv[1] == "--gac-reader":
        from app import reader

        reader.cli(sys.argv[2:])
        sys.exit(0)
    import multiprocessing

    multiprocessing.freeze_support()
    sys.exit(main())
