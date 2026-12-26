"""Optional "AI helper" for the desktop builds: downloads llama.cpp's llama-server + Qwen3-VL-4B (Apache-2.0) into the
data dir, verifies sha256, and runs llama-server on 127.0.0.1:8090 next to the app. Rules-only scanning never needs it.
Admin-only routes (the auth middleware guards /api/admin/*):
  GET  /api/admin/ai-helper          status (installed, running, download progress)
  POST /api/admin/ai-helper/download start the ~3 GB download in the background
  POST /api/admin/ai-helper/start | /stop
  POST /api/admin/ai-helper/remove   delete the downloaded files"""

import errno, hashlib, os, platform, secrets, shutil, signal, socket, subprocess, sys, tarfile, threading, time
import urllib.error, urllib.request, zipfile
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from . import paths, reader

router = APIRouter()
DIR = paths.data("ai-helper")
PORT = int(os.environ.get("GAC_AI_PORT", "8090"))
LLAMA_BUILD = "b11604"
_GH = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/"
LLAMA = {  # (asset, sha256) pinned so the download is reproducible and verifiable
    ("Windows", "x64"): (
        f"llama-{LLAMA_BUILD}-bin-win-cpu-x64.zip",
        "3a84136c4b3f38f6987d62f42357f342903389dd2e4e59ce47660c4e644bb556",
    ),
    ("Darwin", "arm64"): (
        f"llama-{LLAMA_BUILD}-bin-macos-arm64.tar.gz",
        "442b8592d697eb6d20c631e7a73fb6e650f5f61962a651a7b2972be28c747859",
    ),
    ("Darwin", "x64"): (
        f"llama-{LLAMA_BUILD}-bin-macos-x64.tar.gz",
        "d5a45b997f63f5af1be4d7f509cad695d803e680bd4826bc765054c16f84dae9",
    ),
}
# pinned repo revision (not "main"), so a later upload to the model repo can't change what gets downloaded; the files are
# also sha256-checked. Dockerfile.space / space/start.sh use the same revision and hashes (keep them in step).
HF_REVISION = "1cd86afb9a95c410a6038ab3b40d8b578c892266"
_HF = f"https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/{HF_REVISION}/"
MODEL = (
    "Qwen3VL-4B-Instruct-Q4_K_M.gguf",
    "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a",
    2497281664,
)
MMPROJ = (
    "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",
    "30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d",
    453974304,
)

# llama-server is started with a random API key, new on every start, so other programs (or web pages) on this computer
# can't use the model server. The key is in this file (owner-only); app/vlm.py sends it as "Authorization: Bearer <key>".
# It is passed with --api-key-file, so it never shows in the process list.
KEY_FILE = os.path.join(DIR, "api-key")
# The process number of the server we started. When the app is killed, the server stays behind with about 4 GB of memory;
# the next start of the app finds it through this file (_leftover).
PID_FILE = os.path.join(DIR, "server-pid")

RUNTIME_SIZE = 20_000_000  # about, of the llama.cpp download
RESERVE = 2_000_000_000  # free disk space that is left alone: on a full disk the scanner cannot save cards
# The model server used 6.4 GB in a test, next to Windows, a browser and the card reader. 12 GB as a computer reports it
# (a bit less than what is built in), so a computer sold with 12 GB does not get the warning.
MIN_MEMORY = 12_000_000_000

_state = {"phase": "idle", "file": "", "done": 0, "total": 0, "error": "", "note": ""}
_proc = {"p": None}
_lock = threading.Lock()


def _arch():
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "x64"


def llama_asset():
    return LLAMA.get((platform.system(), _arch()))


def _server_path():
    root = os.path.join(DIR, "llama")
    name = "llama-server.exe" if os.name == "nt" else "llama-server"
    for d, _, fs in os.walk(root):
        if name in fs:
            return os.path.join(d, name)
    return None


def installed():
    return bool(_server_path()) and all(os.path.exists(os.path.join(DIR, f[0])) for f in (MODEL, MMPROJ))


def running():
    p = _proc["p"]
    return p is not None and p.poll() is None


def computer():
    """This computer's memory and the free space on the disk of the AI files, in bytes; 0 / None if unknown."""
    try:
        free = shutil.disk_usage(DIR if os.path.isdir(DIR) else os.path.dirname(DIR)).free
    except OSError:
        free = None
    return {"memory": reader.total_mb() * 1024 * 1024, "disk_free": free}


def _have(name):
    """Bytes of a download that are on the disk already (complete, or the part to continue with)."""
    p = os.path.join(DIR, name)
    done = os.path.exists(p) and os.path.exists(p + ".ok")
    try:
        return os.path.getsize(p if done else p + ".part")
    except OSError:
        return 0


def _missing():
    """Bytes the download still has to fetch."""
    a = llama_asset()
    files = [(a[0], RUNTIME_SIZE)] if a else []
    files += [(MODEL[0], MODEL[2]), (MMPROJ[0], MMPROJ[2])]
    return sum(max(0, size - _have(name)) for name, size in files)


def _no_room(free):
    """Why the download can't start on this disk, or ""."""
    need = _missing() + RESERVE
    if free is None or free >= need:
        return ""
    return (
        f"Not enough free disk space for the AI helper: it needs {need / 1e9:.1f} GB, and this disk has "
        f"{free / 1e9:.1f} GB."
    )


def _too_small(memory):
    """Why the AI probably doesn't suit this computer, or "". The admin decides: nothing is refused for this."""
    if not memory or memory >= MIN_MEMORY:
        return ""
    return (
        f"This computer has {memory / 2**30:.0f} GB of memory. That is probably too small for the AI helper: it needs "
        "about 6 GB for itself (16 GB recommended). Everything may get slow. Scanning works without the AI."
    )


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


RETRIES = 5  # connections in a row that brought nothing new
RETRY_WAIT = 3  # s before the first new try, longer each time


def _receive(url, part, label, size):
    """One connection: continues the partial file, or starts it. -> the size the whole file must have, 0 if not told."""
    have = os.path.getsize(part) if os.path.exists(part) else 0
    req = urllib.request.Request(
        url, headers={"User-Agent": "gac-card-scanner", **({"Range": f"bytes={have}-"} if have else {})}
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        if have and r.status != 206:
            have = 0  # server ignored the range: start over
        length = int(r.headers.get("Content-Length") or 0)
        total = have + length if length else size
        if size and total != size:  # the sign-in page of a Wi-Fi network, say: nothing of it may end up in the file
            raise RuntimeError(
                f"{label}: the website sent something else than the expected file; please try again later"
            )
        _state.update(file=label, done=have, total=total, note="")
        try:
            with open(part, "ab" if have else "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        return total
                    f.write(b)
                    _state["done"] += len(b)
        except OSError as e:
            if e.errno != errno.ENOSPC:
                raise
            os.remove(part)  # something else filled the disk meanwhile; the scanner needs the room to save cards
            raise RuntimeError(
                "the disk is full. The unfinished download was deleted. Free some space, then try again."
            )


def _fetch(url, dest, sha, label, size=0):
    """Download with resume (.part) and sha256 check; skip if a verified copy already exists. size: of the finished file, if
    known. A connection that ends early often looks like the normal end of the file, so a file is complete by its size; the
    checksum of a short one says nothing, and deleting it threw away up to 3 GB."""
    if os.path.exists(dest) and os.path.exists(dest + ".ok"):
        return
    part = dest + ".part"
    on_disk = lambda: os.path.getsize(part) if os.path.exists(part) else 0
    tries, again, went_on = 0, False, False
    # complete already (the app was closed while it checked the file): only checked, not asked for again
    while not (size and on_disk() >= size):
        before = on_disk()
        try:
            total = _receive(url, part, label, size)
            if on_disk() >= total:
                break
        except urllib.error.HTTPError as e:
            if e.code != 416 or again:
                raise
            os.remove(part)  # nothing left to send, but the size was not known here: once more from the start
            again = True
            continue
        except OSError:
            if not went_on and on_disk() == before:
                raise  # no connection at all: say so now
        tries = 0 if on_disk() > before else tries + 1
        went_on = True
        if tries >= RETRIES:
            raise RuntimeError("the connection was lost. Try again: it goes on where it stopped.")
        _state.update(note="Connection lost, continuing")
        time.sleep(RETRY_WAIT * (tries + 1))
    _state.update(phase="verifying", file=label, done=on_disk(), total=on_disk(), note="")
    got = _sha256(part)
    if got != sha:
        os.remove(part)
        raise RuntimeError(f"{label}: checksum mismatch (got {got[:12]}…, expected {sha[:12]}…); please try again")
    os.replace(part, dest)
    open(dest + ".ok", "w").write(sha)
    _state.update(phase="downloading")


def _download():
    try:
        os.makedirs(DIR, exist_ok=True)
        update = installed()
        a = llama_asset()
        if not a:
            raise RuntimeError(f"No llama.cpp build for {platform.system()} {platform.machine()}")
        _state.update(phase="downloading", error="", note="")
        arc = os.path.join(DIR, a[0])
        _fetch(_GH + a[0], arc, a[1], "llama.cpp runtime")
        dst = os.path.join(DIR, "llama")
        stop(leftover=True)  # an update: Windows can't replace a program that is running
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        if arc.endswith(".zip"):
            with zipfile.ZipFile(arc) as z:
                z.extractall(dst)
        else:
            with tarfile.open(arc) as t:
                try:
                    t.extractall(dst, filter="data")
                except TypeError:
                    t.extractall(dst)
        sp = _server_path()
        if not sp:
            raise RuntimeError("llama-server not found in the llama.cpp download")
        if os.name != "nt":
            os.chmod(sp, 0o755)
        with open(os.path.join(dst, "build"), "w", encoding="utf-8") as f:
            f.write(LLAMA_BUILD)
        for name, sha, size in (MMPROJ, MODEL):
            _fetch(_HF + name + "?download=true", os.path.join(DIR, name), sha, name, size)
        _state.update(phase="installed", file="", error="")
        if not update:  # an update leaves the admin's choice alone
            try:
                from . import auth

                auth.set_setting("ai_check_enabled", "1")
            except Exception:
                pass
        start()
    except Exception as e:
        _state.update(phase="error", error=str(e)[:300])


def _build():
    """The llama.cpp build that is installed, "" if unknown. Installs from before the build was saved: the finished
    download carries the build in its name."""
    try:
        with open(os.path.join(DIR, "llama", "build"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        a = llama_asset()
        return LLAMA_BUILD if a and os.path.exists(os.path.join(DIR, a[0] + ".ok")) else ""


def _new_key():
    """A fresh random API key in KEY_FILE (owner read/write only; replaced atomically)."""
    os.makedirs(DIR, exist_ok=True)
    key = secrets.token_urlsafe(32)
    tmp = KEY_FILE + ".tmp"
    try:
        os.remove(tmp)
    except OSError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key + "\n")
    os.replace(tmp, KEY_FILE)
    return key


def _port_answers():
    """Some program listens on our port, so a server of ours can't start there. Asked by connecting: an HTTP request would
    follow the computer's proxy settings."""
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
        return True
    except OSError:
        return False


def _program(pid):
    """The program file of a running process, None if there is no such process (or it is another user's)."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as w

            k32 = ctypes.WinDLL("kernel32")  # our own copy: argtypes set on ctypes.windll are shared by the whole app
            k32.OpenProcess.argtypes, k32.OpenProcess.restype = (w.DWORD, w.BOOL, w.DWORD), w.HANDLE
            k32.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
            k32.GetExitCodeProcess.argtypes = (w.HANDLE, ctypes.POINTER(w.DWORD))
            k32.CloseHandle.argtypes = (w.HANDLE,)
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            try:
                code, buf, n = w.DWORD(), ctypes.create_unicode_buffer(32768), w.DWORD(32768)
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # 259 = still running
                    return None
                return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
            finally:
                k32.CloseHandle(h)
        if sys.platform == "darwin":
            import ctypes

            buf = ctypes.create_string_buffer(4096)  # PROC_PIDPATHINFO_MAXSIZE
            n = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(ctypes.c_int(pid), buf, ctypes.c_uint32(4096))
            return os.fsdecode(buf.value) if n > 0 else None
        return os.readlink(f"/proc/{pid}/exe")
    except Exception:
        return None


def _saved_pid():
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            return int(f.read())
    except (OSError, ValueError):
        return 0


def _leftover():
    """The process number of a model server that an earlier run of the app started and did not stop (a crash), or None.
    The number may belong to another program by now, so only a program file in our own folder counts: the same rule as in
    the Windows uninstaller."""
    if running():
        return None
    pid = _saved_pid()
    prog = _program(pid) if pid > 0 else None
    norm = lambda p: os.path.normcase(os.path.realpath(p))
    return pid if prog and norm(prog).startswith(norm(DIR) + os.sep) else None


def _stop_leftover():
    pid = _leftover()
    if not pid:
        return
    # Windows has only SIGTERM here, and it ends the process at once
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            os.kill(pid, sig)
        except OSError:
            pass
        end = time.monotonic() + 10
        while _leftover() == pid and time.monotonic() < end:
            time.sleep(0.1)
        if _leftover() != pid:
            # Linux takes the program's name away first and closes its port last: half a second later with gigabytes in memory.
            # start() took that port for another program's, and the AI stayed off.
            while _port_answers() and time.monotonic() < end:
                time.sleep(0.1)
            return _forget()


def _forget():
    """The server is gone: its key and process number too."""
    for p in (KEY_FILE, PID_FILE):
        try:
            os.remove(p)
        except OSError:
            pass


def start():
    with _lock:
        if running() or not installed():
            return running()
        # Not used again: it would keep its memory while nobody can stop it, and after an update it is the old program.
        _stop_leftover()
        # Another program (or a server from before the process number was saved, which keeps its key): a second one can't
        # use the port.
        if _port_answers():
            return False
        sp = _server_path()
        threads = str(max(2, min(8, (os.cpu_count() or 4) - 1)))
        _new_key()
        # -np 1: the app sends one AI check at a time. --cache-ram 0: otherwise llama.cpp keeps up to 8 GB of prompt cache in
        # RAM (out-of-memory kills on 16 GB machines, see start-ai-checker.command). --no-slots: no /slots endpoint.
        cmd = [
            sp,
            "-m",
            os.path.join(DIR, MODEL[0]),
            "--mmproj",
            os.path.join(DIR, MMPROJ[0]),
            "-c",
            "4096",
            "-t",
            threads,
            "-np",
            "1",
            "--cache-ram",
            "0",
            "--no-slots",
            "--api-key-file",
            KEY_FILE,
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--image-max-tokens",
            "768",
        ]
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW
        # closed here: Windows can't delete a file ("Remove AI helper") that this app still has open
        with open(os.path.join(DIR, "llama-server.log"), "ab") as log:
            _proc["p"] = subprocess.Popen(
                cmd, cwd=os.path.dirname(sp), stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw
            )
        try:
            with open(PID_FILE, "w", encoding="utf-8") as f:
                f.write(str(_proc["p"].pid))
        except OSError:
            pass  # the server runs; only a crash would leave it behind
        return True


def stop(leftover=False):
    """Stops the server this process started. leftover: also one from an earlier run. Only when a person asks: stop() runs at
    the end of every program that loaded this module, and must not end the server of the app that is running."""
    with _lock:
        p = _proc["p"]
        _proc["p"] = None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except Exception:
                p.kill()
        # Only the key of the server we started and have now stopped. A second copy of the app (opened during a slow start)
        # may have ended our server and run its own since: without that key every card would fail while the AI looks on.
        if p is not None and _saved_pid() == p.pid:
            _forget()
        if leftover:
            _stop_leftover()


def status():
    s = dict(_state)
    inst, run, pc = installed(), running(), computer()
    left = bool(_leftover())
    s.update(
        installed=inst,
        files=os.path.isdir(DIR) and bool(os.listdir(DIR)),  # Remove clears an unfinished download too
        running=run,
        leftover=left,  # running, but started by an earlier run of the app
        port_taken=inst and not run and not left and _port_answers(),
        update=inst and bool(llama_asset()) and _build() != LLAMA_BUILD,
        port=PORT,
        supported=bool(llama_asset()),
        size_gb=round((MODEL[2] + MMPROJ[2] + RUNTIME_SIZE) / 1e9, 1),
        desktop=os.environ.get("GAC_DESKTOP") == "1",
        warning=" ".join(x for x in (_too_small(pc["memory"]), "" if inst else _no_room(pc["disk_free"])) if x),
    )
    if s["phase"] == "idle" and s["installed"]:
        s["phase"] = "installed"
    return s


@router.get("/api/admin/ai-helper")
def api_status():
    return status()


@router.post("/api/admin/ai-helper/download")
def api_download(request: Request):
    if _state["phase"] in ("downloading", "verifying"):
        return status()
    if not llama_asset():
        return JSONResponse({"error": "The AI helper is not available for this computer type."}, 422)
    if no_room := _no_room(computer()["disk_free"]):
        return JSONResponse({"error": no_room}, 409)
    _state.update(phase="downloading", error="", done=0, total=0)
    threading.Thread(target=_download, daemon=True).start()
    return status()


@router.post("/api/admin/ai-helper/start")
def api_start(request: Request):
    if not installed():
        return JSONResponse({"error": "Download the AI helper first."}, 422)
    start()
    return status()


@router.post("/api/admin/ai-helper/stop")
def api_stop(request: Request):
    stop(leftover=True)
    return status()


@router.post("/api/admin/ai-helper/remove")
def api_remove(request: Request):
    if _state["phase"] in ("downloading", "verifying"):
        return JSONResponse({"error": "A download is running."}, 409)
    stop(leftover=True)
    shutil.rmtree(DIR, ignore_errors=True)
    _state.update(phase="idle", error="")
    return status()


def autostart():
    """Desktop builds: bring the helper up with the app if it was downloaded before."""
    if os.environ.get("GAC_DESKTOP") == "1" and installed():
        threading.Thread(target=start, daemon=True).start()


import atexit

atexit.register(stop)
