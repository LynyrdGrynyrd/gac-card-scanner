"""Loose ends from the reviews of 2026-12: small fixes that belong to no feature file."""

import gc, io, os, pathlib, shutil, subprocess, types, weakref

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ---- free memory on every system
def test_free_memory_is_read_on_this_system():
    """The check read /proc/meminfo only, so on Windows and macOS memory always counted as plenty. CI runs this on all three."""
    from app import reader, ui

    assert 0 < reader.free_mb() < 10**6
    assert ui.mem_free_mb() < 10**6


VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               5120.
Pages active:                           190000.
Pages inactive:                          64000.
Pages speculative:                        1280.
Pages throttled:                             0.
Pages wired down:                        90000.
Pages purgeable:                          3000.
"""


def test_free_memory_on_macos_counts_what_the_system_gives_back(monkeypatch):
    from app import reader

    calls = []
    out = types.SimpleNamespace(stdout=VM_STAT)
    monkeypatch.setattr(reader.os, "name", "posix")
    monkeypatch.setattr(reader.sys, "platform", "darwin")
    monkeypatch.setattr(reader.subprocess, "run", lambda cmd, **k: calls.append(cmd) or out)
    assert reader.free_mb() == (5120 + 64000 + 1280) * 16384 // 1024**2 == 1100
    assert calls == [["/usr/bin/vm_stat"]]
    out.stdout = "something else"  # a format we don't know: unknown, not an error
    assert reader.free_mb() == 0


def test_free_memory_on_windows_asks_the_system(monkeypatch):
    import ctypes
    from app import reader

    def status(ref):
        m = ref._obj
        assert m.dwLength == 64  # what MEMORYSTATUSEX measures; Windows refuses any other length
        m.ullTotalPhys, m.ullAvailPhys = 8 << 30, 3 << 30
        return 1

    k32 = types.SimpleNamespace(GlobalMemoryStatusEx=status)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=k32), raising=False)
    assert reader._free_windows() == 3072
    k32.GlobalMemoryStatusEx = lambda ref: 0  # refused: unknown
    assert reader._free_windows() == 0


def test_free_memory_unknown_never_holds_a_read_back(monkeypatch):
    from app import reader, ui

    monkeypatch.setattr(reader, "free_mb", lambda: 0)
    assert ui.mem_free_mb() == 10**6 and ui.wait_for_memory(None, max_s=0) is True


def test_a_desktop_that_is_always_short_of_memory_still_reads(monkeypatch):
    """Linux keeps waiting (the system would kill the scanner). Windows and macOS swap, and until now they never waited at
    all: there a read waits a minute at most, and the next ones go straight on for a while."""
    from app import reader, ui

    clock = [1000.0]
    slept = []
    monkeypatch.setattr(ui, "mem_free_mb", lambda: 100)
    monkeypatch.setattr(ui, "_MEM_GO", {"until": 0.0})
    monkeypatch.setattr(ui.time, "time", lambda: clock[0])
    # the wait ends at once when the scanner is stopped, so it is a wait for that signal
    monkeypatch.setattr(reader.STOPPING, "wait", lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s)))

    def waited(max_s=3600):  # an end in any case: with the minute limit broken this must fail, not run forever
        slept.clear()
        return ui.wait_for_memory(None, max_s=max_s), sum(slept)

    monkeypatch.setattr(reader, "SWAPS", False)
    assert waited() == (False, 3600)
    monkeypatch.setattr(reader, "SWAPS", True)
    assert waited() == (True, 60)
    assert waited() == (True, 0)  # the rest of the stack is not held up card by card
    clock[0] += ui.MEM_LONG_S
    assert waited() == (True, 60)


# ---- a check that fails is not a pass
def test_a_card_that_could_not_be_checked_is_shown_as_blocked(env, monkeypatch):
    """When the problem check itself raised, the queue and Review showed the card as not blocked and Approve answered 500."""
    from test_app import mk

    ui, st, rev, adm = env["ui"], env["store"], env["rev"], env["adm"]
    cid = mk(ui, st, first_name="Una", last_name="Checked", emails=["una@unchecked.example"], website="")
    ui.set_meta(cid, batch="fu-check", batch_label="FU check")
    monkeypatch.setattr(ui, "garbled_errors", lambda f: 1 / 0)
    c = rev.get(f"/api/cards/{cid}").json()
    assert c["blocked"] is True and list(c["hard"]) == ["card"] and c["overridable"] == []
    assert "Blocks approval: This card could not be checked" in " ".join(a["text"] for a in c["attention"])
    row = next(x for x in rev.get("/api/cards?status=pending&batch=fu-check").json() if x["id"] == cid)
    assert row["blocked"] is True
    v = rev.post("/api/validate", json={"fields": st.get(cid)["fields"], "card_id": cid}).json()
    assert list(v["hard"]) == ["card"]
    for who in (rev, adm):  # no reason, and no admin, gets it through
        r = who.post(f"/api/cards/{cid}", json={"status": "approved", "override_reason": "seen the card"})
        assert r.status_code == 422 and "could not be checked" in r.json()["error"], r.text
    assert st.get(cid)["status"] == "pending"
    monkeypatch.undo()
    assert rev.get(f"/api/cards/{cid}").json()["blocked"] is False


# ---- users
def test_command_line_user_list_prints_every_user(env, capsys):
    """'return 0' was inside the loop: only the first user was listed, and with no users it asked for a password."""
    from app import admin, auth

    assert admin.main(["list"]) == 0
    names = [ln.split()[0] for ln in capsys.readouterr().out.splitlines()]
    assert names == [u["username"] for u in auth.list_users()] and len(names) >= 3


def test_command_line_user_list_without_users(monkeypatch, capsys):
    from app import admin

    monkeypatch.setattr(admin.auth, "list_users", lambda: [])
    monkeypatch.setattr(admin.getpass, "getpass", lambda *a: 1 / 0)
    assert admin.main(["list"]) == 0 and capsys.readouterr().out == ""


def test_the_log_names_only_the_role_that_was_saved(env):
    """An unknown role was not saved, but the page said ok and the log said 'role set to owner'."""
    from app import auth

    adm = env["adm"]
    u = next(x for x in adm.get("/api/admin/users").json() if x["username"] == "rev2")
    log = lambda: [r[0] for r in auth.db().execute("SELECT event FROM auth_log ORDER BY rowid")]
    n = len(log())
    for bad in ("owner", None, ["admin"]):
        r = adm.post(f"/api/admin/users/{u['id']}", json={"role": bad, "password": "another-pass-123"})
        assert r.status_code == 422 and r.json()["error"] == "Role must be admin or reviewer."
    assert adm.post(f"/api/admin/users/{u['id']}", json={"display": "Somebody Else"}).status_code == 200
    assert log()[n:] == []  # nothing was saved, so nothing is logged (and the password was not reset)
    assert adm.post(f"/api/admin/users/{u['id']}", json={"role": "reviewer"}).status_code == 200
    assert log()[n:] == ["updated user rev2: role set to reviewer"]


# ---- PDF pages
def _pdf(pages=2):
    from PIL import Image

    b = io.BytesIO()
    ims = [Image.new("RGB", (700, 400), (250 - 40 * i, 240, 230)) for i in range(pages)]
    ims[0].save(b, "PDF", save_all=True, append_images=ims[1:], resolution=200)
    return b.getvalue()


def test_too_little_memory_is_not_called_a_damaged_page(monkeypatch, tmp_path):
    """pdf_pages answered 'Page 1 of this PDF is damaged' when the computer ran out of memory, so people went looking for
    another copy of a good file. The reader has its own words for it."""
    import pypdfium2 as pdfium
    from app import formats, reader

    def oom(self, **k):
        raise MemoryError

    monkeypatch.setattr(pdfium.PdfPage, "render", oom)
    for read in (lambda: list(formats.pdf_pages(_pdf())), lambda: formats.render_page(_pdf(), 0)):
        with pytest.raises(MemoryError):
            read()
    src = tmp_path / "x.pdf"
    src.write_bytes(_pdf())
    assert reader._main(["photo", str(src), "x.pdf", str(tmp_path)]) == {"error": reader.CALM}


def test_a_page_picture_is_released_before_the_next_page_is_drawn(monkeypatch):
    """The loop kept the drawn bitmap of a page, next to its RGB copy, until the next page was drawn."""
    import pypdfium2 as pdfium
    from app import formats

    alive, seen, given = [], [], []
    real = pdfium.PdfPage.render

    def render(self, **k):
        gc.collect()
        seen.append(sum(r() is not None for r in alive + given))  # pictures of earlier pages still in memory
        bm = real(self, **k)
        to_pil = bm.to_pil

        def pil():
            im = to_pil()
            alive.append(weakref.ref(im))
            return im

        bm.to_pil = pil
        return bm

    monkeypatch.setattr(pdfium.PdfPage, "render", render)
    n = 0
    for _, n, im in formats.pdf_pages(_pdf(3)):
        assert im.mode == "RGB" and im.size[0] > 100
        gc.collect()
        assert not [r for r in alive if r() is not None]  # only the RGB copy we were given is left
        given.append(weakref.ref(im))
        del im  # and pdf_pages keeps no copy of it either
    assert n == 3 and seen == [0, 0, 0]


# ---- files
def test_files_that_get_replaced_are_closed_where_they_are_opened():
    """Windows can't replace or delete a file that is still open. The template, the backups and the desktop app's
    instance.json were read or written through open(...) without 'with', which leaves the closing to chance."""
    import ast

    left = []
    for p in ("app/admin_files.py", "app/backup.py", "packaging/launcher.py"):
        tree = ast.parse((ROOT / p).read_text(encoding="utf-8"))
        ok = {id(i.context_expr) for n in ast.walk(tree) if isinstance(n, ast.With) for i in n.items}
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open" and id(n) not in ok:
                left.append(f"{p}: {ast.unparse(n)}")
    # app.log stays open for as long as the desktop app runs
    assert left == ["packaging/launcher.py: open(p, 'a', buffering=1, encoding='utf-8')"], left


# ---- undo
def test_the_undo_message_gives_the_time_that_is_set(env, monkeypatch):
    """GAC_UNDO_MINUTES changes how far Undo reaches back; the message said 'the last 2 hours' whatever was set."""
    ui, adm = env["ui"], env["adm"]
    assert ui._undo_span() == "2 hours"  # the default
    for minutes, words in ((120, "2 hours"), (180, "3 hours"), (45, "45 minutes"), (90, "90 minutes")):
        monkeypatch.setattr(ui, "UNDO_WINDOW", minutes * 60)
        r = adm.post("/api/undo", json={"batch": "no-such-batch"})
        assert r.status_code == 404
        assert r.json()["error"] == f"Nothing to undo in this batch from the last {words}."


# ---- server launcher
@pytest.mark.skipif(os.name == "nt", reason="scripts/serve.sh is the Linux/macOS launcher; Windows uses start.bat")
def test_serve_sh_uses_the_certificate_and_says_when_there_is_none(tmp_path):
    """serve.sh never looked for certs/, so a server with a certificate still answered on http without a word."""
    (tmp_path / "scripts").mkdir()
    sh = tmp_path / "scripts" / "serve.sh"
    shutil.copy(ROOT / "scripts" / "serve.sh", sh)
    fake = tmp_path / "py"
    # stands in for Python: prints what it was asked to run; under supervision it then stops the launcher
    fake.write_text('#!/bin/sh\necho "$@"\nif [ "$GAC_SUPERVISE" = 1 ]; then kill -TERM $PPID; fi\n')
    fake.chmod(0o755)

    def run(host, *args, supervise="0"):
        env = dict(os.environ, GAC_PYTHON=str(fake), GAC_HOST=host, GAC_SUPERVISE=supervise, PORT="1")
        r = subprocess.run(["bash", str(sh), *args], env=env, capture_output=True, text=True, timeout=30)
        return r.stdout, r.stderr

    ssl = "--ssl-certfile certs/cert.pem --ssl-keyfile certs/key.pem"

    out, err = run("127.0.0.1")
    assert "--host 127.0.0.1 --port 1" in out and "--ssl" not in out and not err  # this computer only: as before
    out, err = run("0.0.0.0")
    assert "--ssl" not in out and "reachable from the network" in err and "unencrypted" in err
    out, err = run("0.0.0.0", "--ssl-certfile", "/x/own.pem")
    assert out.rstrip().endswith("--ssl-certfile /x/own.pem") and "unencrypted" not in err

    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "cert.pem").touch()
    out, err = run("0.0.0.0")
    assert "--ssl" not in out and "unencrypted" in err  # half a certificate is none
    (tmp_path / "certs" / "key.pem").touch()
    for supervise in ("0", "1"):
        out, err = run("0.0.0.0", "--log-level", "info", supervise=supervise)
        assert ssl in out and out.rstrip().endswith("--log-level info"), (supervise, out)
        assert "reachable from the network" in err and "unencrypted" not in err
    out, _ = run("127.0.0.1")
    assert ssl in out  # like start.command
