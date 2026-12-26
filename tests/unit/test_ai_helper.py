"""The desktop AI helper around the model: does this computer suit it, what a crash leaves behind, the computer's proxy
settings. No model and nothing from the internet: small files, stand-in servers and stand-in programs."""

import hashlib
import http.server
import io
import json
import os
import subprocess
import sys
import threading
import time
import types

import pytest
from app import ai_helper as AH, vlm

SLEEP = [sys.executable, "-c", "import time; time.sleep(300)"]
GB = 1_000_000_000


@pytest.fixture
def box(monkeypatch, tmp_path):
    """An AI-helper folder of its own, on a port nobody uses."""
    d = tmp_path / "ai-helper"
    (d / "llama").mkdir(parents=True)
    with http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as s:
        port = s.server_port
    for k, v in {
        "DIR": str(d),
        "KEY_FILE": str(d / "api-key"),
        "PID_FILE": str(d / "server-pid"),
        "PORT": port,
        "llama_asset": lambda: ("llama-test.zip", "0" * 64),
        "computer": lambda: {"memory": 16 * 2**30, "disk_free": 100 * GB},
    }.items():
        monkeypatch.setattr(AH, k, v)
    monkeypatch.setitem(AH._proc, "p", None)
    monkeypatch.setattr(AH, "_state", {"phase": "idle", "file": "", "done": 0, "total": 0, "error": "", "note": ""})
    yield d
    AH.stop()


def install(d):
    """The files of a finished download, without a real program or model in them."""
    name = "llama-server.exe" if os.name == "nt" else "llama-server"
    for p in (d / "llama" / name, d / AH.MODEL[0], d / AH.MMPROJ[0]):
        p.write_text("x")


@pytest.fixture
def sleeper():
    """A program of somebody else, running."""
    p = subprocess.Popen(SLEEP)
    yield p
    p.kill()
    p.wait()


class Web:
    """A small web server; do(handler) answers each request."""

    def __init__(self, do):
        self.seen = seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(f"{self.command} {self.path}")
                do(self)

            do_POST = do_GET

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


def reply(h, body, code=200):
    h.rfile.read(int(h.headers.get("Content-Length") or 0))
    h.send_response(code)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


# ---------------------------------------------------------------- does the computer suit it?
def test_memory_and_disk_are_read_on_this_computer(box, monkeypatch):
    monkeypatch.undo()
    pc = AH.computer()
    assert pc["memory"] > GB and pc["disk_free"] > 0


@pytest.mark.parametrize("gib, warned", [(7.7, "8 GB"), (11.0, "11 GB"), (11.7, ""), (15.6, ""), (0, "")])
def test_a_small_computer_gets_a_warning_before_download_and_start(box, monkeypatch, gib, warned):
    monkeypatch.setattr(AH, "computer", lambda: {"memory": gib * 2**30, "disk_free": 100 * GB})
    for ready in (False, True):
        if ready:
            install(box)
        s = AH.status()
        assert s["installed"] is ready
        if warned:
            assert f"has {warned} of memory" in s["warning"] and "Scanning works without the AI" in s["warning"]
        else:
            assert s["warning"] == ""


def test_the_admin_may_go_on_with_a_small_computer(box, monkeypatch):
    monkeypatch.setattr(AH, "computer", lambda: {"memory": 8 * 2**30, "disk_free": 100 * GB})
    started = []
    monkeypatch.setattr(AH, "_download", lambda: started.append(1))
    assert AH.api_download(None)["phase"] == "downloading"
    for _ in range(100):
        if started:
            break
        time.sleep(0.02)
    assert started


def test_too_little_disk_space_refuses_the_download_and_says_how_much(box, monkeypatch):
    monkeypatch.setattr(AH, "computer", lambda: {"memory": 16 * 2**30, "disk_free": 3.4 * GB})
    monkeypatch.setattr(AH, "_download", lambda: pytest.fail("the download started"))
    r = AH.api_download(None)
    assert r.status_code == 409 and "it needs 5.0 GB, and this disk has 3.4 GB" in json.loads(r.body)["error"]
    assert AH._state["phase"] == "idle" and "Not enough free disk space" in AH.status()["warning"]


def test_only_the_missing_part_of_the_download_counts(box, monkeypatch):
    monkeypatch.setattr(AH, "MODEL", ("model.gguf", "0" * 64, 1000))
    monkeypatch.setattr(AH, "MMPROJ", ("mm.gguf", "0" * 64, 500))
    assert AH._missing() == AH.RUNTIME_SIZE + 1500
    (box / "model.gguf.part").write_bytes(b"x" * 400)
    (box / "mm.gguf").write_bytes(b"x" * 500)
    (box / "mm.gguf.ok").write_text("0")
    assert AH._missing() == AH.RUNTIME_SIZE + 600
    assert AH._no_room(None) == "", "unknown free space must not stop anybody"


def test_a_disk_that_fills_up_loses_the_partial_file(box, monkeypatch):
    """Something else filled the disk during the download: the scanner could not save a card any more."""
    real = open

    class Full(io.BytesIO):
        def write(self, b):
            raise OSError(28, "No space left on device")

    def full_open(p, mode="r", *a, **kw):
        if str(p).endswith(".part") and mode in ("ab", "wb"):
            real(p, mode).close()
            return Full()
        return real(p, mode, *a, **kw)

    monkeypatch.setattr(AH, "open", full_open, raising=False)
    with Web(lambda h: reply(h, b"x" * 1000)) as web:
        with pytest.raises(RuntimeError, match="disk is full"):
            AH._fetch(web.url + "/f", str(box / "model.gguf"), "0" * 64, "model")
    assert not (box / "model.gguf.part").exists()


# ---------------------------------------------------------------- the download
FILE = bytes(range(256)) * 40  # 10 KB
SHA = hashlib.sha256(FILE).hexdigest()


def website(cuts=(), page=None):
    """Sends FILE and understands Range, as the real sites do. cuts: how many bytes the first answers send before the
    connection ends as if the file were complete. page: another page that is sent instead of the file."""
    cuts = list(cuts)

    def do(h):
        a = int((h.headers.get("Range") or "bytes=0-")[6:-1])
        h.server.ranges = getattr(h.server, "ranges", []) + [a]
        if page is not None:
            return reply(h, page)
        if a >= len(FILE):
            return reply(h, b"", 416)
        h.send_response(206 if a else 200)
        h.send_header("Content-Length", str(len(FILE) - a))
        h.end_headers()
        h.wfile.write(FILE[a : a + cuts.pop(0)] if cuts else FILE[a:])

    return Web(do)


@pytest.fixture
def fetch(box, monkeypatch):
    waits, notes = [], []
    monkeypatch.setattr(AH, "RETRY_WAIT", 0)
    sleep = lambda s: waits.append(s) or notes.append(AH._state["note"])
    monkeypatch.setattr(AH, "time", types.SimpleNamespace(sleep=sleep, monotonic=time.monotonic))

    def run(web, size=10240):
        AH._fetch(web.url + "/f", str(box / "f"), SHA, "model", size)
        assert (box / "f").read_bytes() == FILE and (box / "f.ok").exists() and not (box / "f.part").exists()

    run.notes, run.part = notes, box / "f.part"
    return run


@pytest.mark.parametrize("size", [len(FILE), 0])
def test_a_connection_that_drops_twice_goes_on_by_itself(fetch, size):
    with website(cuts=(3000, 2000)) as web:
        fetch(web, size)
        assert web.srv.ranges == [0, 3000, 5000], "every try goes on where the last one stopped"
    assert fetch.notes == ["Connection lost, continuing"] * 2 and AH._state["note"] == ""


def test_a_connection_that_stays_away_keeps_what_there_is(fetch):
    with website(cuts=(3000,) + (0,) * 9) as web:
        with pytest.raises(RuntimeError, match="goes on where it stopped"):
            fetch(web)
        assert len(web.srv.ranges) == 1 + AH.RETRIES and fetch.part.stat().st_size == 3000
    with website() as web:
        fetch(web)
        assert web.srv.ranges == [3000]


def test_no_connection_at_all_is_said_at_once(fetch):
    fetch.part.write_bytes(FILE[:100])
    with website() as web:
        pass
    with pytest.raises(OSError):
        fetch(web)
    assert not fetch.notes and fetch.part.stat().st_size == 100


def test_the_app_was_closed_while_it_checked_the_finished_file(fetch):
    """Every later try asked for the bytes after the end and got 'nothing left to send', for ever."""
    fetch.part.write_bytes(FILE)
    with website() as web:
        fetch(web)
        assert web.seen == []


def test_nothing_left_to_send_starts_over_once(fetch):
    fetch.part.write_bytes(FILE)
    with website() as web:
        fetch(web, 0)  # the size is not known here
        assert web.srv.ranges == [len(FILE), 0]
    (fetch.part.parent / "f.ok").unlink()
    fetch.part.write_bytes(FILE)
    with Web(lambda h: reply(h, b"", 416)) as web:
        with pytest.raises(OSError, match="416"):
            fetch(web, 0)
        assert len(web.seen) == 2


def test_only_a_complete_file_with_a_wrong_checksum_is_deleted(fetch):
    fetch.part.write_bytes(b"?" + FILE[1:4000])
    with website() as web:
        with pytest.raises(RuntimeError, match="checksum"):
            fetch(web)
    assert not fetch.part.exists()


def test_the_sign_in_page_of_a_network_is_not_taken_for_the_file(fetch):
    fetch.part.write_bytes(FILE[:4000])
    with website(page=b"<html>Welcome to the Wi-Fi</html>") as web:
        with pytest.raises(RuntimeError, match="something else"):
            fetch(web)
    assert fetch.part.read_bytes() == FILE[:4000]


def test_an_unfinished_download_can_be_removed(box):
    (box / "llama").rmdir()
    assert AH.status()["files"] is False
    (box / "model.gguf.part").write_bytes(b"x")
    s = AH.status()
    assert s["files"] is True and s["installed"] is False
    assert AH.api_remove(None)["files"] is False and not box.exists()


# ---------------------------------------------------------------- a server that a crash left behind
def test_the_program_of_a_running_process(sleeper):
    prog = AH._program(sleeper.pid)
    assert os.path.isfile(prog) and "python" in os.path.basename(prog).lower()
    sleeper.kill()
    sleeper.wait()
    assert AH._program(sleeper.pid) is None


def test_the_process_number_of_another_program_is_left_alone(box, sleeper):
    """The computer was restarted: the number in the file now belongs to some other program."""
    (box / "server-pid").write_text(str(sleeper.pid))
    install(box)
    assert AH.status()["leftover"] is False
    AH.stop(leftover=True)
    AH.api_remove(None)
    assert sleeper.poll() is None
    for junk in ("", "abc", "0", "-1"):
        box.mkdir(exist_ok=True)
        (box / "server-pid").write_text(junk)
        AH.stop(leftover=True)


def test_a_leftover_server_is_shown_and_stop_ends_it(box, sleeper, monkeypatch):
    """The stand-in is a program whose file really lies in 'our' folder, so the real check runs on every system."""
    (box / "server-pid").write_text(str(sleeper.pid))
    (box / "api-key").write_text("old-key\n")
    monkeypatch.setattr(AH, "DIR", os.path.dirname(AH._program(sleeper.pid)))
    monkeypatch.setattr(AH, "installed", lambda: True)
    threading.Thread(target=sleeper.wait, daemon=True).start()  # as the system does for a program without a parent
    s = AH.status()
    assert s["leftover"] is True and s["running"] is False and s["port_taken"] is False
    AH.stop()  # what every program that loaded this module does at its end
    assert sleeper.poll() is None and AH._leftover() == sleeper.pid
    assert AH.api_stop(None)["leftover"] is False
    assert sleeper.wait(5) is not None
    assert not (box / "server-pid").exists() and not (box / "api-key").exists()


def test_remove_ends_a_leftover_server_first(box, sleeper, monkeypatch):
    """Windows can't delete the files of a program that runs."""
    (box / "server-pid").write_text(str(sleeper.pid))
    monkeypatch.setattr(AH, "DIR", os.path.dirname(AH._program(sleeper.pid)))
    threading.Thread(target=sleeper.wait, daemon=True).start()
    ended = []  # nothing is deleted here: DIR is the folder of the test's own Python
    rmtree = lambda d, **k: ended.append((d, sleeper.wait(5) is not None))
    monkeypatch.setattr(AH, "shutil", types.SimpleNamespace(rmtree=rmtree, disk_usage=AH.shutil.disk_usage))
    AH.api_remove(None)
    assert ended == [(AH.DIR, True)]


def test_closing_one_copy_of_the_app_keeps_the_key_of_the_other(box, sleeper):
    """Two copies of the app, opened during a slow start: the second one ended the first one's server and runs its own."""
    old = subprocess.Popen([sys.executable, "-c", ""])
    old.wait()
    files = {"api-key": "key-of-the-other\n", "server-pid": str(sleeper.pid)}
    for f, text in files.items():
        (box / f).write_text(text)
    AH._proc["p"] = old
    AH.stop()
    assert {f: (box / f).read_text() for f in files if (box / f).exists()} == files
    (box / "server-pid").write_text(str(old.pid))  # its own server: both go
    AH._proc["p"] = old
    AH.stop()
    assert not (box / "api-key").exists() and not (box / "server-pid").exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs a copy of a program that runs from any folder")
def test_the_app_is_killed_and_started_again(box, monkeypatch):
    """The first server is still there and answers; the second start ends it and runs one new one with a new key."""
    import shutil

    install(box)
    prog = box / "llama" / "llama-server"
    shutil.copy(os.path.realpath(sys.executable), prog)
    prog.chmod(0o755)
    lib = os.path.join(sys.base_prefix, "lib")
    env = os.environ | {"PYTHONHOME": sys.base_prefix, "LD_LIBRARY_PATH": lib}
    code = (
        "import http.server as h; h.HTTPServer(('127.0.0.1', %d), h.BaseHTTPRequestHandler).serve_forever()" % AH.PORT
    )
    real, made = subprocess.Popen, []

    def popen(cmd, **kw):
        made.append(real([cmd[0], "-c", code], env=env, **kw))
        threading.Thread(target=made[-1].wait, daemon=True).start()
        return made[-1]

    monkeypatch.setattr(AH, "subprocess", types.SimpleNamespace(**vars(subprocess) | {"Popen": popen}))

    def answers():
        for _ in range(200):
            if AH._port_answers():
                return True
            time.sleep(0.05)

    try:
        assert AH.start() is True and answers()
        first, key = made[0], (box / "api-key").read_text()
        AH._proc["p"] = None  # the app was killed: the next one knows nothing about the server
        s = AH.status()
        assert s["leftover"] is True and s["running"] is False
        # with gigabytes in memory the port of the ended server answers a moment longer than the program can be seen
        port, late = AH._port_answers, [True] * 3
        monkeypatch.setattr(AH, "_port_answers", lambda: late.pop() if late else port())
        assert AH.start() is True and answers()
        assert first.wait(5) is not None and [p.poll() is None for p in made] == [False, True]
        assert (box / "api-key").read_text() != key and AH.status()["leftover"] is False
        AH.stop()
        assert made[1].poll() is not None and not (box / "server-pid").exists()
    finally:
        for p in made:
            if p.poll() is None:
                p.kill()


def test_another_program_on_the_port_is_named(box):
    install(box)
    assert AH.status()["port_taken"] is False
    with Web(lambda h: reply(h, b"", 404)) as web:
        AH.PORT = web.srv.server_port  # put back by the fixture
        assert AH.status()["port_taken"] is True
        assert AH.start() is False and not (box / "api-key").exists()


# ---------------------------------------------------------------- a newer build of the model server
def test_an_installed_older_build_offers_the_update(box, monkeypatch):
    install(box)
    (box / "llama" / "build").write_text("b1")
    assert AH.status()["update"] is True
    (box / "llama" / "build").write_text(AH.LLAMA_BUILD)
    assert AH.status()["update"] is False
    (box / "llama" / "build").unlink()  # installed before the build was saved
    assert AH.status()["update"] is True
    (box / "llama-test.zip.ok").write_text("0")
    assert AH.status()["update"] is False


def test_the_update_replaces_the_program_and_keeps_model_and_choice(box, monkeypatch):
    import zipfile
    from app import auth

    install(box)
    (box / "llama" / "build").write_text("b1")
    for f in (AH.MODEL[0], AH.MMPROJ[0]):
        (box / (f + ".ok")).write_text("0")
    name = "llama-server.exe" if os.name == "nt" else "llama-server"
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("new/" + name, "new program")
    calls = []
    monkeypatch.setattr(AH, "llama_asset", lambda: ("llama-new.zip", hashlib.sha256(b.getvalue()).hexdigest()))
    monkeypatch.setattr(AH, "stop", lambda leftover=False: calls.append(("stop", leftover)))
    monkeypatch.setattr(AH, "start", lambda: calls.append("start"))
    monkeypatch.setattr(auth, "set_setting", lambda *a: calls.append(a))
    with Web(lambda h: reply(h, b.getvalue())) as web:
        monkeypatch.setattr(AH, "_GH", web.url + "/")
        AH._download()
        assert web.seen == ["GET /llama-new.zip"]
    assert AH._state["phase"] == "installed", AH._state
    assert calls == [("stop", True), "start"], "an update must not switch the AI check on"
    assert open(AH._server_path()).read() == "new program" and AH.status()["update"] is False


# ---------------------------------------------------------------- the computer's proxy settings
def test_the_ai_on_this_computer_is_asked_without_the_proxy(monkeypatch):
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (64, 40), "white").save(b, "JPEG")
    said = json.dumps({"status": "ok", "choices": [{"message": {"content": '{"company": "Oak Hill"}'}}]}).encode()
    with Web(lambda h: reply(h, b"no", 403)) as proxy, Web(lambda h: reply(h, said)) as ai:
        for k in ("no_proxy", "NO_PROXY", "HTTP_PROXY"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("http_proxy", proxy.url)
        monkeypatch.setattr(vlm.urllib.request, "_opener", None)  # urlopen keeps the settings of its first call
        monkeypatch.setattr(vlm, "URL", ai.url)
        assert vlm.available() is True and vlm.loading() is False
        assert vlm.extract(b.getvalue(), "x") == {"company": "Oak Hill"}
        assert proxy.seen == [] and ai.seen[-1] == "POST /v1/chat/completions"
        monkeypatch.setattr(vlm, "URL", "http://ai.example.org:8090")  # on another computer: as before
        assert vlm.available() is False and proxy.seen
