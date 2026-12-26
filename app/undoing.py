"""Undo, and the kept corrections (photo + approved fields). The snapshots Undo works from are made in app/ui.py. Split out of app/ui.py (2026-12)."""

import os, re, json, time, uuid
from fastapi import Body, Request
from fastapi.responses import JSONResponse
from . import store, auth, paths
from . import ui as U

# ---------------------------------------------------------------- reviewer corrections -> labelled benchmark data
CORR = os.environ.get(
    "CORRECTIONS_DIR",
    paths.data("corrections")
    if os.environ.get("GAC_DATA_DIR")
    else os.path.join(os.path.dirname(__file__), "..", "bench", "corrections"),
)
GT_KEYS = ("first_name", "last_name", "title", "company", "department", "emails", "phones", "website", "address")


def save_correction(cid, final):
    """When a card a person edited is approved, keep (photo, approved fields) as a labelled example in bench/corrections/.
    Off with setting corrections_enabled=0. Photos here follow the same photo-retention period (see purge)."""
    if auth.get_setting("corrections_enabled") != "1":
        return
    src = U.sources(cid)
    edited = sorted(k for k, v in src.items() if str(v).startswith(("edited", "ai")))
    if not edited:
        return
    c = store.get(cid)
    img = c.get("image") or ""
    p = os.path.join(U.UP, os.path.basename(img))
    if not img or not os.path.isfile(p):
        return
    os.makedirs(U.CORR, exist_ok=True)
    name = f"card{cid}_{(U.meta(cid).get('sha256') or uuid.uuid4().hex)[:8]}{os.path.splitext(img)[1] or '.jpg'}"
    import shutil

    shutil.copyfile(p, os.path.join(U.CORR, name))
    gp = os.path.join(U.CORR, "gt.json")
    try:
        with open(gp) as fh:
            gt = json.load(fh)
    except (FileNotFoundError, ValueError):
        gt = {}
    gt = {k: v for k, v in gt.items() if not k.startswith(f"card{cid}_")}
    gt[name] = {k: final.get(k) or ([] if k in ("emails", "phones") else "") for k in U.GT_KEYS} | {
        "phones": [
            {"type": p_.get("type", "work"), "number": p_.get("number", "")} for p_ in final.get("phones") or []
        ],
        "cat": ["correction"],
        "corrected_fields": edited,
        "saved": time.time(),
    }
    with open(gp + ".tmp", "w") as fh:
        json.dump(gt, fh, indent=1)
    os.replace(gp + ".tmp", gp)


# ---------------------------------------------------------------- undo
UNDO_WINDOW = int(os.environ.get("GAC_UNDO_MINUTES", "120")) * 60  # v0.4.5 #6: Undo reaches back this far, no further


KEPT_NAMES = U.LABEL | {
    "status": "Status",
    "meta:crm_action": "MC Trade answer",
    "meta:back_image": "Back photo",
}


def _undo_span():
    """UNDO_WINDOW in words, for the message: '2 hours', '45 minutes' (undoTitle in header.js says it the same way)."""
    m = U.UNDO_WINDOW // 60
    return f"{m // 60} hours" if m >= 120 and m % 60 == 0 else f"{m} minutes"


def _undo_batches(a):
    try:
        snap = json.loads(a["snapshot"])
    except Exception:
        return set()
    return {U._batch_of(s_["card"]["id"]) for s_ in snap if s_.get("card")}


def _current_batch(user):
    """v0.4.7 #5: a reviewer's current batch = the own batch with the newest card."""
    mine = U.own_batches(user)
    if not mine:
        return None
    r = (
        U.db()
        .execute(
            f"SELECT m.batch FROM card_meta m JOIN cards c ON c.id=m.card_id WHERE m.batch IN ({','.join('?' * len(mine))}) ORDER BY c.created DESC, c.id DESC LIMIT 1",
            list(mine),
        )
        .fetchone()
    )
    return r[0] if r else None


def _admin_undo_batch(user):
    """v0.4.8 #11 (mctrade-admin F5): an admin in the All view undoes only in the batch of their newest open action."""
    r = (
        U.db()
        .execute(
            "SELECT * FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts>=? ORDER BY id DESC LIMIT 1",
            (user["id"], time.time() - U.UNDO_WINDOW),
        )
        .fetchone()
    )
    bs = U._undo_batches(r) if r else set()
    return bs if len(bs) == 1 else {None}


def _undo_since(user):
    """The oldest action Undo still reaches. v0.4.9 #10: nothing from before this sign-in (a fresh sign-in shows no stale
    "Undo Edit #…")."""
    return max(time.time() - U.UNDO_WINDOW, float(user.get("_signed_in") or 0) - 1)


def _undo_archiving(a):
    """Did action `a` only put cards away (archive) or bring them back?"""
    try:
        snap = json.loads(a["snapshot"])
    except Exception:
        return False
    flag = lambda x: bool(((x or {}).get("meta") or {}).get("archived"))
    return bool(snap) and all("after" in s_ and flag(s_) != flag(s_["after"]) for s_ in snap)


def _undo_pick(user, batch, aid=None, peek=False):
    """v0.4.5 #6 (skeptic L1: Undo reached back hours into other batches): the newest open action of this person from the
    last UNDO_WINDOW, and, when a batch is given, only one whose cards are all in that batch. Exported-since ones are closed.
    v0.4.6 #2: the button (peek) and the click use the SAME rule (window + batch), also when the click names an action id."""
    # v0.4.7 #5 (skeptic F4): no batch given (the "All" view, or a hand-made request naming an id) is NOT "any batch":
    # a reviewer gets their current batch (newest own batch) and their no-batch cards only
    allow = {batch} if batch else ({U._current_batch(user), None} if U.scoped(user) else U._admin_undo_batch(user))
    q = (
        "SELECT * FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts>=?"
        + (" AND id=?" if aid is not None else "")
        + " ORDER BY id DESC LIMIT 50"
    )
    args = (user["id"], U._undo_since(user)) + ((aid,) if aid is not None else ())
    for n, r in enumerate(U.db().execute(q, args).fetchall()):
        if allow is not None:
            bs = U._undo_batches(r)
            # "Archive all test data" spans batches, so there is no one batch to open for it: as an admin's newest action (or
            # named by its number) it is offered everywhere: its dialog promises Undo. Any other action stays in its batch.
            all_away = n == 0 and len(bs) > 1 and not U.scoped(user) and U._undo_archiving(r)
            if not (bs and bs <= allow) and not all_away:
                continue
        if U._undo_exported(r):
            if peek:
                continue  # peeking never writes; the button never promises an undo that will be refused
            with U.db() as c_:
                c_.execute("UPDATE actions SET refused=? WHERE id=?", (time.time(), r["id"]))
            if aid is not None:
                return r
            continue
        return r
    return None


@U.router.get("/api/undo")
def undo_peek(request: Request, batch: str = ""):
    r = U._undo_pick(request.state.user, batch or None, peek=True)
    if not r:
        return {}
    bs = U._undo_batches(r)
    b = next(iter(bs)) if len(bs) == 1 else None
    out = {
        "id": r["id"],
        "ts": r["ts"],
        "label": r["label"],
        "batch": b,
        "age_min": max(0, int((time.time() - r["ts"]) // 60)),
    }
    # v0.4.7 #5: the batch name for everyone (only your own actions are listed)
    out["batch_label"] = (U.metas_one(b) if b else None) or b or ""
    out["short"] = re.sub(r"\bcards? #", "#", r["label"] or "")[:40]  # v0.4.8 #11: 'Approve #935' on the button
    out["batch_short"] = (out["batch_label"] or "").split(" · ")[0].strip()[:24]
    out["window_min"] = U.UNDO_WINDOW // 60
    return out


def metas_one(batch):
    r = (
        U.db()
        .execute("SELECT batch_label FROM card_meta WHERE batch=? AND batch_label IS NOT NULL LIMIT 1", (batch,))
        .fetchone()
    )
    return r[0] if r else None


def _undo_exported(a):
    """Cards of action `a` that were exported after it (v0.4.3 #1)."""
    try:
        snap = json.loads(a["snapshot"])
    except Exception:
        return []
    return [
        s_["card"]["id"]
        for s_ in snap
        if s_.get("card")
        and U.db()
        .execute(
            "SELECT 1 FROM card_history WHERE card_id=? AND action='exported' AND ts>=? LIMIT 1",
            (s_["card"]["id"], a["ts"]),
        )
        .fetchone()
    ]


def _undo_refused(a, xp):
    """Refuse action a because cards xp were exported after it, and mark it so it is never offered again (v0.4.4 #10)."""
    with U.db() as c_:
        c_.execute("UPDATE actions SET refused=? WHERE id=?", (time.time(), a["id"]))
    return JSONResponse(
        {
            "error": f"Can't undo: card {', '.join('#' + str(i) for i in xp)} was exported after this. Edit the card instead.",
            "need": "exported",
            "cards": xp,
        },
        409,
    )


@U.router.post("/api/undo")
def undo(request: Request, body: dict = Body(default={})):
    user = request.state.user
    if not isinstance(body, dict):
        return JSONResponse({"error": "Send a JSON object."}, 422)
    # round 11 (skeptic R10-3): a given id must be a real action number; it never falls back to "latest"
    if "id" in body:
        aid = body["id"]
        try:
            aid = U.strict_id(aid, "id")  # round 13: same strict rule (2**63 used to give 500)
        except U.BadId:
            aid = None
        if aid is None:
            return JSONResponse({"error": "id must be the number of an action from your undo list."}, 422)
    batch_ = str(body.get("batch") or "") or None
    if (
        "id" not in body
        and batch_
        and U.db()
        .execute(
            "SELECT 1 FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts>=?",
            (user["id"], U._undo_since(user)),
        )
        .fetchone()
        and not U._undo_pick(user, batch_)
        and not U._undo_pick(user, None)
    ):
        # v0.4.5 #6: in this batch there is nothing to undo, but there is elsewhere. Never undo a cross-batch action by accident.
        return JSONResponse(
            {"error": "That action is in another batch. Open that batch to undo it.", "need": "wrong_batch"}, 409
        )
    if "id" in body:
        # v0.4.6 #2: a named action is checked for the batch and the 2-hour window too
        a = U._undo_pick(user, batch_, aid)
        if a is not None and U._undo_exported(a):
            with U.db() as c_:
                c_.execute("UPDATE actions SET refused=? WHERE id=?", (time.time(), a["id"]))
            return JSONResponse(
                {
                    "error": f"Can't undo: card {', '.join('#' + str(i) for i in U._undo_exported(a))} was exported after this. Edit the card instead.",
                    "need": "exported",
                    "cards": U._undo_exported(a),
                },
                409,
            )
    else:
        a = U._undo_pick(user, batch_)
    if not a:
        old_ = U.db().execute(
            "SELECT * FROM actions WHERE user_id=? AND undone IS NULL AND refused IS NULL AND ts<? ORDER BY id DESC LIMIT 50",
            (user["id"], U._undo_since(user)),
        )
        if "id" not in body and batch_ and any(U._undo_batches(r) == {batch_} for r in old_.fetchall()):
            # there is one, here, but out of reach: "in another batch" sent people looking for it elsewhere
            return JSONResponse(
                {
                    "error": f"Too old to undo: Undo works for {U._undo_span()}, and only since you signed in. Open the card to change it.",
                    "need": "too_old",
                },
                409,
            )
        return JSONResponse({"error": f"Nothing to undo in this batch from the last {U._undo_span()}."}, 404)
    if time.time() - a["ts"] > 24 * 3600:
        return JSONResponse({"error": "That action is more than a day old and can't be undone here."}, 409)
    snap = json.loads(a["snapshot"])
    # Round 9 (skeptic R9-1): undo only what THAT action changed. Each value is put back only while it still holds
    # what the action wrote; a value someone changed afterwards is kept and reported as a conflict.
    CARD_COLS = ("status", "raw_text", "reviewer", "note", "decided")
    conflicts = {}
    restored = {}
    later = {}  # {card id: who approved it after the action}
    # v0.4.3 #1 (skeptic M1): a card exported AFTER this action is in an MC Trade file already; undoing it here would make
    # the app disagree with that file silently. Refused: change it by hand (a later edit marks it for re-export).
    xp = U._undo_exported(a)
    if xp:
        return U._undo_refused(a, xp)
    with U.WRITE_LOCK, store.tx():  # the restore and the check of the restored approvals are one step
        # v0.4.12 (review F5): again under the lock: an export that marked the cards while Undo waited counts
        xp = U._undo_exported(a)
        if xp:
            return U._undo_refused(a, xp)
        # nor is it certain that the action is still there: Undo pressed twice, or its card deleted on request meanwhile
        if not U.db().execute("SELECT 1 FROM actions WHERE id=? AND undone IS NULL", (a["id"],)).fetchone():
            return JSONResponse(
                {"error": "This was undone already, or its card has been deleted.", "need": "undone"}, 409
            )
        snap = [s_ for s_ in snap if store.get(s_["card"]["id"])]  # no new rows about a card that is gone
        if any("after" not in s_ for s_ in snap):
            return JSONResponse(
                {"error": "This can't be undone safely. Edit the card instead.", "need": "legacy_action"}, 409
            )
        with U.db() as c:
            for s_ in snap:
                b_c, b_m = s_["card"], s_["meta"] or {}
                a_c, a_m = s_["after"]["card"] or {}, s_["after"]["meta"] or {}
                n_c, n_m = U._row_state(b_c["id"])
                n_c = n_c or {}
                n_m = n_m or {}
                cid_ = b_c["id"]
                conf_ = []
                done_ = []
                bf, af, nf = (json.loads(x.get("fields") or "{}") for x in (b_c, a_c, n_c))
                newf = dict(nf)
                for k in set(bf) | set(af):
                    if bf.get(k) == af.get(k):
                        continue
                    if nf.get(k) == af.get(k):
                        if k in bf:
                            newf[k] = bf[k]
                        else:
                            newf.pop(k, None)
                        done_.append(k)
                    else:
                        conf_.append(k)
                sets = {"fields": json.dumps(newf)}
                for k in CARD_COLS:
                    if b_c.get(k) == a_c.get(k):
                        continue
                    if n_c.get(k) == a_c.get(k):
                        sets[k] = b_c.get(k)
                        done_.append(k)
                    else:
                        conf_.append(k)
                c.execute(
                    "UPDATE cards SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?", list(sets.values()) + [cid_]
                )
                msets = {}
                for k in U.META_COLS:
                    if k == "card_id" or b_m.get(k) == a_m.get(k):
                        continue
                    if n_m.get(k) == a_m.get(k):
                        msets[k] = b_m.get(k)
                    else:
                        conf_.append("meta:" + k)
                if msets:
                    if not n_m:
                        c.execute("INSERT OR IGNORE INTO card_meta(card_id) VALUES(?)", (cid_,))
                    c.execute(
                        "UPDATE card_meta SET " + ",".join(f"{k}=?" for k in msets) + " WHERE card_id=?",
                        list(msets.values()) + [cid_],
                    )
                c.execute(
                    "INSERT INTO card_history(card_id,ts,reviewer,action,detail) VALUES(?,?,?,?,?)",
                    (
                        cid_,
                        time.time(),
                        user["initials"],
                        "undo",
                        json.dumps({"undid": a["label"], "restored": done_, "kept_later_changes": conf_}),
                    ),
                )
                restored[cid_] = done_
                if (
                    set(done_) & set(U.LABEL)
                    and n_c.get("status") == "approved"
                    and n_c.get("decided") != a_c.get("decided")
                ):
                    later[cid_] = n_c.get("reviewer") or "someone"
                if conf_:
                    conflicts[cid_] = conf_
            c.execute("UPDATE actions SET undone=? WHERE id=?", (time.time(), a["id"]))
        moved = [
            s["card"]["id"]
            for s in snap
            if s["card"]["status"] == "approved"
            and restored.get(s["card"]["id"])  # an undone archive gave nothing back that needs a new check
            and (store.get(s["card"]["id"]) or {}).get("status") == "approved"
            and not U._reason_covers(s["card"]["id"], store.get(s["card"]["id"])["fields"])
            and U._recheck_approved(
                s["card"]["id"],
                store.get(s["card"]["id"])["fields"],
                user["initials"],
                "undo restored an approval that no longer passes the checks",
            )
        ]
        # approved after the action, with the values Undo has just taken away: nobody approved the card as it is now
        later = {i: by for i, by in later.items() if store.get(i)["status"] == "approved"}
        for i, by in later.items():
            store.update(i, status="pending", reviewer=user["initials"], note=store.get(i).get("note"))
            U.set_meta(i, override=None)
            why_ = {"why": f"Undo changed it after {by} approved it", "problems": ["check it again"]}
            U.log(i, user["initials"], "back_to_pending", "approved", "pending", why_)
    out = {
        "undone": a["label"],
        "cards": [s["card"]["id"] for s in snap],
        "moved_to_pending": moved + list(later),
        "restored": restored,
    }
    notes = []
    if conflicts:
        out["kept_later_changes"] = conflicts
        # only what a person knows by name, not the app's bookkeeping about the card
        said = {i: [U.KEPT_NAMES[k] for k in v if k in U.KEPT_NAMES] for i, v in conflicts.items()}
        if any(said.values()):
            notes.append(
                "Some values were changed after that action, so they were kept: "
                + "; ".join(f"#{i}: {', '.join(v)}" for i, v in said.items() if v)
                + ("." if moved or later else "")
            )
    if moved:  # the page shows the notice: without it "Undone" sounded as if the card was approved again
        notes.append(
            f"{', '.join('#' + str(i) for i in moved)} no longer {'passes' if len(moved) == 1 else 'pass'} the checks and went back to pending: open and approve again."
        )
    for i, by in later.items():
        notes.append(f"#{i} was approved by {by} after that action, so it went back to pending: please check it again.")
    if notes:
        out["notice"] = " ".join(notes)
    return out
