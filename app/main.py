import os, contextlib, logging, threading, time
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import JSONResponse, FileResponse, Response
from . import store
from fastapi.staticfiles import StaticFiles
from .jsonio import SafeJSON as _SafeJSON
from . import ui as _ui, auth as _auth, phone as _phone, updates as _updates, reader as _reader
from . import restore as _restore


def _log_no_query(rec):
    """uvicorn's access log has the whole address of each request, and a search in it is a person's name: the log gets the
    path only. Here and not as an option of the start command, so that every way to start the app has it."""
    if isinstance(rec.args, tuple) and len(rec.args) == 5:  # client, method, address, HTTP version, status
        rec.args = (*rec.args[:2], str(rec.args[2]).partition("?")[0], *rec.args[3:])
    return True


@contextlib.asynccontextmanager
async def _lifespan(_app):
    # Everything with side effects runs here, when uvicorn SERVES the app, never on import (round 6; audit 2026-10 P2: the
    # AI-helper autostart and the public demo's wipe + re-seed used to run at import too, e.g. in any script importing app.main)
    # First, before anything opens the database: a restore that a crash or power cut interrupted is finished
    if r := _restore.finish_interrupted(paths.DATA):
        print("!! " + r["message"], flush=True)
    logging.getLogger("uvicorn.access").addFilter(_log_no_query)  # added once, also if serving restarts
    _reader.STOPPING.clear()  # serving (again): set by the last shutdown if this process served before
    _startup_checks()
    store.db()  # upgraded before anything uses it; a database from a newer version ends the start here
    if _demo.enabled():
        _demo.start()  # before the AI helper: when it refuses the folder, nothing is left running
    else:
        _demo.switch_off_login()
    _ai_banner()
    _aih.autostart()
    _ui.na_sweep()  # v0.4.8 #6: old 'Needs admin' flags with nothing left to confirm come off
    if not _ui.start_workers():
        _ui.workers_when_free()
    paths.keep_private()
    _updates.check_in_background()
    if not any(t.name == "mem-watch" for t in threading.enumerate()):  # once per process, also if serving restarts
        threading.Thread(target=_mem_watch, daemon=True, name="mem-watch").start()
    yield
    _ui.stop_reading()  # uvicorn ends the process right after this, so what is being read goes back in line here
    try:
        _phone.stop_server()  # shutdown: close the phone LAN listener if one is open
    except Exception:
        pass


# no public API explorer
app = FastAPI(
    title="GAC Card Scanner (pilot)",
    lifespan=_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    default_response_class=_SafeJSON,
)
_HELP_PDFS = {
    "Reviewer": "GAC-Card-Scanner-Reviewer-Guide.pdf",
    "Admin": "GAC-Card-Scanner-Admin-Guide.pdf",
    "Help": "GAC-Card-Scanner-Reviewer-Guide.pdf",
}  # v0.2.1: the combined guide was split; its old link opens the reviewer guide


# round 8 (newcomer r8): the printable guides open in the browser (inline), they are not forced to download
@app.get("/static/ui/GAC-Card-Scanner-{which}-Guide.pdf", include_in_schema=False)
def help_pdf(which: str):
    n = _HELP_PDFS.get(which)
    if not n:
        return Response(status_code=404)
    p = os.path.join(os.path.dirname(__file__), "static", "ui", n)
    return FileResponse(
        p,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{n}"', "Cache-Control": "no-cache"},
    )


app.mount("/static", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")), name="static")
app.add_exception_handler(_ui.BadId, lambda request, e: _ui.bad_id_response(e))  # round 13: strict card ids -> 422
app.include_router(_auth.router)
from . import ai_helper as _aih

app.include_router(_aih.router)
app.include_router(_phone.router)
app.include_router(_updates.router)
app.include_router(_ui.router)  # also answers the retired legacy URLs (redirect or 410)
app.middleware("http")(_auth.middleware)  # sign-in required everywhere except /login, /setup, /static, /health
from .bodylimit import BodyLimit as _BodyLimit


def _body_limit():  # the public demo's smaller per-photo cap counts real bytes too (plus form overhead)
    return min(_auth.MAX_BODY, _demo.max_bytes() + 64 * 1024) if _demo.enabled() else _auth.MAX_BODY


# added last = runs first, before any body is read
app.add_middleware(_BodyLimit, limit=_body_limit, headers=_auth.SEC_HEADERS)
from . import paths

UP = paths.data("uploads")
os.makedirs(UP, exist_ok=True)


def _ingest(data: bytes, engine: str, ext=".jpg"):
    # The card gets no batch: a script says neither who scanned it nor at which event. Admins find it in the review queue
    # under "Earlier cards (no batch)"; reviewers don't see it.
    # Audit 2026-10 P2: the same ingest as the /ui upload queue (ui.ingest -> ui.scan_limited: QR/vCard + OCR + rules, the
    # vision model NOT run here), so a card added through /api/scan also gets its photo hash, file name and history row
    # (the duplicate-photo check used to miss these cards).
    import hashlib

    return _ui.ingest(
        data,
        None if engine in (None, "", "tesseract", "auto", "standard", "hybrid") else engine,
        ext,
        meta_kw={"sha256": hashlib.sha256(data).hexdigest(), "filename": "api-scan" + ext},
        who="API",
        detail={"file": "api-scan" + ext, "via": "/api/scan"},
    )[0]


@app.post("/api/scan")
async def api_scan(image: UploadFile = File(...), engine: str = Form("tesseract")):
    from starlette.concurrency import run_in_threadpool  # keep the event loop free while OCR runs

    data = await image.read()
    if not data or len(data) > _ui.MAX_BYTES:
        return JSONResponse({"error": "File is empty or larger than 25 MB."}, 422)
    from . import formats

    try:
        data = await run_in_threadpool(formats.normalize_photo, data)
    except formats.FormatError as e:
        return JSONResponse({"error": str(e)}, 422)
    problem = await run_in_threadpool(_ui._check_image, data)
    if problem:
        return JSONResponse({"error": problem}, 422)
    cid = await run_in_threadpool(_ingest, data, engine)
    return await run_in_threadpool(store.get, cid)


# The old server-rendered pages (/card/{id} form, /queue, /export.*, /sync/dry-run) were retired in round 4:
# every approval now goes through /api/cards/{id} (one validator). app/ui.py answers the old URLs with a redirect or 410.
_AI = {"t": 0, "up": False}


def _ai_up():
    """Round 20 (a): a cached 'online' is kept for 5 s only, and 'offline' is never cached, so /health says offline as soon
    as nothing answers on VLM_URL (it said online for up to 30 s after the AI stopped)."""
    if not (_AI["up"] and time.time() - _AI["t"] < 5):
        _AI.update(t=time.time(), up=_ui.ai_available())
    return _AI["up"]


_STARTED = time.time()


def _rss_mb():  # whole MB, None if unknown; reader reads it on Linux, Windows and macOS (a /proc-only copy left the guard off on the desktop apps)
    return int(_reader._rss_mb(os.getpid())) or None


def _mem_watch():
    """v0.4.5 #1 guard: if the process grows past GAC_MAX_RSS_MB (default 1500), drop the look-alike caches, hand memory
    back to the system and log it, so a future leak shows up in the log instead of an OOM kill."""
    lim = int(os.getenv("GAC_MAX_RSS_MB", "1500"))
    while True:
        time.sleep(30)
        r = _rss_mb()
        if r and r > lim:
            try:
                _ui.drop_caches()
            except Exception:
                pass
            print(f"!! memory {r} MB is over {lim} MB: caches dropped (now {_rss_mb()} MB)", flush=True)


@app.get("/health")
def health():
    up = _ai_up()
    # v0.4.6 #8 (part-timer: two commits): ONE commit, the public release's when this folder came from one
    bi = dict(_updates.build_info())
    cm = bi.pop("public_commit", None) or _updates.current_commit()
    h = {
        "ok": True,
        "version": _updates.current_version(),
        "commit": cm,
        **bi,
        "ai_checker": "online" if up else "offline",
        "uptime_s": int(time.time() - _STARTED),
        "rss_mb": _rss_mb(),
    }
    if not up:
        h["ai_note"] = "AI check is off right now. Scanning still works."
        h["ai_hint"] = (
            "Start it from Admin > Settings > AI helper (desktop app) or start-ai-checker.command "
            f"(VLM_URL {os.getenv('VLM_URL', 'http://127.0.0.1:8090')})."
        )
    return h


def _startup_checks():
    """Warn loudly at startup (console) if a required dependency is missing, so two installs can't silently differ.
    GAC_STRICT_DEPS=1 turns the warning into a startup failure."""
    from . import parser

    if parser.NAME_LEXICON_ERROR:
        msg = (
            "WARNING: gender_guesser missing ("
            + parser.NAME_LEXICON_ERROR
            + "). Run: pip install -r requirements.lock.txt"
        )
        print("\n" + "!" * 78 + "\n" + msg + "\n" + "!" * 78 + "\n", flush=True)
        if os.environ.get("GAC_STRICT_DEPS") == "1":
            raise RuntimeError(msg)


def _ai_banner():
    """Say at startup whether the optional AI double-check is reachable, so a missing checker is noticed at once."""

    def run():
        from . import cloud

        up = _ai_up()
        url = cloud.service() or os.getenv("VLM_URL", "http://127.0.0.1:8090")
        line = (
            f"AI checker online at {url}"
            if up
            else f"AI checker OFFLINE (nothing answers at {url}). Scanning works; the AI double-check is off until start-ai-checker.command runs."
        )
        print("\n" + "=" * 78 + "\n" + line + "\n" + "=" * 78 + "\n", flush=True)

    threading.Thread(target=run, daemon=True).start()


from . import demo as _demo


@app.get("/api/demo")
def demo_info():
    """Public: lets a page/script know whether this is the public demo (no secrets beyond the published demo login)."""
    if not _demo.enabled():
        return {"demo": False}
    return {
        "demo": True,
        "banner": _demo.BANNER_TEXT,
        "wipe_hours": _demo.wipe_hours(),
        "max_cards": _demo.max_cards(),
        "max_mb": _demo.max_bytes() // (1024 * 1024),
    }
