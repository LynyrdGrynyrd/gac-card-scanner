"""The admin audit log (card history + sign-in log in plain words). Split out of app/ui.py (audit 2026-10 P2)."""

import io, re, csv, json, datetime
from fastapi.responses import JSONResponse, Response
from . import auth, textclean
from . import ui as U


# ---------------------------------------------------------------- audit log
def _fmtv(v):
    """History values in plain words: phone dicts as 'mobile: 330-555-0101', lists joined."""
    if isinstance(v, list):
        return ", ".join(_fmtv(x) for x in v)
    if isinstance(v, dict):
        return (
            f"{v.get('type', '')}: {v.get('number', '')}".strip(": ")
            if "number" in v
            else ", ".join(f"{k}: {x}" for k, x in v.items())
        )
    return "" if v is None else str(v)


NAMES = {
    "scanned": "scanned",
    "edited": "edited",
    "exported": "exported",
    "exported_list": "put in a contacts list (not MC Trade)",
    "redownloaded": "re-downloaded in an export",
    "merged_from": "merged details from another card",
    "mc_trade_choice": "MC Trade choice",
    "back_added": "back of card added",
    "ai_checked": "double-check",
    "ai_suggestion": "AI suggestion",
    "duplicate_kept_both": "marked as a different person",
}


def _audit_text(action, frm, to, d):
    d = d or {}
    if isinstance(d, dict) and d.get("redacted"):
        if action == "decision":
            t = (
                f"{frm} → {to}"
                + (" (approved despite problems)" if d.get("override") else "")
                + (" (bulk)" if d.get("bulk") else "")
            )
        elif action == "edited":
            t = "edited " + ", ".join(U.LABEL.get(k, k) for k in d.get("fields", []))
        elif action == "merged_from" and d.get("card"):
            t = f"merged details from card #{d['card']}"
        elif action == "exported":
            t = "exported" + (f" in {d['file']}" if d.get("file") else "")
        elif action == "redownloaded":
            t = f"re-downloaded in export #{d.get('export_id')}"
        elif action == "duplicate_kept_both" and d.get("cards"):
            t = "marked as a different person from " + ", ".join(f"#{i}" for i in d["cards"])
        elif action == "undo":
            t = f"undid: {d.get('undid', '')}"
        elif action == "ai_checked" and d.get("service"):
            t = f"double-check, sent to {d['service']}"
        else:
            t = NAMES.get(action, action.replace("_", " "))
        return t + " [personal details removed on request]"
    if action == "needs_admin":  # v0.4.7 #4 (skeptic F3): the history row says why
        return "sent to an admin" + (f": {str(d.get('reason'))[:300]}" if d.get("reason") else "")
    if action == "needs_admin_cleared":
        return "Needs admin taken off" + (" (nothing left to confirm)" if d.get("why") else "")
    if action == "hard_check_override":  # round 23: field, value and reason in plain words
        return (
            f"confirmed {U.LABEL.get(d.get('field'), d.get('field') or 'a value')} “{_fmtv(d.get('value'))[:120]}” as correct"
            + (f" (reason: {d['reason']})" if d.get("reason") else " (no reason recorded)")
        )
    if action == "cross_batch_confirmed":
        cs_, kp_ = d.get("cards") or [], set(d.get("kept") or [])
        if d.get("via") == "none are the same person":
            kp_ = set(cs_)
        if cs_ and kp_:  # v0.4.3 #3 (reviewer): cards marked Different are not "may be the same person"
            op_ = [i for i in cs_ if i not in kp_]

            # v0.4.5 (reviewer: "different from 12" next to 35 ids): every number is followed by exactly the cards it counts
            def _ids(xs):
                xs = sorted(xs)
                return ", ".join(f"#{i}" for i in xs[:5]) + (f" and {len(xs) - 5} more" if len(xs) > 5 else "")

            kt = f"marked different from {len(kp_)} approved card{'s' if len(kp_) != 1 else ''} in other batches ({_ids(kp_)})"
            return ("approved although " + _ids(op_) + " may be the same person; " + kt) if op_ else "approved; " + kt
        return (
            "approved although "
            + (("#" + ", #".join(str(i) for i in d["cards"])) if d.get("cards") else "a card in another batch")
            + " may be the same person"
        )
    if action == "deleted_on_request":
        return f"card deleted on request (photo and details; {d.get('export_copies', 0)} stored export file(s)); its history is kept without personal data"
    if action == "redownloaded":
        return f"re-downloaded in export #{d.get('export_id')} ({d.get('file')})"
    if action == "decision":
        t = f"{frm} → {to}"
        if isinstance(d, dict) and d.get("override"):
            t += f' (approved despite problems: "{d["override"]}")'
        if isinstance(d, dict) and d.get("bulk"):
            c_ = ", ".join(U.LABEL.get(k, k) for k in d.get("check") or [])
            t += f" (bulk; still marked Check: {c_})" if c_ else " (bulk)"
        return t
    if action == "edited":
        return "edited " + ", ".join(
            f"{U.LABEL.get(k, k)}: “{_fmtv(v.get('from'))}” → “{_fmtv(v.get('to'))}”"
            # email and phone first: the line is cut on screen, and those say where a contact now leads
            for k, v in sorted(d.items(), key=lambda kv: kv[0] not in ("emails", "phones"))
            if isinstance(v, dict)
        )
    if action == "scanned":
        return (
            f"scanned {d.get('file', '')}"
            + (f" in batch “{d.get('batch')}”" if d.get("batch") else "")
            + (" (QR code found)" if d.get("qr") else "")
        )
    if action == "exported":
        return f"exported in {d.get('file')}"
    if action == "exported_list":
        return f"put in a contacts list ({d.get('file')}), not sent to MC Trade"  # v0.4.9 #2
    if action == "merged_from":
        add = d.get("added") or {}
        if d.get("removed_on_request"):
            return f"merged details from card #{d.get('card')} (removed again: that card was deleted on request)"
        return f"merged details from card #{d.get('card')}" + (
            " (added " + ", ".join(U.LABEL.get(k, k.replace("_", " ")) for k in add) + ")" if add else ""
        )
    if action == "merged_details_removed":
        return (
            f"removed the details that came from card #{d.get('card')}, which was deleted on request ("
            + ", ".join(U.LABEL.get(k, k.replace("_", " ")) for k in d.get("fields") or [])
            + ")"
        )
    if action == "mc_trade_choice":
        if d and isinstance(d, dict) and d.get("auto"):
            return "approved without an MC Trade choice (may already be in MC Trade)"
        if d == "undecided":
            return "took the MC Trade choice back"
        return (
            "chose: update existing MC Trade contact"
            if d == "update_existing"
            else "chose: add as new MC Trade contact"
        )
    if action == "duplicate_kept_both":
        ids = d.get("cards") if isinstance(d, dict) else None
        return (
            "marked as a different person from " + ", ".join(f"#{i}" for i in ids) + " (keep both)"
            if ids
            else "marked as a different person (keep both)"
        )
    if action == "back_to_pending":
        return f"moved back to pending ({d.get('why')}): " + "; ".join(d.get("problems") or [])
    if action == "archived":
        return "archived"
    if action == "unarchived":
        return "brought back from the archive"
    if action == "upload_cancelled":
        return (
            "stopped an upload: "
            + (f"{d['kept']} kept, " if d.get("kept") is not None else "")
            + f"{d.get('not_scanned', 0)} not scanned"
            + (f" (batch “{d.get('batch')}”)" if d.get("batch") else "")
        )
    if action == "undo":
        return f"undid: {d.get('undid')}"
    if action == "ai_checked":
        ch = d.get("changed") or {}
        by = f"; read by {d['service']}" if d.get("service") else ""  # not this computer: a cloud service
        if d.get("failed"):
            return f"double-check: sent to {d.get('service')}, no reading came back"
        if d.get("suggested"):
            return (
                "double-check: suggestions offered for "
                + ", ".join(U.LABEL.get(k, k) for k in d["suggested"])
                + f" ({d.get('seconds')} s){by}"
            )
        if ch:
            what = "changed " + ", ".join(
                f"{U.LABEL.get(k, k)} “{_fmtv(v.get('from'))}” → “{_fmtv(v.get('to'))}”" for k, v in ch.items()
            )
        else:
            what = "the AI gave no usable answer" if d.get("not_applied") == "bad_answer" else "no changes needed"
        if d.get("differs"):
            other = "it read " + ", ".join(U.LABEL.get(k, k) for k in d["differs"]) + " differently"
            what = what + "; " + other if ch else "no changes, but " + other
        return "double-check: " + what + f" ({d.get('seconds')} s){by}"
    if action == "reexport_needed":
        return U.EDITED_AFTER  # v0.4.9 #6: one wording everywhere
    if action == "ai_suggestion":
        return "AI suggestion: " + ", ".join(
            f"{U.LABEL.get(k, k)}: " + ("used the AI value" if v == "accept" else "kept the current value")
            for k, v in d.items()
        )
    if action == "back_added" and d.get("from_card"):
        return f"back photo carried over from card #{d['from_card']}"
    if action == "back_added":
        return "added the back of the card" + (
            " (filled " + ", ".join(U.LABEL.get(k, k) for k in d.get("filled", [])) + ")" if d.get("filled") else ""
        )
    if action == "photo_deleted":
        return f"photo deleted by retention policy ({d.get('after_days')} days)"
    return action.replace("_", " ")


@U.router.get("/api/admin/audit")
def audit(q: str = "", limit: int = 500, fmt: str = "json"):
    if not 0 <= limit <= 1_000_000:
        # fuzz 2026-10: 2**63 was a 500
        return JSONResponse({"error": "limit must be a number from 0 to 1000000."}, 422)
    rows = []
    want = limit
    # round 15 (manager r14 L-r14-2): WHO is always the username (initials are mapped back); the initials stay in their own column
    _ini, _u2i = {}, {}
    for u_ in auth.db().execute("SELECT username, initials FROM users"):
        _ini.setdefault(u_["initials"], []).append(u_["username"])
        _u2i[u_["username"]] = u_["initials"]

    def _w(x):
        if not x or x == "system":
            return "system"
        if x in _u2i:
            return x
        return _ini[x][0] if len(_ini.get(x) or []) == 1 else x

    if q:
        limit = 1_000_000  # manager-r9 L-r9-4: search the whole log first, then keep the newest `limit` matches
    for r in U.db().execute("SELECT * FROM card_history ORDER BY id DESC LIMIT ?", (limit,)):
        d = json.loads(r["detail"]) if r["detail"] else None
        txt = _audit_text(r["action"], r["from_status"], r["to_status"], d)
        rows.append(
            {
                "ts": r["ts"],
                "who": r["reviewer"] or "system",
                "what": U.clip(txt, 240),
                "full": txt,
                "card": r["card_id"],
                "kind": "card",
            }
        )  # v0.4.9 #10: audit lines are capped at a word
    for r in U.db().execute("SELECT * FROM auth_log ORDER BY id DESC LIMIT ?", (limit,)):
        ev = r["event"] or ""
        # round 17 (manager r16 L-1): refused rows are filed under what was refused, not 'account'
        if ev.startswith("refused export"):
            kind = "export"
        elif ev.startswith("refused"):
            if "of the MC Trade template" in ev:
                kind = "template"
            elif "of the MC Trade contacts" in ev:
                kind = "contacts"
            else:
                kind = "settings"
        elif ev.startswith("settings"):
            kind = "settings"
        elif ev.startswith(
            ("re-downloaded", "downloaded the", "dry run", "ran the MC Trade dry-run", "viewed the PREVIEW")
        ):
            kind = "export"
        elif ev.startswith(("deleted card", "Clear all test data", "confirmed as correct on card")):
            kind = "card"
        else:
            kind = "account"
        if not ev.startswith("refused export") and re.search(r"(?:^|\bon )card #\d+|^#\d+ ", ev):
            kind = "card"  # v0.4.7 #9 (mctrade-admin N5): card rows are 'card' and carry the id
        ids_ = (
            list(dict.fromkeys(int(x) for x in re.findall(r"#(\d+)", ev)))
            if kind in ("export", "card") or ev.startswith("refused export")
            else []
        )  # round 11: each card once (manager-r10)
        if kind == "account" and ev.startswith("export ("):
            kind = "export"  # v0.4.9 (mctrade-admin #8): the nothing-new row is an export row
        from_ = f" (from {r['ip']})" if r["ip"] else ""
        rows.append(
            {
                "ts": r["ts"],
                "who": r["username"],
                "what": U.clip(ev, 300) + from_,
                "full": ev + from_,
                "card": ids_[0] if ids_ else None,
                "cards": ids_,
                "kind": kind,
            }
        )
    for r in U.db().execute("SELECT * FROM exports ORDER BY id DESC LIMIT ?", (limit,)):
        _ids = json.loads(r["card_ids"] or "[]")
        rows.append(
            {
                "ts": r["ts"],
                "who": r["initials"],
                "what": f"export {r['kind']} · {r['count']} {U._s(r['count'], 'card')} · {U.FILTERS.get(r['filter'], r['filter'])} · {r['filename']}"
                + (
                    ": "
                    + ", ".join(f"#{i}" for i in _ids[:12])
                    + (f" and {len(_ids) - 12} more" if len(_ids) > 12 else "")
                    if _ids
                    else ""
                ),
                "card": _ids[0] if _ids else None,
                "cards": _ids,
                "kind": "export",
            }
        )
    for r in U.db().execute("SELECT * FROM actions WHERE undone IS NOT NULL ORDER BY id DESC LIMIT ?", (limit,)):
        rows.append(
            {"ts": r["undone"], "who": r["username"], "what": f"undo: {r['label']}", "card": None, "kind": "undo"}
        )
    rows.sort(key=lambda x: -x["ts"])
    # 2026-12: the whole line is searched and downloaded; only the screen shows it cut (an email changed together with two long
    # values was in neither)
    for r in rows:
        r["full"] = r.get("full") or r["what"]
        r["who"] = _w(r["who"])
        r["initials"] = _u2i.get(r["who"], "")
    if q:
        ql = q.lower()
        rows = [
            r
            for r in rows
            if ql
            in (
                str(r["who"])
                + " "
                + str(r.get("initials") or "")
                + " "
                + r["full"]
                + " #"
                + str(r["card"])
                + "".join(f" #{i}" for i in (r.get("cards") or []))
            ).lower()
        ]  # v0.4.9: capped lines still match every card
    rows = rows[:want]
    if fmt == "csv":
        b = io.StringIO()
        w = csv.writer(b)
        w.writerow(["time", "who", "initials", "type", "card", "what"])
        for r in rows:
            w.writerow(
                U.safe_cell(x)  # every column: not only "what" can hold text that somebody typed
                for x in (
                    U._when(r["ts"]),
                    r["who"],
                    r.get("initials") or "",
                    r["kind"],
                    " ".join(f"#{i}" for i in (r.get("cards") or ([r["card"]] if r["card"] else []))),
                    r["full"],
                )
            )
        return Response(
            textclean.mend(b.getvalue()),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="GAC-scanner-audit-{datetime.date.today()}.csv"'},
        )
    for r in rows:
        full = r.pop("full")
        if q and q.lower() not in r["what"].lower() and q.lower() in full.lower():
            r["what"] = full  # found in the part that is cut: show all of it, or the hit looks like a mistake
    return rows
