"""The upload and reading line on the server: whatever stops the app, every photo becomes exactly one card, nobody's file is
blamed for it, and a read that failed can be tried again. All people here are made up."""

import contextlib, io, json, os, queue, random, signal, socket, sqlite3, subprocess, sys, threading, time, types
import urllib.error, urllib.request
import pytest
from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def photo(seed):
    r = random.Random(seed)
    im = Image.frombytes("L", (60, 34), r.randbytes(60 * 34)).resize((600, 340)).convert("RGB")
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def answer(name="Quill"):
    return {
        "engine": "t",
        "text": "x",
        "fields": {"first_name": name, "last_name": "Tester", "emails": [], "phones": []},
    }


@pytest.fixture
def q(env, monkeypatch):
    """env with an empty job table and inbox; the reading step is a stand-in (q["scan"] can be replaced)."""
    ui = env["ui"]

    def idle():
        end = time.time() + 30
        while any(j["state"] in ("reading", "splitting") for j in list(ui.JOBS.values())) and time.time() < end:
            time.sleep(0.02)

    idle()
    d = dict(env, scan=lambda *a, **k: answer())
    monkeypatch.setattr(ui, "scan_limited", lambda *a, **k: d["scan"](*a, **k))
    for n in os.listdir(ui.INBOX):
        with contextlib.suppress(FileNotFoundError):  # an upload of the test before is just being finished
            os.remove(os.path.join(ui.INBOX, n))
    ui.JOBS.clear()
    ui.CANCELLED_BATCH.clear()
    ui.reader.STOPPING.clear()
    yield d
    ui.reader.STOPPING.clear()
    idle()


def send(client, seed, batch, name="card.jpg", **data):
    r = client.post(
        "/api/jobs",
        files={"image": (name, photo(seed), "image/jpeg")},
        data={"batch": batch, "batch_label": batch, **data},
    )
    assert r.status_code == 200, r.text
    return r.json()["job"]


def job(client, jid):
    js = client.get("/api/jobs?ids=" + jid).json()["jobs"]
    return js[0] if js else None


def wait(client, jid, *states, s=30):
    end = time.time() + s
    while time.time() < end:
        j = job(client, jid)
        if j and j["state"] in (states or ("done", "error", "split", "cancelled")):
            return j
        time.sleep(0.02)
    raise AssertionError(f"{jid} is {job(client, jid)}, not {states}")


def cards(ui, batch):
    return [r[0] for r in ui.db().execute("SELECT card_id FROM card_meta WHERE batch=? ORDER BY card_id", (batch,))]


def inbox(ui, jid):
    return {n[len(jid) :] for n in os.listdir(ui.INBOX) if n.startswith(jid)}


def until_stopped(ui, started):
    """A read that goes on until the app stops the reader child."""

    def scan(*a, **k):
        started.set()
        assert ui.reader.STOPPING.wait(20)
        raise ui.reader.ReaderError("The scanner is closing.")

    return scan


# ---------------------------------------------------------------- closing and crashing
def test_closing_puts_the_photo_being_read_back_in_line(q):
    ui, c = q["ui"], q["rev"]
    started = threading.Event()
    q["scan"] = until_stopped(ui, started)
    photos = set(os.listdir(ui.UP))
    a, b = send(c, "stop-a", "qs-stop"), send(c, "stop-b", "qs-stop")
    assert started.wait(20)
    t = time.time()
    assert ui.stop_reading() is True and time.time() - t < 5, (
        "closing waits for the read to stop, not for the whole line"
    )
    assert inbox(ui, a) == inbox(ui, b) == {".bin", ".json"}, "no mark that would blame the photo"
    assert set(os.listdir(ui.UP)) == photos and not cards(ui, "qs-stop")
    assert job(c, a)["state"] == job(c, b)["state"] == "queued", "an open page sees them waiting, not lost"
    # the next start
    ui.reader.STOPPING.clear()
    q["scan"] = lambda *a, **k: answer()
    assert ui.recover() == 2
    assert wait(c, a)["state"] == wait(c, b)["state"] == "done"
    assert len(cards(ui, "qs-stop")) == 2 and not inbox(ui, a) and not inbox(ui, b)


def test_a_crash_does_not_blame_the_photo(q):
    """Set aside only when the app died again and again on the same file; 'Try again' still works then."""
    ui, c = q["ui"], q["rev"]
    uid = c.get("/api/me").json()["id"]
    jid = "c0de00000001"
    args = {"engine": "auto", "ext": ".jpg", "batch": "qs-crash", "label": "qs-crash", "fname": "a.jpg", "sha": "s1"}
    ui._inbox_write(jid, ".bin", photo("crash"))
    ui._save_args(jid, args | {"who": "RR", "uid": uid})
    held = []
    with pytest.MonkeyPatch.context() as m:
        m.setattr(ui.POOL, "submit", lambda fn, jid, data, **kw: held.append(kw))
        for n in range(1, ui.MAX_CRASHES):
            open(ui._inbox(jid, ".reading"), "w").close()  # died while reading it
            ui.JOBS.clear()
            assert ui.recover() == 1 and len(held) == n and "tries" not in held[-1]
            assert inbox(ui, jid) == {".bin", ".json"}
        open(ui._inbox(jid, ".reading"), "w").close()
        ui.JOBS.clear()
        assert ui.recover() == 0
    j = job(c, jid)
    assert j["state"] == "error" and "set aside" in j["error"] and j["can_retry"] is True
    ui.JOBS.clear()
    assert ui.recover() == 0, "the next start leaves it alone"
    assert c.post(f"/api/jobs/{jid}/retry", json={}).status_code == 200
    assert wait(c, jid)["state"] == "done" and len(cards(ui, "qs-crash")) == 1 and not inbox(ui, jid)


def test_a_crash_after_the_card_was_saved_makes_no_second_card(q):
    ui, st, c = q["ui"], q["store"], q["rev"]
    jid = "c0de00000002"
    data = photo("after")
    args = {
        "engine": "auto",
        "ext": ".jpg",
        "batch": "qs-after",
        "label": "x",
        "fname": "a.jpg",
        "sha": "s2",
        "who": "RR",
    }
    ui.JOBS[jid] = {"id": jid, "state": "reading", "batch": "qs-after"}
    cid, _ = ui.ingest(data, None, ".jpg", jid=jid, meta_kw={"batch": "qs-after", "sha256": "s2"}, who="RR")
    h = [r[0] for r in ui.db().execute("SELECT action FROM card_history WHERE card_id=?", (cid,))]
    assert h == ["scanned"] and ui.meta(cid)["field_sources"], "saved in one step with the card"
    # a second copy of the app reading the same upload can't add it again, and doesn't take the card's photo away
    with pytest.raises(sqlite3.IntegrityError):
        ui.ingest(data, None, ".jpg", jid=jid, meta_kw={"batch": "qs-after"})
    assert os.path.isfile(os.path.join(ui.UP, st.get(cid)["image"]))
    ui._inbox_write(jid, ".bin", data)
    ui._inbox_write(jid, ".back", photo("after-back"))
    ui._save_args(jid, args)
    open(ui._inbox(jid, ".reading"), "w").close()
    ui.JOBS.clear()
    assert ui.recover() == 1
    j = wait(c, jid)
    assert j["state"] == "done" and j["card"]["id"] == cid and cards(ui, "qs-after") == [cid]
    assert ui.meta(cid)["back_image"], "what was still to do was done: the back photo"


def test_an_error_after_the_card_was_saved_is_not_a_failed_read(q, monkeypatch):
    ui, c = q["ui"], q["rev"]
    monkeypatch.setattr(ui, "maybe_ai_check", lambda *a, **k: 1 / 0)
    j = wait(c, send(c, "late", "qs-late"))
    assert j["state"] == "done" and [j["card"]["id"]] == cards(ui, "qs-late")


def test_card_saved_by_the_older_version_is_not_made_twice(q):
    """First start after an update: the old version stopped after it had saved the card. Its cards have no upload number, and
    the .json of its uploads no user number."""
    ui, st, c = q["ui"], q["store"], q["rev"]
    jid, batch = "c0de00000006", "qs-update"
    args = dict(engine="auto", ext=".jpg", batch=batch, label=batch, fname="a.jpg", sha="s6", who="RR")
    q["scan"] = lambda *a, **k: read.append(1) or answer()

    def older(age, sha="s6"):
        cid = st.add("t", "x", answer()["fields"], "none.jpg")
        ui.set_meta(cid, batch=batch, sha256=sha)
        with ui.db() as d:
            d.execute("UPDATE cards SET created=created-? WHERE id=?", (age, cid))
        return cid

    def start(jid, **more):
        ui._inbox_write(jid, ".bin", photo("update"))
        ui._save_args(jid, args | more)
        open(ui._inbox(jid, ".reading"), "w").close()
        ui.JOBS.clear()
        assert ui.recover() == 1
        return wait(c, jid)

    read = []
    older(3600)  # the same photo, scanned long before this upload
    cid = older(0)
    j = start(jid)
    assert j["state"] == "done" and j["card"]["id"] == cid and not read and len(cards(ui, batch)) == 2
    assert not inbox(ui, jid)
    start("c0de00000007")  # its card was not saved: the photo is read
    start("c0de00000008", uid=None)  # sent to this version: only the upload number counts
    assert len(read) == 2 and len(cards(ui, batch)) == 4


@pytest.mark.skipif(os.name != "posix", reason="on Windows the reader has no console, so Ctrl+C does not reach it")
def test_a_reader_ended_from_outside_does_not_blame_the_photo(q, monkeypatch):
    """Ctrl+C, systemd and a shutdown signal every process at once: the reader is gone before the app starts to close."""
    ui, c, reader = q["ui"], q["rev"], q["ui"].reader
    b = io.BytesIO()
    Image.new("RGB", (300, 170), "white").save(b, "PDF")
    started, on_start = [], []

    def popen(*a, **k):
        p = subprocess.Popen(*a, **k)
        started.append(os.getsid(p.pid))
        on_start.pop(0)(p) if on_start else None
        return p

    monkeypatch.setattr(reader, "subprocess", types.SimpleNamespace(**vars(subprocess) | {"Popen": popen}))
    on_start[:] = [lambda p: p.terminate()]
    assert reader.run_count(b.getvalue()) == 1 and len(started) == 2, "the app goes on running: read once more"
    assert os.getsid(0) not in started, "Ctrl+C in the terminal doesn't reach the reader"
    on_start[:] = [lambda p: p.send_signal(signal.SIGINT), lambda p: p.terminate()]
    with pytest.raises(reader.ReaderError, match="couldn't be read safely"):
        reader.run_count(b.getvalue())  # but not for ever

    def scan(*a, **k):
        on_start[:] = [lambda p: p.terminate(), lambda p: reader.stop_all()]
        return reader.run_count(b.getvalue())

    q["scan"] = scan
    jid = send(c, "group", "qs-group")
    assert wait(c, jid, "queued", "error")["state"] == "queued"
    assert reader.STOPPING.wait(20) and ui.stop_reading()
    assert inbox(ui, jid) == {".bin", ".json"} and job(c, jid)["state"] == "queued"


def test_closing_ends_the_reader_child(q):
    reader = q["ui"].reader
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    reader.RUNNING["qs-child"] = p
    try:
        reader.stop_all()
        assert p.wait(20) != 0
    finally:
        reader.RUNNING.pop("qs-child")
        p.kill()


def test_served_app_waits_for_the_workers_and_stops_reading_when_it_ends(q, monkeypatch):
    """The start and the end of serving (app/main.py _lifespan), while another copy still runs the workers."""
    from app import main

    ui, c = q["ui"], q["rev"]
    for n in ("_startup_checks", "_ai_banner"):
        monkeypatch.setattr(main, n, lambda: None)
    monkeypatch.setattr(main._aih, "autostart", lambda: None)
    monkeypatch.setattr(main._updates, "check_in_background", lambda: None)
    monkeypatch.setattr(ui, "WORKERS", dict(ui.WORKERS, started=False, lock_fd=None))
    monkeypatch.setattr(ui, "LOCK_PATH", os.path.join(ui.DATA, ".qs-workers.lock"))
    started = threading.Event()
    q["scan"] = until_stopped(ui, started)
    fd = ui._take_lock()
    try:
        with type(c)(main.app):
            assert "wait-for-workers" in [t.name for t in threading.enumerate()] and not ui.WORKERS["started"]
            jid = send(c, "serve", "qs-serve")
            assert started.wait(20)
        assert ui.reader.STOPPING.is_set() and inbox(ui, jid) == {".bin", ".json"}
    finally:
        os.close(fd)


def test_closing_the_desktop_app_stops_reading_first(tmp_path):
    code = """
import signal, sys, uvicorn
uvicorn.Server.run = lambda self: signal.raise_signal(signal.SIGTERM)
sys.path.insert(0, "packaging")
import launcher
launcher.main(["--headless", "--port", "1"])
from app import reader
sys.exit(0 if reader.STOPPING.is_set() else 3)
"""
    env = dict(os.environ, GAC_DATA_DIR=str(tmp_path), GAC_BACKUP="0", GAC_UPDATE_CHECK="0")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]


@pytest.mark.parametrize("step", ["set_meta", "log"])
def test_card_photo_and_history_are_saved_together_or_not_at_all(q, monkeypatch, step):
    ui = q["ui"]
    n, photos = len(q["store"].all_()), set(os.listdir(ui.UP))
    monkeypatch.setattr(ui, step, lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        ui.ingest(photo("half"), None, ".jpg", jid="c0de00000009", meta_kw={"batch": "qs-half"}, who="RR")
    assert len(q["store"].all_()) == n and set(os.listdir(ui.UP)) == photos


def test_recovery_leaves_uploads_of_this_start_alone(q):
    ui, c = q["ui"], q["rev"]
    go = threading.Event()
    q["scan"] = lambda *a, **k: go.wait(20) and answer()
    a, b = send(c, "live-a", "qs-live"), send(c, "live-b", "qs-live")
    wait(c, a, "reading")
    assert ui.recover() == 0
    go.set()
    assert wait(c, a)["state"] == wait(c, b)["state"] == "done" and len(cards(ui, "qs-live")) == 2


CHILD = """
import sys, time, types, random
import uvicorn
from app import ui, reader
def scan(*a, **k):
    for _ in range(8):
        if reader.STOPPING.is_set(): raise reader.ReaderError("The scanner is closing.")
        time.sleep(0.05)
    return {"engine": "t", "text": "x", "fields": {"first_name": "Quill", "last_name": "T", "emails": [], "phones": []}}
ui.scan_limited = scan
from app.main import app
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
"""


def test_killed_and_stopped_servers_lose_nothing(tmp_path):
    """The real app in its own process, killed or stopped several times while it reads photos and a PDF."""
    env = dict(
        os.environ,
        GAC_DATA_DIR=str(tmp_path),
        GAC_DB=str(tmp_path / "cards.db"),
        GAC_BACKUP="0",
        GAC_UPDATE_CHECK="0",
        GAC_ALLOWED_HOSTS="",
        MCTRADE_TEMPLATE=str(tmp_path / "t.xlsx"),
    )
    cookies = {}

    def call(url, data=None, headers=None):
        h = {"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()), "Origin": base} | (headers or {})
        if data is not None and cookies.get("gac_csrf"):
            h["X-CSRF-Token"] = cookies["gac_csrf"]
        with urllib.request.urlopen(urllib.request.Request(base + url, data=data, headers=h), timeout=30) as r:
            for k, v in r.headers.items():
                if k.lower() == "set-cookie":
                    cookies.update([v.split(";")[0].split("=", 1)])
            return json.loads(r.read())

    def start():
        log = open(tmp_path / "log.txt", "ab")
        p = subprocess.Popen([sys.executable, "-c", CHILD, str(port)], cwd=ROOT, env=env, stdout=log, stderr=log)
        for _ in range(600):
            assert p.poll() is None, (tmp_path / "log.txt").read_text()[-3000:]
            try:
                urllib.request.urlopen(base + "/health", timeout=5).close()
                return p
            except OSError:
                time.sleep(0.1)
        raise AssertionError("the server did not start")

    def upload(name, data, kind):
        b = b"----q"
        body = b""
        for k, v in (("batch", "k1"), ("batch_label", "Kill test")):
            body += b'--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k.encode(), v.encode())
        body += b'--%s\r\nContent-Disposition: form-data; name="image"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (
            b,
            name.encode(),
            kind.encode(),
        )
        body += data + b"\r\n--%s--\r\n" % b
        return call("/api/jobs", body, {"Content-Type": "multipart/form-data; boundary=----q"})["job"]

    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    p = start()
    try:
        me = {"username": "erin", "display": "Erin Example", "password": "kill-test-pass-1"}
        call("/api/auth/setup", json.dumps(me).encode(), {"Content-Type": "application/json"})
        ids = [upload(f"p{i}.jpg", photo(f"kill-{i}"), "image/jpeg") for i in range(4)]
        pages = [Image.open(io.BytesIO(photo(f"kill-page-{i}"))) for i in range(3)]
        b = io.BytesIO()
        pages[0].save(b, "PDF", save_all=True, append_images=pages[1:], resolution=150)
        ids.append(upload("doc.pdf", b.getvalue(), "application/pdf"))
        for stop in (signal.SIGTERM, "kill", signal.SIGTERM):  # Windows: both end the process at once
            time.sleep(0.7)
            p.kill() if stop == "kill" else p.send_signal(stop)
            p.wait(30)
            p = start()
        end = time.time() + 120
        while time.time() < end:
            js = {j["id"]: j for j in call("/api/jobs?ids=" + ",".join(ids))["jobs"]}
            left = [n for n in os.listdir(tmp_path / "inbox") if n.endswith((".json", ".reading"))]
            if len(js) == 5 and not left and all(j["state"] in ("done", "split", "error") for j in js.values()):
                break
            time.sleep(0.1)
        assert {j["state"] for j in js.values()} == {"done", "split"}, js
        with sqlite3.connect(tmp_path / "cards.db") as db:
            names = [r[0] for r in db.execute("SELECT filename FROM card_meta ORDER BY filename")]
        assert len(names) == 7 and len(set(names)) == 7, names  # 4 photos and 3 pages, none missing, none twice
        assert len(os.listdir(tmp_path / "uploads")) == 7
    finally:
        p.kill()
        p.wait()


def test_the_reopened_app_takes_over_when_the_old_one_has_ended(q, monkeypatch):
    ui = q["ui"]
    tries, got = [], threading.Event()
    monkeypatch.setattr(ui, "_take_lock", lambda: tries.append(1) or (77 if len(tries) > 1 else None))
    monkeypatch.setattr(ui, "_run_workers", lambda fd: fd == 77 and got.set())
    ui.workers_when_free()
    assert got.wait(20) and len(tries) == 2


# ---------------------------------------------------------------- PDFs
@pytest.fixture
def pdf(q, monkeypatch):
    """Each page of a 'PDF' is one made-up card. pdf["add"] puts one in line; pdf["page"] can be set to a function that runs
    while a page is read; pdf["order"] = the pages in the order they were read."""
    ui = q["ui"]
    d = dict(q, order=[], page=lambda fname, i: None)

    def run_page(data, i, n, fname, key=None):
        d["order"].append((fname, i))
        d["page"](fname, i)
        return [(photo(f"{fname}-{i}"), f"{fname} (page {i + 1} of {n})")]

    monkeypatch.setattr(ui.reader, "run_page", run_page)
    d["add"] = lambda fname, n, batch, who="RR", uid=None: ui._enqueue_pdf(
        b"%PDF", fname, n, "auto", batch, batch, "", who, False, uid=uid
    )["job"]
    return d


def test_pdf_goes_on_with_the_page_it_was_at(pdf):
    ui, c = pdf["ui"], pdf["rev"]
    started = threading.Event()

    def page(fname, i):
        if i == 1:
            until_stopped(ui, started)()

    pdf["page"] = page
    jid = pdf["add"]("three.pdf", 3, "qs-pdf")
    assert started.wait(20)
    ui.stop_reading()
    assert inbox(ui, jid) == {".pdf", ".json"} and job(c, jid)["state"] == "queued"
    pdf["page"] = lambda fname, i: None
    ui.reader.STOPPING.clear()
    ui.recover()
    j = wait(c, jid)
    assert j["state"] == "split" and len(j["children"]) == 3
    for k in j["children"]:
        assert wait(c, k["job"])["state"] == "done"
    assert len(cards(ui, "qs-pdf")) == 3 and not inbox(ui, jid)
    assert [i for _, i in pdf["order"]] == [0, 1, 1, 2], "the page that was finished is not read again"


def test_pdf_page_queued_just_before_a_crash_is_not_queued_twice(pdf):
    ui, c = pdf["ui"], pdf["rev"]
    jid = pdf["add"]("two.pdf", 2, "qs-pdf2")
    first = wait(c, jid)["children"]
    for k in first:
        wait(c, k["job"])
    # the app died after page 2's card was queued but before that was written down
    ui._inbox_write(jid, ".pdf", b"%PDF")
    args = dict(
        kind="pdf", engine="auto", batch="qs-pdf2", label="", fname="two.pdf", pages=2, allow_duplicate="", who="RR"
    )
    ui._save_args(jid, args | {"next": 1, "made": 1, "children": first[:1]})
    open(ui._inbox(jid, ".reading"), "w").close()
    ui.JOBS.clear()
    assert ui.recover() == 1
    again = wait(c, jid)
    assert [k["job"] for k in again["children"]] == [k["job"] for k in first] and len(cards(ui, "qs-pdf2")) == 2


def test_pdf_page_that_crashes_the_app_is_left_out_and_the_rest_is_read(pdf):
    ui, c = pdf["ui"], pdf["rev"]
    jid = "c0de00000003"
    ui._inbox_write(jid, ".pdf", b"%PDF")
    args = dict(
        kind="pdf", engine="auto", batch="qs-bad", label="", fname="bad.pdf", pages=3, allow_duplicate="", who="RR"
    )
    ui._save_args(
        jid, args | {"next": 1, "tries": ui.MAX_CRASHES - 1, "children": [{"file": "p1", "job": "c0de0000000f"}]}
    )
    open(ui._inbox(jid, ".reading"), "w").close()
    assert ui.recover() == 1
    j = wait(c, jid)
    assert j["state"] == "split" and [i for _, i in pdf["order"]] == [2]
    assert "page 2 of 3" in j["children"][1]["file"] and "left out" in j["children"][1]["error"]


def test_people_take_turns(pdf):
    """Two people's PDFs, page by page; and in the reading line one person's stack doesn't keep the next one waiting."""
    ui = pdf["ui"]
    go = threading.Event()
    pdf["page"] = lambda fname, i: go.wait(20)
    pdf["add"]("big.pdf", 4, "qs-t1", "AA", 901)
    pdf["add"]("small.pdf", 2, "qs-t2", "AA", 902)  # same initials, another person
    go.set()
    end = time.time() + 30
    while len(pdf["order"]) < 6 and time.time() < end:
        time.sleep(0.02)
    assert [f[0] + str(i) for f, i in pdf["order"]] == ["b0", "s0", "b1", "s1", "b2", "b3"]
    line = ui._ReadLine(1)
    gate, got = threading.Event(), []
    first = line.submit(lambda jid, data, **kw: gate.wait(20), "x", None, who="AA", uid=1)
    futs = [line.submit(lambda jid, data, **kw: got.append(jid), f"a{i}", None, who="AA", uid=1) for i in range(4)]
    futs += [line.submit(lambda jid, data, **kw: got.append(jid), f"b{i}", None, who="BB", uid=2) for i in range(2)]
    gate.set()
    [f.result(20) for f in [first, *futs]]
    assert got == ["a0", "b0", "a1", "b1", "a2", "a3"]


# ---------------------------------------------------------------- try again
def test_failed_read_can_be_tried_again_without_the_photo(q):
    ui, c = q["ui"], q["rev"]

    def fail(*a, **k):
        raise ui.reader.ReaderError(ui.reader.CALM)

    q["scan"] = fail
    photos = set(os.listdir(ui.UP))
    jid = send(c, "retry", "qs-retry")
    j = wait(c, jid)
    assert j["state"] == "error" and j["can_retry"] is True and "uid" not in j
    assert set(os.listdir(ui.UP)) == photos, "a photo that became no card is not left where nobody sees it"
    assert q["rev2"].post(f"/api/jobs/{jid}/retry", json={}).status_code == 404, "only your own"
    ui.JOBS.clear()  # also after a restart
    assert ui.recover() == 0 and job(c, jid)["can_retry"] is True
    q["scan"] = lambda *a, **k: answer()
    assert c.post(f"/api/jobs/{jid}/retry", json={}).json()["job"] == jid
    assert wait(c, jid)["state"] == "done" and len(cards(ui, "qs-retry")) == 1 and not inbox(ui, jid)
    assert c.post(f"/api/jobs/{jid}/retry", json={}).status_code == 404
    assert c.post("/api/jobs/..%2Fx/retry", json={}).status_code == 404


def test_try_again_when_the_photo_is_a_card_by_now(q):
    ui, c = q["ui"], q["rev"]
    q["scan"] = lambda *a, **k: 1 / 0
    jid = send(c, "twice", "qs-twice")
    wait(c, jid)
    q["scan"] = lambda *a, **k: answer()
    wait(c, send(c, "twice", "qs-twice"))
    r = c.post(f"/api/jobs/{jid}/retry", json={})
    assert r.status_code == 409 and "already in this batch" in r.json()["error"] and not inbox(ui, jid)
    assert len(cards(ui, "qs-twice")) == 1


def test_try_again_when_the_photo_is_in_line_again(q):
    ui, c = q["ui"], q["rev"]
    q["scan"] = lambda *a, **k: 1 / 0
    jid = send(c, "line", "qs-line")
    wait(c, jid)
    go = threading.Event()
    q["scan"] = lambda *a, **k: go.wait(20) and answer()
    second = send(c, "line", "qs-line")
    r = c.post(f"/api/jobs/{jid}/retry", json={})
    assert r.status_code == 409 and inbox(ui, jid) == {".bin", ".failed"}, "kept: the second read may fail as well"
    go.set()
    assert wait(c, second)["state"] == "done" and len(cards(ui, "qs-line")) == 1


def test_kept_copies_go_after_a_day(q):
    ui, c = q["ui"], q["rev"]
    q["scan"] = lambda *a, **k: 1 / 0
    jid = send(c, "day", "qs-day")
    wait(c, jid)
    for n in ("c0de00000004.bin", "c0de00000004.back"):  # what a crash in the middle of an upload or a cancel leaves
        open(os.path.join(ui.INBOX, n), "w").close()
    ui.prune_inbox(time.time() + 1800)
    assert inbox(ui, jid) == {".bin", ".failed"} and inbox(ui, "c0de00000004")
    ui.prune_inbox(time.time() + 7200)
    assert inbox(ui, jid) == {".bin", ".failed"} and not inbox(ui, "c0de00000004")
    ui.prune_inbox(time.time() + 86400 + 60)
    assert not inbox(ui, jid) and job(c, jid)["can_retry"] is False
    assert not os.path.exists(os.path.join(ui.DONE, jid + ".json"))


def test_the_hourly_clean_up_looks_at_the_inbox(q, monkeypatch):
    from app import privacy

    done = []

    def sleep(s):
        raise InterruptedError

    monkeypatch.setattr(privacy, "purge", lambda: 1 / 0)  # whatever happens to the others
    monkeypatch.setattr(privacy, "prune_memory", lambda: 1 / 0)
    monkeypatch.setattr(q["ui"], "prune_inbox", lambda: done.append(1))
    monkeypatch.setattr(privacy, "time", types.SimpleNamespace(sleep=sleep))
    with pytest.raises(InterruptedError):
        privacy._retention_loop()
    assert done == [1]


def test_delete_permanently_takes_the_kept_copies_too(q):
    """The same photo failed first and became a card when it was sent again; or it came from a PDF that failed later on."""
    ui, c = q["ui"], q["rev"]
    q["scan"] = lambda *a, **k: 1 / 0
    first, other = send(c, "gone", "qs-gone"), send(c, "stays", "qs-gone")
    wait(c, first), wait(c, other)
    q["scan"] = lambda *a, **k: answer()
    card_job = send(c, "gone", "qs-gone")
    cid = wait(c, card_job)["card"]["id"]
    pdf = "c0de0000000a"
    ui._inbox_write(pdf, ".pdf", b"%PDF")
    ui._inbox_write(pdf, ".failed", json.dumps({"kind": "pdf", "children": [{"job": card_job}]}).encode())
    r = q["adm"].post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid})
    assert r.status_code == 200, r.text
    assert not inbox(ui, first) and not inbox(ui, pdf) and inbox(ui, other) == {".bin", ".failed"}
    assert not os.path.exists(os.path.join(ui.DONE, first + ".json")) and job(c, first) is None
    assert c.post(f"/api/jobs/{first}/retry", json={}).status_code == 404 and not cards(ui, "qs-gone")


def delete_for_good(q, cid):
    r = q["adm"].post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid})
    assert r.status_code == 200, r.text


def test_delete_permanently_takes_the_card_s_unfinished_upload_too(q):
    """The app was stopped between saving the card and finishing its upload; the card is deleted while the upload waits."""
    ui, c = q["ui"], q["rev"]
    jid, batch = "c0de0000000b", "qs-unfinished"
    data = photo("unfinished")
    args = dict(engine="auto", ext=".jpg", batch=batch, label=batch, fname="quill.jpg", sha="s11", who="RR")
    cid, _ = ui.ingest(data, None, ".jpg", jid=jid, meta_kw={"batch": batch, "sha256": "s11"}, who="RR")
    ui._inbox_write(jid, ".bin", data)
    ui._inbox_write(jid, ".back", photo("unfinished-back"))
    ui._save_args(jid, args)
    open(ui._inbox(jid, ".reading"), "w").close()
    go = threading.Event()
    q["scan"] = lambda *a, **k: go.wait(20) and answer("Other")
    other = send(c, "in-front", "qs-in-front")
    wait(c, other, "reading")
    assert ui.recover() == 1 and job(c, jid)["state"] == "queued"
    delete_for_good(q, cid)
    assert not inbox(ui, jid) and ui._job_known(jid), "a PDF that is split again doesn't queue this card again"
    go.set()
    assert wait(c, other)["state"] == "done"
    j = wait(c, jid)
    assert j["error"] == "This card was removed." and not j.get("file") and not cards(ui, batch) and not inbox(ui, jid)
    ui.JOBS.clear()
    assert ui.recover() == 0 and not cards(ui, batch)


@pytest.mark.parametrize("at", ["back", "ai", "end"])
def test_delete_permanently_while_the_card_s_upload_is_being_finished(q, monkeypatch, at):
    ui, c = q["ui"], q["rev"]
    here, go = threading.Event(), threading.Event()

    def hold(*a, **k):
        here.set()
        assert go.wait(20)

    def scan(*a, **k):
        if at == "back" and "key" not in k:  # the front is read under the upload's number
            hold()
        return answer()

    q["scan"] = scan
    if at == "ai":
        monkeypatch.setattr(ui, "maybe_ai_check", hold)
    enrich = ui.enrich
    if at == "end":  # the card's details are already on their way to the job list
        monkeypatch.setattr(ui, "enrich", lambda *a, **k: (enrich(*a, **k), here.is_set() or hold())[0])
    remove = ui.remove_photo  # a slow computer: a photo that is written and then removed again would be seen
    monkeypatch.setattr(ui, "remove_photo", lambda name: (go.is_set() and time.sleep(0.5), remove(name))[1])
    photos, batch = set(os.listdir(ui.UP)), "qs-del-" + at
    back = photo("its back") if at == "back" else None
    jid = ui._enqueue_one(photo(at), "quill.jpg", "auto", batch, batch, "", "RR", back, skip_ai=bool(back))["job"]
    assert here.wait(20)
    (cid,) = cards(ui, batch)
    delete_for_good(q, cid)
    go.set()
    j = wait(q["adm"], jid)
    end = time.time() + 10
    while inbox(ui, jid) and time.time() < end:
        time.sleep(0.02)
    assert j["state"] == "cancelled" and "card" not in j and not inbox(ui, jid) and not cards(ui, batch)
    assert not ui.db().execute("SELECT 1 FROM card_meta WHERE card_id=?", (cid,)).fetchone()
    h = ui.db().execute("SELECT action FROM card_history WHERE card_id=? ORDER BY id DESC", (cid,)).fetchone()
    assert h[0] == "deleted_on_request", "nothing is written about the card afterwards"
    assert set(os.listdir(ui.UP)) == photos, "the back photo is not left there either"
    assert q["adm"].post(f"/api/jobs/{jid}/retry", json={}).status_code == 404
    while not ui.JOBS[jid].get("finished") and time.time() < end:  # "cancelled" shows before the reader is done with it
        time.sleep(0.02)
    ui.JOBS.clear()
    (j,) = c.get("/api/jobs?ids=" + jid).json()["jobs"]
    assert j["state"] in ("cancelled", "error") and not j.get("file") and "card" not in j


@pytest.mark.parametrize("fails", [False, True])
def test_an_upload_that_left_the_list_while_it_was_read_does_not_break_the_list(q, monkeypatch, fails):
    """Its stored result had no number, and /api/jobs answered every request for it with an error page."""
    ui, c = q["ui"], q["rev"]
    here, go = threading.Event(), threading.Event()

    def scan(*a, **k):
        here.set()
        assert go.wait(20)
        if fails:
            raise ValueError("unreadable")
        return answer()

    q["scan"] = scan
    jid = ui._enqueue_one(photo(f"left {fails}"), "quill.jpg", "auto", "qs-left", "qs-left", "", "RR", None)["job"]
    assert here.wait(20)
    with ui.JLOCK:
        ui.JOBS.pop(jid)
    go.set()
    record, end = os.path.join(ui.DONE, jid + ".json"), time.time() + 10
    while (not os.path.exists(record) or inbox(ui, jid) - {".failed", ".bin"}) and time.time() < end:
        time.sleep(0.02)
    r = c.get("/api/jobs?ids=" + jid)
    assert r.status_code == 200, r.text
    (j,) = r.json()["jobs"]
    assert j["id"] == jid and j["state"] == ("error" if fails else "done")


def test_phone_photo_can_be_tried_again_on_the_phone(q, monkeypatch):
    """The phone doesn't keep the photo after sending, and the computer's Scan page doesn't list it."""
    from fastapi.testclient import TestClient
    from app import phone

    ui, c = q["ui"], q["rev"]
    me = c.get("/api/me").json()
    monkeypatch.setattr(phone, "start_server", lambda: "127.0.0.1")
    try:
        r = c.post("/api/phone/start", json={"batch_label": "Fair"}).json()
        base = f"http://127.0.0.1:{phone.PORT}"
        pc = TestClient(phone.phone_app, base_url=base)
        pc.get("/m?t=" + r["url"].split("t=")[1])
        h = {"Origin": base, "X-CSRF-Token": pc.cookies["gac_phone_csrf"]}

        def up(seed):
            return pc.post("/m/api/upload", files={"image": ("front.jpg", photo(seed), "image/jpeg")}, headers=h)

        q["scan"] = lambda *a, **k: 1 / 0
        mine, desk = up("ph-1").json()["job"], send(c, "ph-desk", "qs-phone")
        wait(c, mine), wait(c, desk)
        with open(ui._inbox(mine, ".failed")) as fh:
            assert json.load(fh)["uid"] == me["id"], "owned by the person, not by the initials"
        shown = pc.get("/m/api/jobs").json()["jobs"]
        assert [(j["id"], j["state"], j["can_retry"]) for j in shown] == [(mine, "error", True)]
        q["scan"] = lambda *a, **k: answer()
        assert pc.post(f"/m/api/jobs/{mine}/retry", headers={"Origin": base}).status_code == 403
        assert pc.post(f"/m/api/jobs/{desk}/retry", headers=h).status_code == 404, "only what this phone sent"
        assert (
            TestClient(phone.phone_app, base_url=base).post(f"/m/api/jobs/{mine}/retry", headers=h).status_code == 401
        )
        assert pc.post(f"/m/api/jobs/{mine}/retry", headers=h).status_code == 200
        assert wait(c, mine)["state"] == "done" and len(cards(ui, r["batch"])) == 1
        # Cancel stops a phone photo that was on its way too
        ui.CANCELLED_BATCH[(me["initials"], r["batch"])] = time.time() + 60
        assert up("ph-2").status_code == 409
    finally:
        phone.revoke_all()


# ---------------------------------------------------------------- cancel
def test_photo_of_a_cancelled_upload_is_not_kept(q):
    ui, c = q["ui"], q["rev"]
    started = threading.Event()

    def scan(*a, **k):
        started.set()
        end = time.time() + 20
        while jid not in ui.reader.CANCELLED and time.time() < end:
            time.sleep(0.01)
        raise ui.reader.ReaderError("Cancelled.")

    q["scan"] = scan
    photos = set(os.listdir(ui.UP))
    jid = "none yet"
    jid = send(c, "cancel", "qs-cancel")
    assert started.wait(20)
    r = c.post("/api/jobs/cancel", json={"ids": [jid], "batch": "qs-cancel"}).json()
    assert r["cancelled"] == 1 and r["kept"] == 0
    j = wait(c, jid)
    assert j["state"] == "cancelled" and set(os.listdir(ui.UP)) == photos and not cards(ui, "qs-cancel")
    end = time.time() + 10
    while inbox(ui, jid) and time.time() < end:
        time.sleep(0.02)
    assert not inbox(ui, jid)


def test_only_uploads_on_their_way_are_stopped_by_cancel(q):
    """It used to be everything in the next 8 seconds, also a photo the person added after pressing Cancel."""
    from app.bodylimit import BodyLimit

    ui, c = q["ui"], q["rev"]
    a = send(c, "c1", "qs-c8")
    wait(c, a)
    c.post("/api/jobs/cancel", json={"all_waiting": True, "batch": "qs-c8", "ids": []})
    ui.CANCELLED_BATCH = {k: t - 1 for k, t in ui.CANCELLED_BATCH.items()}  # a second ago
    assert wait(c, send(c, "c2", "qs-c8"))["state"] == "done"
    # a photo whose sending began before Cancel: the start of the request counts, not the moment the last byte came in
    who = c.get("/api/me").json()["initials"]
    t = ui.CANCELLED_BATCH[(who, "qs-c8")]
    assert ui._cancelled_since(who, "qs-c8", t - 30)
    assert ui._cancelled_since(who, "qs-c8", t + 0.5)  # sent alongside Cancel
    assert not ui._cancelled_since(who, "qs-c8", t + 0.501)
    seen = {}

    async def handler(scope, receive, send_):
        await receive()
        seen.update(started=scope["gac_started"], done=time.time())

    async def slow_body():
        await asyncio.sleep(0.3)
        return {"type": "http.request", "body": b"x", "more_body": False}

    import asyncio

    asyncio.run(BodyLimit(handler, 100)({"type": "http", "headers": []}, slow_body, None))
    assert seen["done"] - seen["started"] >= 0.25


def test_cancel_counts_from_the_start_of_the_upload(q, monkeypatch):
    """A photo that takes 30 s to arrive (slow Wi-Fi), with Cancel pressed 10 s ago."""
    from app import bodylimit

    ui, c = q["ui"], q["rev"]
    ui.CANCELLED_BATCH[(c.get("/api/me").json()["initials"], "qs-slow")] = time.time() - 10
    monkeypatch.setattr(bodylimit, "time", types.SimpleNamespace(time=lambda: time.time() - 30))
    r = c.post("/api/jobs", files={"image": ("a.jpg", photo("slow"), "image/jpeg")}, data={"batch": "qs-slow"})
    assert r.status_code == 409 and r.json()["cancelled"] is True and not ui.JOBS


def test_uploads_belong_to_the_person_not_to_the_initials(q):
    ui, c = q["ui"], q["rev"]
    me = c.get("/api/me").json()
    other = {"id": "c0de00000005", "state": "queued", "batch": "qs-own", "who": me["initials"], "uid": me["id"] + 1000}
    ui.JOBS[other["id"]] = other | {"created": time.time()}
    r = c.post("/api/jobs/cancel", json={"ids": [other["id"]], "all_waiting": True, "batch": "qs-own"}).json()
    assert r["cancelled"] == 0 and c.get("/api/jobs?batch=qs-own").json()["jobs"] == []
    ui.JOBS[other["id"]]["uid"] = me["id"]
    assert len(c.get("/api/jobs?batch=qs-own").json()["jobs"]) == 1
    assert c.post("/api/jobs/cancel", json={"ids": [other["id"]], "batch": "qs-own"}).json()["cancelled"] == 1


# ---------------------------------------------------------------- busy database, full disk
def test_a_busy_database_does_not_stop_the_upload_list(q, monkeypatch):
    """While another program holds the database (a backup, a virus scan: up to 30 s), a card that is being saved waits, but
    the list, new uploads and Cancel go on."""
    from app import auth

    ui, st, c = q["ui"], q["store"], q["rev"]
    monkeypatch.setattr(
        auth, "_active_request", lambda r: False
    )  # the sign-in's own "last active" write is not the topic
    go = threading.Event()
    q["scan"] = lambda *a, **k: go.wait(20) and answer()
    jid = send(c, "busy", "qs-busy")
    hold = sqlite3.connect(st.DB, timeout=30, isolation_level=None)
    hold.execute("BEGIN IMMEDIATE")
    try:
        go.set()
        end = time.time() + 20
        while not ui.JOBS[jid].get("saving") and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.3)  # it is waiting for the database now
        t = time.time()
        assert job(c, jid)["state"] == "reading"
        with ui.JLOCK:
            pass
        assert time.time() - t < 3
        r = c.post("/api/jobs/cancel", json={"ids": [jid], "batch": "", "session": ["c0de0000000e"]}).json()
        assert r["cancelled"] == 0, "it is being saved: too late to cancel, and the answer says so"
    finally:
        hold.execute("ROLLBACK")
        hold.close()
    assert wait(c, jid)["state"] == "done" and len(cards(ui, "qs-busy")) == 1


def test_a_full_disk_leaves_no_ghost_upload(q, monkeypatch):
    ui, c = q["ui"], q["rev"]
    write = ui._inbox_write

    def full(jid, ext, data):
        write(jid, ext, data[:10])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ui, "_inbox_write", full)
    r = c.post("/api/jobs", files={"image": ("a.jpg", photo("full"), "image/jpeg")}, data={"batch": "qs-full"})
    assert r.status_code == 507 and "disk may be full" in r.json()["error"]
    assert not ui.JOBS and not os.listdir(ui.INBOX)
    monkeypatch.setattr(ui, "_inbox_write", write)
    assert wait(c, send(c, "full", "qs-full"))["state"] == "done", "the same photo is not refused as a duplicate"


# ---------------------------------------------------------------- the AI line
@pytest.fixture
def ai(env, monkeypatch):
    from app import vlm

    ui, st = env["ui"], env["store"]
    d = dict(env, up=False, loading=False, ran=[])
    monkeypatch.setattr(ui, "ai_available", lambda: d["up"])
    monkeypatch.setattr(vlm, "loading", lambda *a: d["loading"])
    monkeypatch.setattr(ui, "AI_Q", queue.PriorityQueue())  # a worker of another test keeps the old one
    monkeypatch.setattr(ui, "AI_WAIT", {})
    monkeypatch.setattr(ui, "AI_DOWN", {"since": 0.0, "last": 0.0})
    monkeypatch.setattr(ui, "_ai_run", lambda cid, why: d["ran"].append(cid))
    monkeypatch.setattr(ui.reader.STOPPING, "wait", lambda s=None: False)
    with ui.db() as c:
        c.execute("UPDATE card_meta SET ai_status=NULL WHERE ai_status IN ('queued','checking','failed')")

    def card(name, **m):
        cid = st.add("t", "x", answer(name)["fields"], "x.jpg")
        ui.set_meta(cid, **m)
        return cid

    return d | {"card": card, "d": d}


def test_ai_checks_waiting_at_a_restart_are_done_once_the_model_is_loaded(ai):
    ui, d = ai["ui"], ai["d"]
    a = ai["card"]("Aia", ai_status="queued", ai_detail=json.dumps({"why": ["read"], "queued_at": 1}))
    b = ai["card"]("Aib", ai_status="checking", ai_detail=json.dumps({"why": ["requested"], "started": 1}))
    f = ai["card"](
        "Aic", ai_status="failed", ai_detail=json.dumps({"why": ["read"], "offline": True, "retrying": True})
    )
    ui._ai_recover()  # the model doesn't answer yet, and nothing says that it will
    assert {ui.meta(x)["ai_status"] for x in (a, b, f)} == {"queued"}
    assert json.loads(ui.meta(b)["ai_detail"])["manual"] is True, "a person asked for this one"
    ui._ai_worker_step()
    assert not d["ran"] and ui.AI_Q.qsize() == 3 and ui.ai_progress(a)["position"]
    d["up"] = True
    for _ in range(3):
        ui._ai_worker_step()
    assert sorted(d["ran"]) == sorted([a, b, f]) and not ui.AI_WAIT


def test_the_ai_thread_starts_with_the_cards_that_were_waiting(ai, monkeypatch):
    ui = ai["ui"]
    cid = ai["card"]("Aig", ai_status="queued", ai_detail=json.dumps({"why": ["read"], "queued_at": 1}))
    monkeypatch.setattr(ui, "_ai_worker", lambda: None)
    ui._ai_thread()
    assert cid in ui.AI_WAIT and ui.AI_Q.qsize() == 1


def test_card_scanned_while_the_model_loads_waits_for_it(ai):
    ui, d = ai["ui"], ai["d"]
    d["loading"] = True
    cid = ai["card"]("Aid")
    assert ui.maybe_ai_check(cid) == "queued"
    ui._ai_worker_step()
    ui.AI_DOWN["since"] -= ui.AI_GRACE + 1  # a slow computer: still loading
    ui._ai_worker_step()
    assert ui.meta(cid)["ai_status"] == "queued" and not d["ran"]
    d["loading"] = False  # nothing is starting it any more: the card says so, as when the AI is off
    ui._ai_worker_step()
    assert ui.meta(cid)["ai_status"] == "unavailable" and not ui.AI_WAIT
    assert ui.maybe_ai_check(ai["card"]("Aie")) == "unavailable", "no AI on this computer: as before"


def test_a_model_server_that_is_loading_is_not_a_missing_one(monkeypatch):
    import http.server
    from app import vlm

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(503)
            self.end_headers()

        def log_message(self, *a):
            pass

    s = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(vlm, "URL", f"http://127.0.0.1:{s.server_port}")
        assert vlm.loading() is True and vlm.available() is False
    finally:
        s.shutdown()
        s.server_close()
    assert vlm.loading() is False


def test_ai_check_ended_by_closing_the_app_is_done_at_the_next_start(env, monkeypatch):
    ui, st = env["ui"], env["store"]
    from app import vlm

    open(os.path.join(ui.UP, "qs-ai.jpg"), "wb").write(photo("ai"))
    cid = st.add("t", "x", answer("Aif")["fields"], "qs-ai.jpg")

    def ended(*a, **k):
        ui.reader.STOPPING.set()
        raise ConnectionResetError("Connection reset by peer")

    monkeypatch.setattr(vlm, "extract", ended)
    try:
        ui._ai_run(cid, ["read"])
    finally:
        ui.reader.STOPPING.clear()
    assert ui.meta(cid)["ai_status"] == "checking", "not 'failed': _ai_recover puts it back in line"
    ui.set_meta(cid, ai_status=None)


def test_ai_check_while_the_model_is_loading_is_tried_again(env, monkeypatch):
    ui, st = env["ui"], env["store"]
    from app import vlm

    with open(os.path.join(ui.UP, "qs-ai2.jpg"), "wb") as fh:
        fh.write(photo("ai2"))
    cid = st.add("t", "x", answer("Aih")["fields"], "qs-ai2.jpg")

    def loading(*a, **k):
        raise urllib.error.HTTPError("http://127.0.0.1:9", 503, "Loading model", None, None)

    monkeypatch.setattr(vlm, "extract", loading)
    monkeypatch.setattr(ui.threading, "Timer", lambda *a: types.SimpleNamespace(start=lambda: None))
    ui._ai_run(cid, ["read"])
    assert ui.meta(cid)["ai_status"] == "failed" and json.loads(ui.meta(cid)["ai_detail"])["retrying"] is True
    ui.set_meta(cid, ai_status=None)
    ui.AI_RETRIES.pop(cid, None)
