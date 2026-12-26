"""The AI double-check: its waiting line, its worker, and what becomes of the reading. Split out of app/ui.py (2026-12)."""

import os, re, json, time, threading
from fastapi import Body, HTTPException, Request
from fastapi.responses import JSONResponse
from . import store, auth, reader
from . import ui as U

# ---------------------------------------------------------------- AI double-check (optional local vision model)
# Fast path is OCR+rules+QR. If a card looks uncertain and the local vision server (llama.cpp, VLM_URL, default
# 127.0.0.1:8090) is running, a second pass runs in the background on its own single worker and merges results
# (app/merge.py rules). It only changes cards that are still pending and not edited by a person; otherwise it is skipped.
import queue as _queue, itertools as _it

# (priority, seq, cid, why): 0 = asked for by a person, 1 = background
AI_Q: "_queue.PriorityQueue" = _queue.PriorityQueue()
AI_SEQ = _it.count()
AI_WAIT: dict = {}  # cid -> (priority, seq) while waiting

# round 15 (reviewer r14): back-of-card OCR pauses the AI queue so it is not stuck ~5 min behind
BACK_BUSY = threading.Event()
AI_TIMES: list = []  # recent run times (s), for the progress estimate
AI_RUNNING: dict = {}
AI_TURN: dict = {}  # batch -> checks queued so far (round-robin priority)
AI_RETRIES: dict = {}  # cid -> automatic retries after connection refused
# background checks waiting longer than this are skipped (AIFILL: every card is read, ~3 min each on the office laptop: a 38-card stack needs ~1 h 45 min, so 30 min skipped most of it)
AI_MAX_WAIT = int(os.environ.get("AI_MAX_WAIT", "14400"))


def _ai_worker():
    """Audit 2026-10 P0-3: one failing card (e.g. 'database is locked') must not end the thread and stop every later check."""
    while True:
        if reader.STOPPING.is_set():  # closing: the cards keep their place, the next start goes on with them
            time.sleep(1)
            continue
        try:
            U._ai_worker_step()
        except Exception as e:
            print("AI worker error (continuing):", repr(e), flush=True)
            time.sleep(1)


def _ai_worker_step():
    prio, seq, cid, why = U.AI_Q.get()
    while U.BACK_BUSY.is_set():
        time.sleep(0.25)  # yield to a person's back-of-card OCR
    if U.AI_WAIT.get(cid) != (prio, seq):
        return  # superseded (e.g. re-queued as manual)
    try:
        c = store.get(cid)
        m = U.meta(cid)
        det = json.loads(m.get("ai_detail") or "{}")
    except Exception:
        c, m, det = None, {}, {}
    manual = bool(det.get("manual"))
    if not c or c["status"] != "pending":
        why_skip = "the card was already decided"
    elif manual:
        why_skip = None
    elif m.get("exported"):
        why_skip = "the card was already exported"
    elif time.time() - (det.get("queued_at") or time.time()) > U.AI_MAX_WAIT:
        why_skip = "the AI was busy for too long"
    else:
        why_skip = None
    if not why_skip and not U._ai_ready():
        U.AI_Q.put((prio, seq, cid, why))  # same place in the line
        return
    if U.AI_WAIT.get(cid) != (prio, seq):
        return  # skipped by an admin, or asked for again, while the model was being asked
    U.AI_WAIT.pop(cid, None)
    if why_skip:
        if c:
            U.set_meta(cid, ai_status="skipped", ai_detail=json.dumps({"why": why, "note": why_skip}))
        return
    t0 = time.time()
    U.AI_RUNNING.update(cid=cid, since=t0)
    later = False
    try:
        later = U._ai_run(cid, why) == "later"
    finally:
        if not later:  # a refused request says nothing about how long a check takes
            U.AI_TIMES.append(time.time() - t0)
            del U.AI_TIMES[:-10]
        U.AI_RUNNING.clear()


# A cloud service that limits requests: the whole line waits, because the next card would be refused too.
AI_PAUSE = {"until": 0.0, "n": 0}  # n: how often in a row the service refused
AI_PAUSE_MAX, AI_PAUSE_TRIES = 600, 5  # s, and then the cards say so instead of waiting for hours


def _ai_pause_left():
    """Seconds until the cloud service is asked again; 0 when nothing waits for it (also after a switch back to the local AI)."""
    from . import cloud

    left = U.AI_PAUSE["until"] - time.time()
    try:
        return left if left > 0 and cloud.selected() else 0
    except Exception:
        return 0


def _ai_later(cid, e, why, det):
    """The service didn't take the card: back in the line, first of the cards nobody asked for by hand. False: it refused too
    often in a row, so the card gives up and says why."""
    if e.kind == "limited":
        if time.time() - U.AI_PAUSE["until"] > U.AI_PAUSE_MAX:
            U.AI_PAUSE["n"] = 0  # long ago: this is a new limit
        U.AI_PAUSE["n"] += 1
        n = U.AI_PAUSE["n"]
        if n > U.AI_PAUSE_TRIES:
            return False
        # what the service asks for, or a minute; longer each time it refuses again
        wait = max(60 if e.wait is None else e.wait, 30 * 2 ** (n - 1) if n > 1 else 0)
        U.AI_PAUSE["until"] = time.time() + min(U.AI_PAUSE_MAX, wait)
        print(f"AI check: the cloud service limits requests, waiting {min(U.AI_PAUSE_MAX, wait):.0f} s", flush=True)
    with U.WRITE_LOCK, store.tx():
        if U.meta(cid).get("ai_status") != "checking":
            return True  # decided or skipped meanwhile
        keep = {k: det[k] for k in ("manual", "retry") if k in det}
        d = {"why": why, "queued_at": det.get("queued_at") or time.time()} | keep
        U.set_meta(cid, ai_status="queued", ai_detail=json.dumps(d))
    key = (0, next(U.AI_SEQ))
    U.AI_WAIT[cid] = key
    U.AI_Q.put((*key, cid, why))
    return True


AI_GRACE = 600  # s the line waits for a model that nothing seems to be starting
AI_DOWN = {"since": 0.0, "last": 0.0}


def _ai_ready():
    """Does the model answer? While it is loading (a minute or more after every start) or being restarted, the cards keep
    their place in the line; they used to be marked 'AI not available' for good. Only when nothing is starting it for 10
    minutes do they say so."""
    if left := U._ai_pause_left():
        reader.STOPPING.wait(min(3, left))
        return False
    if U.ai_available():
        U.AI_DOWN["last"] = 0.0
        return True
    now = time.time()
    if now - U.AI_DOWN["last"] > 60:
        U.AI_DOWN["since"] = now
    U.AI_DOWN["last"] = now
    if now - U.AI_DOWN["since"] > U.AI_GRACE and not U.ai_coming():
        for cid in list(U.AI_WAIT):
            U.AI_WAIT.pop(cid, None)
            U.set_meta(cid, ai_status="unavailable")
    reader.STOPPING.wait(3)
    return False


def _ai_recover():
    """After a restart: the cards that were waiting for the AI, or being read by it, go back in line, also the ones that were
    about to be tried again. Runs before the worker takes its first card."""
    rows = U.db().execute(
        "SELECT card_id, ai_detail FROM card_meta WHERE ai_status IN ('queued','checking') "
        "OR (ai_status='failed' AND ai_detail LIKE '%\"retrying\": true%') ORDER BY card_id"
    )
    for cid, detail in rows.fetchall():
        if cid in U.AI_WAIT:
            continue  # asked for since this start
        try:
            d = json.loads(detail or "{}")
            asked = "requested" in (d.get("why") or []) or (d.get("manual") and "retry" not in d)
            U.set_meta(cid, ai_status=None)
            U.maybe_ai_check(cid, force=bool(asked), waited=True)
        except Exception as e:
            print("ai recovery error:", cid, repr(e), flush=True)


def _ai_thread():
    try:
        U._ai_recover()
    except Exception as e:
        print("ai recovery error:", repr(e), flush=True)
    U._ai_worker()


# started by start_workers() from the served app's lifespan, never on import (mctrade-r3 incident)
def ai_progress(cid):
    """Where a card is in the AI line and how long a check usually takes."""
    w = U.AI_WAIT.get(cid)
    typical = round(sum(U.AI_TIMES) / len(U.AI_TIMES)) if U.AI_TIMES else None
    ahead = sum(1 for v in list(U.AI_WAIT.values()) if v < w) if w else 0
    run_for = round(time.time() - U.AI_RUNNING["since"]) if U.AI_RUNNING.get("since") else 0
    busy = run_for > max(2 * (typical or 45), 120)  # the model is slow right now (e.g. shared with other jobs)
    t = typical or 60  # round 14: same default as the header (measured ~1 card/min on the pilot box)
    if w:
        # waiting: line ahead + the running one + itself
        eta = ahead * t + (max(5, t - run_for) if U.AI_RUNNING.get("since") else 0) + t + U._ai_pause_left()
        position = ahead + 1
    elif U.AI_RUNNING.get("cid") == cid:
        eta = max(5, t - run_for)
        position = 0
    else:
        eta = None
        position = None
    return {
        "ahead": ahead,
        "position": position,
        "typical_seconds": typical,
        "eta_seconds": round(eta) if eta is not None else None,
        "busy": busy,
        "current_running_seconds": run_for,
    }


def ai_queue():
    """Whole AI line for the header indicator: how many cards wait, and when the last one should be done."""
    typical = round(sum(U.AI_TIMES) / len(U.AI_TIMES)) if U.AI_TIMES else None
    t = typical or 45
    run_for = round(time.time() - U.AI_RUNNING["since"]) if U.AI_RUNNING.get("since") else 0

    # round 14 (coordinator r6 #4): count only cards that will really be checked (still pending, not archived; decided or
    # merged ones are skipped in a second), and with no timing history use the measured ~1 card/min, not a guess per card
    def _live(i):
        c_ = store.get(i)
        return bool(c_ and c_["status"] == "pending" and not U.meta(i).get("archived"))

    waiting = sum(1 for i in list(U.AI_WAIT) if _live(i))
    running = 1 if U.AI_RUNNING.get("since") else 0
    if typical is None:
        t = 60
    paused = U._ai_pause_left() if waiting else 0
    eta = waiting * t + (max(5, t - run_for) if running else 0) + paused
    return {
        "waiting": waiting,
        "running": running,
        "typical_seconds": typical,
        "eta_seconds": round(eta) if (waiting or running) else 0,
    } | ({"paused_seconds": max(1, round(paused))} if paused else {})


KEY_FIELDS = ("name", "company", "title", "emails", "phones")


def ai_reason(f):
    k = f.get("confidence") or {}
    if (f.get("sources") or {}).get("qr"):
        return None  # QR data is already exact
    low = [x for x in U.KEY_FIELDS if k.get(x) is not None and k[x] < 0.75] + [
        x for x in (f.get("needs_review") or []) if x in U.KEY_FIELDS
    ]
    if not (f.get("first_name") or f.get("last_name")):
        low.append("name")
    if not f.get("company"):
        low.append("company")
    ov = f.get("overall_confidence")

    # round 21 (datamanager r20): faster AI line. A field that proves itself (a valid email on the website's domain, a full
    # 10-digit phone, an address that splits into street/city/state/zip) doesn't need the slow AI look
    def _proven(x):
        try:
            if x == "emails":
                d_ = U._site_domain(str(f.get("website") or ""))
                return (
                    bool(d_)
                    and bool(f.get("emails"))
                    and all(
                        not U.email_syntax(e) and (e.lower().rsplit("@", 1)[1] == d_ or e.lower().endswith("." + d_))
                        for e in f["emails"]
                    )
                )
            if x == "phones":
                return (
                    bool(f.get("phones"))
                    and all(len(U._digits(p.get("number"))) in (10, 11) for p in f["phones"])
                    and "phones" not in U.hard_errors(f)
                )
            if x == "address":
                return U.address_validates(f.get("address")) and "address" not in U.garbled_errors(f)
        except Exception:
            return False
        return False

    low = [x for x in low if not _proven(x)]
    if low or (ov is not None and ov < 0.8):
        return sorted(set(low)) or ["overall"]
    return None


AI_OFF = "AI check is off right now. Scanning still works."
_RAW = re.compile(r"URLError|Errno|refused|Traceback|Exception|Error:|urlopen|HTTPConnection|socket", re.I)


def calm_ai_detail(d):
    """Round 20 (a): older cards may still hold a raw error ('URLError Errno 111 ...'); show the calm line instead.
    The AI's own answer stays on the server: attention() tells the page what differs."""
    if isinstance(d, dict):
        d = {k: x for k, x in d.items() if k != "read"}
    if isinstance(d, dict) and isinstance(d.get("error"), str) and U._RAW.search(d["error"]):
        d = dict(d, error=U.AI_OFF, offline=True)
    return d


def ai_available():
    try:
        from . import vlm

        return vlm.available(timeout=1.0)
    except Exception:
        return False


def ai_coming():
    """The model doesn't answer yet, but its server is there and loading it."""
    from . import cloud, vlm, ai_helper

    if cloud.selected():
        return False  # the model on this computer isn't asked
    return ai_helper.running() or vlm.loading()


def maybe_ai_check(cid, force=False, waited=False):
    """waited: the card was in the AI line before a restart, so it goes back in line whether or not the AI answers already."""
    if auth.get_setting("ai_check_enabled") != "1" and not force:
        return "off"
    c = store.get(cid)
    if not c or c["status"] != "pending" or not c.get("image"):
        return "skip"
    # AIFILL: every pending card with a photo is read in full (not only the doubted ones); QR cards are exact already
    if not force and (c["fields"].get("sources") or {}).get("qr"):
        return "not needed"
    why = ["requested"] if force else (U.ai_reason(c["fields"]) or ["read"])
    if not (waited or U.ai_available() or U.ai_coming()):
        U.set_meta(cid, ai_status="unavailable")
        return "unavailable"
    if U.meta(cid).get("ai_status") == "checking":
        return "queued"
    # round 7 (reviewer r7): automatic checks must not starve behind manual ones. Priority = the card's turn in ITS batch
    # (round-robin across people, round 13); a manual request jumps 3 turns ahead, not ahead of everything.
    # round 13 (coordinator r5 N1): the turn is counted per PERSON (whoever scanned the card), so one tester's big stack
    # can't push everyone else's cards back; inside one person's line the oldest card goes first (queue order).
    if cid in U.AI_WAIT:  # round 14 (skeptic r12): asking again never moves a waiting card back or uses up another turn
        old = U.AI_WAIT[cid]
        d_ = json.loads(U.meta(cid).get("ai_detail") or "{}")
        if force and not d_.get("manual"):  # a manual request on an automatic check: same 3 turns ahead, once
            U.AI_WAIT[cid] = (max(0, old[0] - 3), old[1])
            U.AI_Q.put((U.AI_WAIT[cid][0], old[1], cid, ["requested"]))
            U.set_meta(cid, ai_detail=json.dumps(d_ | {"manual": True}))
        return "already"
    r_ = (
        U.db()
        .execute("SELECT reviewer FROM card_history WHERE card_id=? AND action='scanned' ORDER BY id LIMIT 1", (cid,))
        .fetchone()
    )
    b = "u:" + (r_[0] if r_ and r_[0] else (U.meta(cid).get("batch") or ""))
    # a late starter joins at the current turn
    U.AI_TURN[b] = max(U.AI_TURN.get(b, 0), min((v[0] for v in list(U.AI_WAIT.values())), default=0)) + 1
    prio = max(0, U.AI_TURN[b] - (3 if force else 0))
    key = (prio, next(U.AI_SEQ))
    if cid in U.AI_WAIT and U.AI_WAIT[cid][0] <= key[0] and not force:
        return "queued"
    U.AI_WAIT[cid] = key
    U.set_meta(
        cid, ai_status="queued", ai_detail=json.dumps({"why": why, "queued_at": time.time(), "manual": bool(force)})
    )
    U.AI_Q.put((prio, key[1], cid, why))
    return "queued"


def _ai_blocker(cid, c, v0):
    """AIFILL: why may the model's reading NOT be written to the card ("" = it may; else it is only suggested)? Asked twice: before
    the re-OCR and under WRITE_LOCK. The answer is a short code, never a card value. Only the first, untouched reading applies: a person's edit or confirmation, an unsaved draft, a changed
    version, a decided/archived/exported card, or anything in the history beyond the scan (a merge from a duplicate, a back
    photo, an earlier applied reading: pipeline.scan(front photo) would silently drop those details) means suggestions."""
    m = U.meta(cid)
    f = c["fields"]
    if c["status"] != "pending":
        return "decided"
    if m.get("archived"):
        return "archived"
    if m.get("exported") or cid in U.sent_ids():
        return "exported"
    if U.card_version(c) != v0:
        return "version"
    if f.get("confirmed_ok"):
        return "confirmed"  # confirmed_ok: "This is correct" (confirm_correct) leaves no field_sources mark
    if any(str(x).startswith(("edited", "confirmed")) for x in U.sources(cid).values()):
        return "edited"
    if U.db().execute("SELECT 1 FROM drafts WHERE card_id=?", (cid,)).fetchone():
        return "draft"
    for a_, d_ in U.db().execute("SELECT action, detail FROM card_history WHERE card_id=?", (cid,)):
        if a_ == "scanned":
            continue
        try:
            applied = bool(json.loads(d_ or "null").get("applied"))
        except Exception:
            applied = True
        if a_ != "ai_checked" or applied:
            return "history"
    return ""


_nv = lambda v: (
    None if v is None or (isinstance(v, (str, list)) and not v) else v
)  # only None, "" and [] are empty (0 and False are values)
# compared as JSON text: False is not 0
_same = lambda a, b: (
    json.dumps(U._nv(a), sort_keys=True, default=str) == json.dumps(U._nv(b), sort_keys=True, default=str)
)
_AI_META = (
    "confidence",
    "overall_confidence",
    "needs_review",
    "ocr_conf",
    "fallback_reason",
    "sources",
    "email_evidence",
    "consistency",
    "consistency_notes",
    "suggestions",
    "vlm_fields",
    "auto_fixed",
    "boxes",
    "photo",
)  # what pipeline.scan computes ABOUT the values


def _ai_apply(cid, c, r, why, secs, read=None, by=None):
    """AIFILL: the card's fields become what pipeline.scan(photo, vlm_result=answer) gave (merge confidences and needs_review
    included, so fields where rules and model disagree show 'Check'). Each changed field's source is 'ai': low_fields counts
    only edited*/confirmed*, and lists every 'ai' field as Check, so a person still has to look. Caller holds WRITE_LOCK + tx and has checked _ai_blocker."""
    f = c["fields"]
    g = dict(r["fields"]) if isinstance(r, dict) and isinstance(r.get("fields"), dict) else {}
    if (
        not all(k in g for k in ("first_name", "last_name", "emails", "phones"))
        or not isinstance(g["emails"], list)
        or not isinstance(g["phones"], list)
    ):
        return False  # a re-read without the core keys is not a reading to store: suggestions instead
    if U.fields_shape_problem({k: v for k, v in g.items() if k in U.TEXT_FIELDS + ("emails", "phones", "social")}):
        return False  # the shape every written value must have
    # a line break in the AI's address is a separator, never glue ('State RdCuyahoga')
    for k in ("address", "other_address"):
        if isinstance(g.get(k), str):
            g[k] = re.sub(r"\s*[\r\n]+\s*", ", ", g[k]).strip(" ,")
    # what the first reading found out about the photo stays: the photo it saved is upright, so this one saw no turn
    photo = g.pop("photo", None) or {}
    if photo.pop("turn", None):
        g["boxes"] = {}  # a card from before photos were saved upright: read turned, but its photo stays as it is
    if f.get("photo") or photo:
        g["photo"] = f.get("photo") or photo
    changed = {
        k: {"from": f.get(k), "to": g.get(k)}
        for k in U.QR_KEYS + ("credentials", "other_address")
        if not U._same(f.get(k), g.get(k))
    }
    # the whole fields map is replaced, so every VALUE key that differs (also one outside the review form that the re-read drops)
    # is recorded with its before value in the history row; only scan metadata (confidences, flags, boxes ...) is left out
    lost = {
        k: {"from": f.get(k), "to": g.get(k)}
        for k in (f.keys() | g.keys()) - set(U._AI_META) - set(changed)
        if not U._same(f.get(k), g.get(k))
    }
    if U.payload_problems({k: v["to"] for k, v in changed.items() if v["to"]}):
        return False  # same check as every other write of a value; suggestions instead
    src = U.sources(cid)
    for k in changed:
        src[k] = "ai"
    store.update(cid, fields=g)
    U.set_meta(
        cid,
        field_sources=json.dumps(src),
        ai_status="checked",
        ai_detail=json.dumps(
            {
                "why": why,
                "diff": changed,
                "changed": list(changed),
                "applied": True,
                "seconds": secs,
                "finished": time.time(),
                "read": read or {},
            }
        ),
    )
    U.log(
        cid,
        "AI",
        "ai_checked",
        detail={"changed": changed | lost, "applied": True, "seconds": secs} | U._ai_differs(g, src, read) | (by or {}),
    )
    return True


def _ai_sent(cid, by):
    """A cloud service got the card but no reading came back: the history says so, once for each service."""
    try:
        if by and not any((h["detail"] or {}).get("service") == by["service"] for h in U.history(cid)):
            U.log(cid, "AI", "ai_checked", detail={"changed": {}, "failed": True} | by)
    except Exception as e:  # the card must still leave the state "checking"
        print(f"AI check: history of card {cid} not written: {e!r}", flush=True)


def _ai_run(cid, why):
    """Runs the vision model on the whole card (AIFILL: all fields, no hints, so one answer serves both outcomes). If the card
    is still untouched the reading is APPLIED (_ai_blocker); otherwise the differences are stored as SUGGESTIONS only: the
    reviewer accepts or keeps each value in the review screen (so typed, unsaved edits can never be overwritten)."""
    from . import vlm, merge

    by = {}  # {"service": name} when a cloud service got the card
    det = {}  # when it was put in the line, and who asked: kept if it has to go back there
    try:
        started = time.time()
        try:
            det = json.loads(U.meta(cid).get("ai_detail") or "{}")
        except ValueError:
            pass
        U.set_meta(cid, ai_status="checking", ai_detail=json.dumps({"why": why, "started": started}))
        c = store.get(cid)
        p = os.path.join(U.UP, os.path.basename(c.get("image") or ""))
        if not os.path.isfile(p):
            U.set_meta(cid, ai_status="skipped", ai_detail=json.dumps({"why": why, "note": "photo missing"}))
            return
        v0 = U.card_version(c)  # the card as the read starts: a change meanwhile turns the result into suggestions
        with open(p, "rb") as fh:
            data = fh.read()
        vlm.LAST.pop("service", None)
        try:
            v = vlm.extract(data, c["raw_text"] or "")
        finally:
            if vlm.LAST.get("service"):
                by = {"service": vlm.LAST["service"]}
        if by:
            U.AI_PAUSE["n"] = 0  # the service answers again
        read = U._ai_read(v)
        r = None
        why_not = ""  # why_not: a short code (never a card value) for a reading that was NOT applied: kept in ai_detail, the history row and the console
        if not v or not isinstance(v, dict) or v.get("_error"):  # {}: the answer had no JSON in it
            why_not = "bad_answer"
        elif blk := U._ai_blocker(cid, store.get(cid), v0):
            why_not = "touched:" + blk  # cheap pre-check: no re-OCR for a card that will only get suggestions
        else:
            try:
                # the pipeline's own merge and the steps after it (outside the lock)
                r = U.scan_limited(data, None, vlm_result=v) or None
            except Exception as e:
                if reader.STOPPING.is_set():
                    raise
                print(f"AI apply: re-read failed on card {cid}: {type(e).__name__}: {str(e)[:200]}", flush=True)
            if r is None:
                why_not = "reread_failed"
        secs = round(time.time() - started, 1)
        with U.WRITE_LOCK, store.tx():
            # cancelled meanwhile (the card was approved/rejected during the check)
            if U.meta(cid).get("ai_status") != "checking":
                U.log(
                    cid,
                    "AI",
                    "ai_checked",
                    detail={"changed": {}, "suggested": [], "seconds": secs, "cancelled": True} | by,
                )
                return
            c = store.get(cid)
            if r is not None:
                blocker = U._ai_blocker(cid, c, v0)
                if blocker:
                    why_not = "touched_during:" + blocker
                elif U._ai_apply(cid, c, r, why, secs, read, by):
                    U.AI_RETRIES.pop(cid, None)
                    return
                else:
                    why_not = "bad_value"
            if why_not:
                print(f"AI reading not applied on card {cid}: {why_not}", flush=True)
            f = c["fields"]
            g = merge.merge(f, v, c["raw_text"] or "")
            # a line break in the AI's address is a separator, never glue ('State RdCuyahoga')
            for k in ("address", "other_address"):
                if isinstance(g.get(k), str):
                    g[k] = re.sub(r"\s*[\r\n]+\s*", ", ", g[k]).strip(" ,")
            from . import consistency as _cons, plausibility as _plaus

            _cons.apply(g)
            _plaus.apply(g)  # audit 2026-10: flags describe the merged values (merge() is pure: f is untouched)
            src = U.sources(cid)
            edited = {k for k, x in src.items() if str(x).startswith("edited")}
            if "first_name" in edited or "last_name" in edited:
                edited.add("name")
            try:
                rej = json.loads(U.meta(cid).get("ai_rejected") or "{}")
            except Exception:
                rej = {}
            # round 7 (reviewer r7): a value the person already declined ("Keep current") is not offered again
            changed = {
                k: {"from": f.get(k), "to": g.get(k), "edited_by_person": k in edited}
                for k in U.QR_KEYS + ("credentials", "other_address")
                if k in g
                and g.get(k) != f.get(k)
                and json.dumps(rej.get(k), sort_keys=True) != json.dumps(g.get(k), sort_keys=True)
                and not (k in U.garbled_errors(dict(f, **{k: g.get(k)})) and k not in U.garbled_errors(f))
            }  # round 20: never offer a garbled value over a clean one
            U.set_meta(
                cid,
                ai_status="suggested" if changed else "checked",
                ai_detail=json.dumps(
                    {
                        "why": why,
                        "diff": changed,
                        "changed": [],
                        "applied": False,
                        "seconds": secs,
                        "finished": time.time(),
                        "read": read,
                    }
                    | ({"not_applied": why_not} if why_not else {})
                ),
            )
            U.log(
                cid,
                "AI",
                "ai_checked",
                detail={"changed": {}, "suggested": list(changed), "seconds": secs}
                | ({"not_applied": why_not} if why_not else {})
                | U._ai_differs(f, src, read)
                | by,
            )
    except Exception as e:
        if getattr(e, "sent", True):
            U._ai_sent(cid, by)
        if reader.STOPPING.is_set():
            return  # the app is closing (and the AI with it): still 'checking', so the next start reads this card
        kind = getattr(e, "kind", None)
        if kind in ("limited", "off") and U._ai_later(
            cid, e, why, det
        ):  # off: switched off while the card was prepared
            return "later"
        slow = isinstance(e, TimeoutError) or "timed out" in str(e).lower()
        refused = (
            "refused" in str(e).lower()
            or "urlerror" in type(e).__name__.lower()
            or "connection" in str(e).lower()
            or getattr(e, "code", None) == 503  # the server is there but still loading the model
        )
        # technical detail: console only
        print(f"AI check error on card {cid}: {type(e).__name__}: {str(e)[:200]}", flush=True)
        # round 20 (a): never show 'URLError Errno 111' on a card
        if kind == "limited":
            msg, refused = "The cloud service is limiting requests. Nothing changed. Try again later.", False
        elif slow:
            msg = "The AI was too busy to answer. Nothing changed. Try again later."
        elif refused:
            msg = U.AI_OFF
        else:
            msg = "The AI check hit a problem. Nothing changed. Scanning still works."
        n = U.AI_RETRIES.get(cid, 0)
        if refused and n < 3:  # round 7: the AI server restarting -> retry by itself, and say so
            U.AI_RETRIES[cid] = n + 1
            wait = 60 * (n + 1)
            U.set_meta(
                cid,
                ai_status="failed",
                ai_detail=json.dumps({"why": why, "error": U.AI_OFF, "offline": True, "retrying": True}),
            )

            def _again(cid=cid, why=why, n=n):
                c_ = store.get(cid)
                if c_ and c_["status"] == "pending" and U.meta(cid).get("ai_status") == "failed":
                    key = (0, next(U.AI_SEQ))
                    U.AI_WAIT[cid] = key
                    U.set_meta(
                        cid,
                        ai_status="queued",
                        ai_detail=json.dumps({"why": why, "queued_at": time.time(), "manual": True, "retry": n + 1}),
                    )
                    U.AI_Q.put((0, key[1], cid, why))

            t_ = threading.Timer(wait, _again)
            t_.daemon = True
            t_.start()
        else:
            U.set_meta(
                cid,
                ai_status="busy" if slow else "failed",
                ai_detail=json.dumps({"why": why, "error": msg, "offline": refused}),
            )
        return
    U.AI_RETRIES.pop(cid, None)


AI_MANUAL = {}  # user id -> recent manual-check times (round 13 rate limit)
AI_MANUAL_MAX, AI_MANUAL_WINDOW = 6, 600


@U.router.post("/api/cards/{cid}/ai-check")
def ai_check_now(cid: U.CardId, request: Request):
    # round 13 (skeptic r11 R11-3): only cards the person can see in the queue (exists, not archived), and a per-user limit
    if not store.get(cid):
        return JSONResponse({"error": "Card not found."}, 404)
    if auth.get_setting("ai_check_enabled") != "1":
        return JSONResponse(
            {"error": "The AI double-check is switched off (Admin → Settings → AI double-check).", "need": "ai_off"},
            409,
        )
    if U.meta(cid).get("archived"):
        return JSONResponse({"error": f"Card #{cid} is archived: it can't be AI-checked.", "need": "archived"}, 409)
    u = (getattr(request.state, "user", None) or {}).get("id")
    now = time.time()
    t_ = [x for x in U.AI_MANUAL.get(u, []) if now - x < U.AI_MANUAL_WINDOW]
    # round 14: asking again for a card already in line is never limited
    again = cid in U.AI_WAIT or U.meta(cid).get("ai_status") == "checking"
    if len(t_) >= U.AI_MANUAL_MAX and not again:
        return JSONResponse(
            {
                "error": f"You asked for {U.AI_MANUAL_MAX} AI checks in the last {U.AI_MANUAL_WINDOW // 60} minutes. Wait a few minutes; the AI checks cards one at a time.",
                "need": "rate_limited",
            },
            429,
        )
    r = U.maybe_ai_check(cid, force=True)
    if r not in ("unavailable", "skip", "already") and not again:
        t_.append(now)
    if r == "already":
        r = "queued"
    U.AI_MANUAL[u] = t_
    if r == "unavailable":
        return JSONResponse(
            {"error": "The AI double-check isn't running on this computer (vision server not started)."}, 503
        )
    if r == "skip":
        return JSONResponse({"error": "Only pending cards with a photo can be AI-checked."}, 409)
    return {"status": r} | U.ai_progress(cid)


@U.router.post("/api/cards/{cid}/ai-decide")
def ai_decide(cid: U.CardId, request: Request, body: dict = Body(...)):
    with U.WRITE_LOCK, store.tx():
        try:
            return U._ai_decide(cid, request, body)
        finally:
            U._seal()


def _ai_decide(cid, request, body):
    """body: {choices: {field: "accept"|"reject"}, version}. 'accept' puts the AI value in, 'reject' keeps/restores the earlier value.
    Goes through the normal edit path (snapshot, undo, history, re-export flag). Round 7: needs the card version; an empty or
    unknown choice list changes nothing (skeptic R7-6: all([]) used to mark a queued check as 'checked')."""
    c = store.get(cid)
    m = U.meta(cid)
    if not c:
        raise HTTPException(404, "Card not found")
    if m.get("archived"):
        return U._archived_409(cid)
    ch_ = (
        {k: v for k, v in (body.get("choices") or {}).items() if v in ("accept", "reject")}
        if isinstance(body.get("choices"), dict)
        else {}
    )
    if not ch_:
        return JSONResponse({"error": "No AI suggestion was chosen: nothing changed.", "need": "choices"}, 400)
    vp = U._version_problem(c, body.get("version"), cid)
    if vp is not None:
        return vp
    try:
        det = json.loads(m.get("ai_detail") or "{}")
    except Exception:
        det = {}
    # the AI filled this card in: there is nothing to decide, a person edits the field to change it
    if det.get("applied"):
        return JSONResponse(
            {
                "error": "The AI already filled this card in: nothing to decide. Edit a field to change it.",
                "need": "stale_suggestion",
                "fields": list(ch_),
            },
            409,
        )
    diff = det.get("diff") or {}
    fields = {}
    made = {}
    stale = []
    for k, choice in (body.get("choices") or {}).items():
        if k not in diff or choice not in ("accept", "reject"):
            continue
        # a suggestion expires once decided, once the card is decided, or once the value it was made for has changed (R6-6)
        # skeptic R8-6: already decided -> stale, like a repeated accept
        if choice == "reject" and k in (det.get("decided") or {}):
            stale.append(k)
            continue
        if (
            choice == "accept"
            and (c["status"] != "pending" or k in (det.get("decided") or {}) or c["fields"].get(k) != diff[k]["from"])
            and not (body.get("record_only") and k not in (det.get("decided") or {}) and c["status"] == "pending")
        ):
            stale.append(k)
            continue
        if (
            choice == "accept"
            and body.get("record_only")
            and c["fields"].get(k) != diff[k]["from"]
            and c["fields"].get(k) != diff[k]["to"]
        ):
            stale.append(k)
            continue  # record_only can't skip the value-changed expiry
        want = diff[k]["to"] if choice == "accept" else diff[k]["from"]
        if choice == "accept" and c["fields"].get(k) != want:
            fields[k] = want
        det.setdefault("decided", {})[k] = choice
        made[k] = choice
    if not made and not stale:  # skeptic R8-6: choices only for fields the AI made no suggestion for
        return JSONResponse(
            {
                "error": "The AI made no suggestion for that field: nothing changed.",
                "need": "stale_suggestion",
                "fields": list(ch_),
            },
            409,
        )
    bad = U.payload_problems(fields)
    if bad:
        return JSONResponse({"error": "The AI value can't be used: " + "; ".join(bad.values()), "need": "fix"}, 422)
    # record_only: the browser put the value in the form; the person saves it
    if fields and not body.get("record_only"):
        r = U._update(cid, request, {"fields": fields, "note": c.get("note")}, internal=True)
        if isinstance(r, JSONResponse):
            return r
    src = U.sources(cid)
    rv = request.state.user["initials"]
    try:
        rej = json.loads(m.get("ai_rejected") or "{}")
    except Exception:
        rej = {}
    for k, ch in made.items():
        if ch == "reject":
            if not str(src.get(k, "")).startswith("edited"):
                src[k] = "confirmed:" + rv
            rej[k] = diff[k]["to"]
    U.set_meta(cid, ai_rejected=json.dumps(rej))
    U.set_meta(cid, field_sources=json.dumps(src))
    det["resolved"] = bool(diff) and all(k in det.get("decided", {}) for k in diff)
    U.set_meta(
        cid, ai_detail=json.dumps(det), ai_status=("checked" if det["resolved"] else U.meta(cid).get("ai_status"))
    )
    U._ai_settle(cid)
    if made:
        U.log(cid, rv, "ai_suggestion", detail=made)
    if stale and not made:
        return JSONResponse(
            {
                "error": "This AI suggestion is out of date. Nothing changed. Check with AI again if needed.",
                "need": "stale_suggestion",
                "fields": stale,
            },
            409,
        )
    return U.card(cid, request.state.user) | ({"stale": stale} if stale else {})


def _ai_settle(cid, saved=False):
    """Round 9 (coordinator N5): a card no longer stays at ai_status 'suggested' once nothing is left to decide.
    A suggestion is open while it is undecided AND the field still holds the value it was made for. A person's Save
    (after 'Keep current' or editing) records every still-open suggestion as kept, and a decided card has none open."""
    m = U.meta(cid)
    if m.get("ai_status") != "suggested":
        return
    c = store.get(cid)
    if not c:
        return
    try:
        det = json.loads(m.get("ai_detail") or "{}")
    except Exception:
        return
    diff = det.get("diff") or {}
    dec = det.setdefault("decided", {})
    still = [k for k in diff if k not in dec and c["fields"].get(k) == diff[k]["from"]]
    if still and (saved or c["status"] != "pending"):
        for k in still:
            dec[k] = "kept"
        still = []
    for k in diff:
        if k not in dec and c["fields"].get(k) != diff[k]["from"]:
            dec[k] = "accepted" if c["fields"].get(k) == diff[k]["to"] else "changed"
    if not still:
        det["resolved"] = True
        U.set_meta(cid, ai_status="checked", ai_detail=json.dumps(det))
