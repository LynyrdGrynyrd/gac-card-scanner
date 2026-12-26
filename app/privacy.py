"""Permanent delete on request, its tombstones, photo/export retention and the memory clean-up. Split out of app/ui.py (audit 2026-10 P2)."""

import os, re, csv, json, time, sqlite3, itertools
from fastapi import Body, HTTPException, Request
from fastapi.responses import JSONResponse
from . import store, auth, textclean
from . import ui as U


@U.router.post("/api/admin/cards/{cid}/delete")
def hard_delete(cid: U.CardId, request: Request, body: dict = Body(default={})):
    """Removal request: delete the card, its photo, metadata, history and any undo snapshots holding its data.
    Exported files already downloaded are outside the app; stored export copies containing it are deleted too."""
    if body.get("confirm") is True or body.get("confirm") != cid:  # True == 1
        return JSONResponse({"error": 'Confirm by sending {"confirm": <card id>}.'}, 422)
    # audit 2026-10 P0-5: under WRITE_LOCK (a save that already passed its version check can't write merged values back),
    # database first and in ONE transaction together with its audit rows, files after the commit, VACUUM last and optional
    with U.WRITE_LOCK:
        return _hard_delete(cid, request.state.user)


TOMBSTONES = os.path.join(U.DATA, "deleted_cards.json")


def _tombstones():
    try:
        with open(TOMBSTONES) as fh:
            return {int(k): v for k, v in json.load(fh).items()}
    except (FileNotFoundError, ValueError):
        return {}


def _in_backups(x, created):
    """What the scanner's own backups still hold of a card that is being deleted. They are left alone: they run out
    (backup.prune), and restoring one deletes the card again (apply_tombstones). -> (how many, sentences for the person)"""
    from . import backup, restore

    folder, made = backup.backup_dir(), []
    try:
        made = [
            t for t in map(backup.made_at, backup.listing()) if t > created - 60
        ]  # (dated just before the copy starts)
        missing = not os.path.isdir(folder) and (backup._saved().get("last_ok") or 0) > created
    except OSError:
        missing = True
    text = ""
    if missing:
        text = f"The backup folder {folder} can't be opened now: the backups in it still hold these details."
    elif made:
        text = (
            f"{U.plural(len(made), 'backup')} from before still {'holds' if len(made) == 1 else 'hold'} these details"
        )
        runs = os.environ.get("GAC_BACKUP", "1") == "1" and backup.KEEP > 0
        if runs and x.execute("SELECT 1 FROM cards LIMIT 1").fetchone():
            day = time.strftime("%Y-%m-%d", time.localtime(max(made) + backup.KEEP_S))
            text += f", the last one until the first new backup after {day}."
        else:  # no new backups, or none with cards: then the newest one with cards stays
            text += (
                f". The scanner does not delete {'it' if len(made) == 1 else 'them'} by itself: do that in {folder}."
            )
    if restore.safety_copies(U.DATA):
        text += " The data kept from before a restore can hold them too: Admin > Settings says where it is."
    return len(made), text.strip()


def _add_tombstone(cid, created=None):
    """Audit 2026-10 P1 (F07): remember every card deleted on request, so restoring an older backup can't bring it back
    (backup.restore keeps this file; apply_tombstones() deletes such cards again at the next start)."""
    t = _tombstones()
    t[cid] = {"deleted": time.time(), "created": created}
    tmp = TOMBSTONES + ".tmp"
    with open(tmp, "w") as fh:
        json.dump({str(k): v for k, v in t.items()}, fh)
    os.replace(tmp, TOMBSTONES)


def apply_tombstones():
    # the card's scan time must match too, so a tombstone can never hit a different card that got the same number
    gone = [
        cid
        for cid, v in _tombstones().items()
        if (c := store.get(cid)) and (not isinstance(v, dict) or v.get("created") in (None, c["created"]))
    ]
    for cid in gone:
        with U.WRITE_LOCK:
            _hard_delete(cid, {"initials": "SYS", "username": "restore"})
    if gone:
        auth.alog(
            "restore",
            f"deleted {len(gone)} card(s) again that had been deleted on request before the restored backup was made: "
            + ", ".join(f"#{i}" for i in gone),
        )
    return gone


# ---------------------------------------------------------------- files that have to go
def _remove_listed():
    """Delete the files that removal requests put on the list (files_to_delete). One that is in use stays on it for the next
    time (at the start and every hour, see purge). -> what is still there"""
    folders = {"uploads": U.UP, "thumbs": U.THUMBS, "exports": U.EXP, "db": os.path.dirname(store.DB)}
    left = set()
    for (path,) in U.db().execute("SELECT path FROM files_to_delete").fetchall():
        folder, name = path.split("/", 1)
        try:
            if folder == "examples":
                _drop_examples(int(name))
            else:
                os.remove(os.path.join(folders[folder], name))
        except FileNotFoundError:
            pass
        except OSError as e:
            print("a file of a deleted card can't be removed yet:", e, flush=True)
            left.add(path)
            continue
        with U.db() as x:
            x.execute("DELETE FROM files_to_delete WHERE path=?", (path,))
    return left


def _drop_examples(cid):
    """The test examples made from card cid (save_correction): the photo and the typed details."""
    own = f"card{cid}_"
    with U.WRITE_LOCK:
        try:
            _keep_examples(lambda name: not name.startswith(own))
        except ValueError:  # damaged: nobody can use it any more, and the person's details may be in it
            _write_examples({})
    for fn in os.listdir(U.CORR) if os.path.isdir(U.CORR) else ():
        if fn.startswith(own):
            os.remove(os.path.join(U.CORR, fn))


def _keep_examples(keep):
    with U.WRITE_LOCK:  # save_correction writes the same file
        try:
            with open(os.path.join(U.CORR, "gt.json")) as fh:
                gt = json.load(fh)
        except FileNotFoundError:
            return
        if not isinstance(gt, dict):
            raise ValueError("not a list of test examples")
        new = {k: v for k, v in gt.items() if keep(k)}
        if new != gt:
            _write_examples(new)


def _write_examples(gt):
    p = os.path.join(U.CORR, "gt.json")
    with open(p + ".tmp", "w") as fh:
        json.dump(gt, fh, indent=1)
    os.replace(p + ".tmp", p)


def _empty_log():
    """Until SQLite has written its side file (cards.db-wal) back, deleted text can still be read in both files. Best effort:
    while somebody reads the database it can't be done, and the hourly clean-up tries again."""
    c = store.connect()
    try:
        c.execute("PRAGMA busy_timeout=2000")  # the delete holds the write lock: don't wait the usual 30 seconds
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    except sqlite3.Error as e:
        print("the database's side file is emptied later:", e, flush=True)
    finally:
        c.close()


def _hard_delete(cid, user):
    from . import exporting

    c = store.get(cid)
    if not c:
        raise HTTPException(404, "Card not found")
    m = U.meta(cid)
    # what has to go from the disk; the copy an upgrade of the database made holds the card too
    files = ["db/" + os.path.basename(store.DB) + store.COPY, f"examples/{cid}"]
    removed_exports = 0
    removed_merged = 0
    with store.tx() as x:  # tx(): the helpers used for the cards it was merged into write in this transaction too
        x.execute("PRAGMA secure_delete=ON")  # overwrite freed pages so the text can't be recovered from the file
        x.execute("DELETE FROM cards WHERE id=?", (cid,))
        x.execute("DELETE FROM card_meta WHERE card_id=?", (cid,))
        own = x.execute("SELECT id, action, detail FROM card_history WHERE card_id=?", (cid,)).fetchall()
        gave, photos, with_back = _traces(x, cid)
        photos |= {_detail(h).get(k) for h in own if h["action"] == "back_added" for k in ("file", "replaced")}
        earlier = exporting.keys_of(_as_exported(c, map(_detail, own)))
        # Audit rows are KEPT for accountability (who scanned/edited/approved/exported it and when); only the personal
        # data inside them is removed. Statuses, reviewer initials, time and card number stay (PRIVACY-NOTE.md).
        for h in own:
            x.execute(
                "UPDATE card_history SET detail=? WHERE id=?", (json.dumps(_redact(h["action"], h["detail"])), h["id"])
            )
        # cards that received this card's details, also through another card (A into B, B into C) -> (since, values)
        targets = {tid: (g[0]["ts"], [v for e in g for v in _vals(e["all"]) + _quoted(e)]) for tid, g in gave.items()}
        before = {t: store.get(t) for t, g in gave.items() if t in with_back or any(e["added"] for e in g)}
        before = {t: o for t, o in before.items() if o}  # not one that is deleted itself
        for tid in before:
            for e in gave[tid]:
                removed_merged += _unmerge(x, tid, e["added"], cid, e["replaced"])
            note = store.get(tid)["note"] or ""  # a later merge can have put this card's details in the note too
            x.execute("UPDATE cards SET note=? WHERE id=?", (_clean_note(note, cid, _passed_on(gave[tid])), tid))
        for tid in with_back:
            photos.add(U.meta(tid).get("back_image"))
            U.set_meta(tid, back_image=None)
        photos |= {c.get("image"), m.get("back_image")}
        # not one that another card shows: after the Undo of a merge the history here still names that card's own photo
        photos -= {r[0] for r in x.execute("SELECT image FROM cards UNION SELECT back_image FROM card_meta")}
        for ph in {os.path.basename(n) for n in photos if n}:
            files += [f"uploads/{ph}"] + [f"thumbs/{ph}.{w}.webp" for w in U.THUMB_SIZES]
        files += [f"examples/{tid}" for tid in targets]  # its test example has the merged details in it
        for tid in targets:  # a stored AI suggestion of a target can quote merged values: drop it
            x.execute("UPDATE card_meta SET ai_detail=NULL WHERE card_id=? AND ai_detail IS NOT NULL", (tid,))
        # the merge target's LATER history rows (edits, back-to-pending problems) can quote the merged values: blank them
        for tid, (since, vals) in targets.items():
            quoted = [json.dumps(v)[1:-1] for v in sorted(set(vals), key=len, reverse=True) if len(v) >= 3]
            texts = [
                ("card_history", "detail", "id", h["id"], h["detail"])
                for h in x.execute(
                    "SELECT id, detail FROM card_history WHERE card_id=? AND ts>=? AND action IN "
                    "('edited','back_to_pending','decision','ai_checked','hard_check_override','needs_admin')",
                    (tid, since),
                )
            ] + [("card_meta", k, "card_id", tid, U.meta(tid).get(k)) for k in ("override", "needs_admin")]
            for table, col, key, i, old in texts:
                new = old or ""
                for v in quoted:
                    new = new.replace(v, "[removed on request]")
                if new != (old or ""):
                    x.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?", (new, i))
            for d in x.execute("SELECT user_id, vals FROM drafts WHERE card_id=?", (tid,)).fetchall():
                if any(v in d["vals"] for v in quoted):  # typing nobody saved, on a card that has just changed
                    x.execute("DELETE FROM drafts WHERE user_id=? AND card_id=?", (d["user_id"], tid))
        # undo snapshots: of this card, and of any card its details were merged into (they hold copies of those details)
        for a in x.execute("SELECT id, snapshot FROM actions").fetchall():
            if any(sn["card"]["id"] == cid or sn["card"]["id"] in targets for sn in json.loads(a["snapshot"] or "[]")):
                x.execute("DELETE FROM actions WHERE id=?", (a["id"],))
        for e in x.execute(
            "SELECT id, ts, stored, card_ids, listed_ids FROM exports WHERE stored IS NOT NULL"
        ).fetchall():
            # v0.4.12 (review F1): left-out cards too
            ids_ = json.loads(e["card_ids"] or "[]") + json.loads(e["listed_ids"] or "[]")
            if e["listed_ids"] is None and _listed_in_csv(e["stored"], cid):
                ids_.append(cid)  # exports made before listed_ids
            # also exports of a merge target made after the merge
            if cid in ids_ or any(t in ids_ and e["ts"] >= targets[t][0] for t in targets):
                files += ["exports/" + n for n in (e["stored"], *(f"{e['stored']}.{k}" for k in U.COMPANION))]
                x.execute("UPDATE exports SET stored=NULL WHERE id=?", (e["id"],))
                removed_exports += 1
        # v0.4.12 (review F2): the person's match keys (email, name|company) in the MC Trade export records, and drafts of the card.
        # A key another card of the same export also has stays (it is that person's too).
        # 2026-12: also the keys from before a correction, and those of a card that had this one's details
        mine, theirs = exporting.keys_of([c]), {tid: exporting.keys_of([o]) for tid, o in before.items()}
        for e in x.execute("SELECT id, card_ids, people FROM exports WHERE people IS NOT NULL").fetchall():
            ppl, ids_ = json.loads(e["people"] or "[]"), json.loads(e["card_ids"] or "[]")
            has = [mine] + [earlier] * (cid in ids_) + [f for tid, f in theirs.items() if tid in ids_]
            out = [k for k in ppl if any(f(k) for f in has)]
            if not out:
                continue
            others = exporting.keys_of([o for o in (store.get(i) for i in ids_ if i != cid) if o])
            x.execute(
                "UPDATE exports SET people=? WHERE id=?",
                (json.dumps([k for k in ppl if k not in out or others(k)]), e["id"]),
            )
        x.execute("DELETE FROM drafts WHERE card_id=?", (cid,))
        backups, held = _in_backups(x, c["created"])
        merged_into, moved = _tell_kept_cards(cid, before, with_back, user["initials"])
        # with the delete itself: a file that is in use now, or a crash after this, is caught up on by the clean-up
        x.executemany("INSERT OR IGNORE INTO files_to_delete(path, ts) VALUES(?,?)", [(f, time.time()) for f in files])
        # the audit rows are part of the same transaction: no delete without its record, no record without the delete
        x.execute(
            "INSERT INTO card_history(card_id,ts,reviewer,action,from_status,to_status,detail) VALUES(?,?,?,?,?,?,?)",
            (
                cid,
                time.time(),
                user["initials"],
                "deleted_on_request",
                None,
                None,
                json.dumps({"export_copies": removed_exports, "merged_removed": removed_merged}),
            ),
        )
        x.execute(
            "INSERT INTO auth_log(ts,username,event,ip) VALUES(?,?,?,?)",
            (
                time.time(),
                user["username"],
                f"deleted card #{cid} on request (photo, details; history kept without personal data; {removed_exports} stored export file(s))"
                + (f". {held}" if held else ""),
                None,
            ),
        )
    if m.get("job_id"):
        U.drop_upload(m["job_id"])
    try:
        _add_tombstone(cid, c.get("created"))
    except OSError as e:  # being read, e.g. by a backup: a restore finds the request in the history too
        print("list of deleted cards not saved:", e, flush=True)
    exporting.forget_people()
    left = len(_remove_listed() & set(files))
    if left:
        auth.alog(
            user["username"],
            f"deleted card #{cid}: {left} file(s) could not be removed yet (in use); the scanner tries again every hour",
        )
    x0 = U.db()
    try:
        x0.execute("VACUUM")  # compacts the file so freed pages are gone; best-effort (the delete is already committed)
    except sqlite3.OperationalError as e:
        print("VACUUM after delete skipped:", e, flush=True)
    finally:
        x0.close()
    _empty_log()
    U.drop_failed(m.get("sha256"), m.get("job_id"))
    for fn in os.listdir(U.DONE):  # job records (they hold the original file name)
        p_ = os.path.join(U.DONE, fn)
        try:
            with open(p_) as fh:
                jd = json.load(fh)
            if jd.get("card_id") == cid:
                os.remove(p_)
        except Exception:
            pass
    with U.JLOCK:
        for jid in [
            k
            for k, j in U.JOBS.items()
            if cid in (j.get("card_id"), (j.get("card") or {}).get("id")) and k != m.get("job_id")
        ]:
            U.JOBS.pop(jid, None)
    U.AI_WAIT.pop(cid, None)
    return {
        "deleted": cid,
        "export_copies_deleted": removed_exports,
        "merged_details_removed": removed_merged,
        "merged_into": merged_into,
        "moved_to_pending": moved,
        "files_left": left,
        "backups": {"count": backups, "text": held},
    }


def _detail(h):
    try:
        d = json.loads(h["detail"] or "{}")
    except ValueError:
        d = None
    return d if isinstance(d, dict) else {}


def _traces(x, cid):
    """Follows the merges in the order they happened: where did the details and the back photo of card cid go, also through
    other cards (A into B, then B into C)? Their history rows are cleaned on the way.
    -> gave: {card: [one entry per merge: {ts, src, all: the values that came, added: those still there, replaced,
         via: all of cid's details that could be quoted in its note}]}. `added` after an Undo: only what Undo kept because it
         was edited since. The rest is the card's own: the same number may have been typed in by hand.
       photos: file names of cid's back photo
       with_back: the cards that show it now"""
    gave, photos, carried, touched = {}, set(), set(), set()
    for h in x.execute(
        "SELECT id, card_id, ts, action, detail FROM card_history "
        "WHERE action IN ('merged_from','back_added','undo') AND card_id!=? ORDER BY id",
        (cid,),
    ).fetchall():
        d, tid, new = textclean.clean(_detail(h)), h["card_id"], None
        if h["action"] == "undo":
            for e in reversed(gave.get(tid, [])):
                if not e["undone"] and d.get("undid") == f"Merge card #{e['src']} into #{tid}":
                    kept = d.get("kept_later_changes") or []
                    e.update(undone=True, added={k: v for k, v in e["added"].items() if k in kept})
                    break
        elif h["action"] == "back_added":
            src, name = d.get("from_card"), d.get("file")  # no name in rows from before 2026-12
            if src and (src == cid or src in carried or name in photos):
                photos |= {name} - {None}
                carried.add(tid)
                touched.add(tid)
                e = {"ts": h["ts"], "src": src, "undone": True, "all": {}, "added": {}, "via": [], "replaced": {}}
                gave.setdefault(tid, []).append(e)
            else:
                carried.discard(tid)  # it has a back photo of its own since
            if src == cid:
                new = _gone(cid)
        elif d.get("card") == cid:
            added = d.get("added") or {}
            if added:
                e = {"ts": h["ts"], "src": cid, "undone": False, "all": added, "added": added, "via": [added]}
                gave.setdefault(tid, []).append(e | {"replaced": d.get("replaced") or {}})
            new = _gone(cid)
        elif gave:
            src, added, repl = d.get("card"), d.get("added") or {}, d.get("replaced") or {}
            came, here = gave.get(src, []), gave.get(tid, [])
            mine, rest = _split(added, [e["added"] for e in came])
            if added.get("note"):
                rest["note"] = _clean_note(added["note"], cid, _passed_on(came + here))
                if rest["note"] != added["note"]:
                    mine["note"] = " | ".join(g["note"] for g in _passed_on(came) if g.get("note"))
            _, repl_rest = _split(repl, [e["added"] for e in came + here])
            if came and mine:
                e = {"ts": h["ts"], "src": src, "undone": False, "all": mine, "added": mine, "via": _passed_on(came)}
                # what this merge had replaced comes back only where nothing of the other card's own is left
                back = {k: v for k, v in repl_rest.items() if k not in rest}
                gave.setdefault(tid, []).append(e | {"replaced": back})
            if (rest, repl_rest) != (added, repl):
                new = {**d, "added": rest} | ({"replaced": repl_rest} if repl else {})
        if new:
            x.execute("UPDATE card_history SET detail=? WHERE id=?", (json.dumps(new), h["id"]))
    shown = {t: U.meta(t).get("back_image") for t in touched}
    return gave, photos, {t for t, name in shown.items() if name and (t in carried or name in photos)}


def _gone(cid):
    return {"card": cid, "added": {}, "removed_on_request": True}


def _passed_on(entries):
    return [g for e in entries for g in e["via"]]


def _split(values, came):
    """values = {field: value} of a merge; came = card cid's details that the merged card had received. -> (cid's part, the
    rest). Only a value that came for that very field is cid's; the rest is the other card's own. Not the note."""
    mine, rest = {}, {}
    for k, v in values.items():
        got = [g[k] for g in came if g.get(k)]
        if k == "note" or not got:
            rest[k] = v
            continue
        if k == "phones":
            nums = {U._digits(p.get("number")) for g in got for p in g}
            its = lambda p: U._digits(p.get("number")) in nums
        else:
            its = lambda e: any(e == g or isinstance(g, list) and e in g for g in got)
        if isinstance(v, list):
            mine[k], rest[k] = [e for e in v if its(e)], [e for e in v if not its(e)]
        else:
            (mine if its(v) else rest)[k] = v
    return tuple({k: v for k, v in d.items() if v} for d in (mine, rest))


def _also(g):
    """How a merge quotes the text fields it did not keep in the note."""
    return [f"{U._field_label(k)}: {v}" for k, v in g.items() if k != "note" and isinstance(v, str) and v]


def _quoted(e):
    return [t for g in e["via"] for t in [g.get("note")] + _also(g) if t]


def _clean_note(note, cid, came):
    """The note of a card without what merges wrote into it from card cid: 'From #12: ...' and 'Also: Title: ...'."""
    old = note
    for g in came:
        if g.get("note"):
            for lead in (" | ", ""):
                note = note.replace(f"{lead}From #{cid}: {g['note']}", "")
    # somebody has edited that part since: all of it goes, up to what the next merge wrote, with their own words and the lines
    # below it. Nobody can tell which of them are about the person who asked
    note = re.sub(rf"(^| \| )From #{cid}: .*?(?= \| From #|$)", "", note, flags=re.S)
    for t in (t for g in came for t in _also(g)):
        note = re.sub(rf"(^| \| |(?<=: ))Also: {re.escape(t)}(?= \| |$)", "", note)
    if note == old:
        return note
    note = re.sub(r"From #\d+:\s*(?=\||$)", "", note)  # that card had nothing else to pass on
    return re.sub(r"\s*\|(\s*\|)+\s*", " | ", note).strip(" |")


def _as_exported(c, details):
    """The card as it may have been when it was exported, before later corrections: every mix of the names, companies and
    emails its history mentions (`details`: of its history rows)."""
    seen = {k: [c["fields"].get(k)] for k in ("first_name", "last_name", "company", "emails")}
    for d in details:
        for part in (d, d.get("changed"), d.get("added"), d.get("replaced")):  # edited, ai_checked, merged_from
            for k, v in part.items() if isinstance(part, dict) else ():
                if k in seen:
                    seen[k] += [v.get("from"), v.get("to")] if isinstance(v, dict) else [v]
    mails = [e for v in seen.pop("emails") if isinstance(v, list) for e in v]
    mixes = itertools.product(*({v for v in vs if isinstance(v, str)} | {""} for vs in seen.values()))
    return [{"fields": dict(zip(seen, mix), emails=mails)} for mix in mixes]


def _tell_kept_cards(cid, before, with_back, rv):
    """The cards that lost details because card cid, once merged into them, is deleted: a history row (without the values),
    the approval check again, and the mark for the next import file. -> (cards that changed, those now back in pending)"""
    changed, moved = [], []
    for tid, old in before.items():
        now = store.get(tid)
        if not now:
            continue
        ks = [k for k, v in now["fields"].items() if v != old["fields"].get(k)]
        if (now["note"] or "") != (old["note"] or ""):
            ks.append("note")
        if tid in with_back:
            ks.append("back_photo")
        if not ks:
            continue
        changed.append(tid)
        U.log(tid, rv, "merged_details_removed", detail={"card": cid, "fields": ks})
        why = f"details from deleted card #{cid} removed"
        if now["status"] == "approved" and not U._reason_covers(tid, now["fields"]):
            if U._recheck_approved(tid, now["fields"], rv, why):
                moved.append(tid)
        if ks != ["back_photo"] and tid in U.sent_ids():  # photos are not in an import file
            U.set_meta(tid, reexport=time.time())
            U.log(tid, rv, "reexport_needed", detail={"why": why})
    return changed, moved


def _listed_in_csv(stored, cid):
    """Exports before v0.4.12 have no listed_ids: their extra-columns CSV lists every card of the export (ScanCardID first)."""
    p = os.path.join(U.EXP, stored + ".extra.csv")
    try:
        with open(p, encoding="utf-8-sig", newline="") as fh:
            return any(r and r[0].strip() == str(cid) for r in csv.reader(fh))
    except OSError:
        return False


def _redact(action, detail):
    """What is left of a history row's detail after a removal request: no names, contact details, file names or notes."""
    try:
        d = json.loads(detail) if detail else None
    except Exception:
        d = None
    out = {"redacted": True}
    if isinstance(d, dict):
        if action == "edited":
            out["fields"] = sorted(d.keys())
        if action == "ai_checked" and d.get("service"):
            out["service"] = d["service"]  # who else has to be asked to delete the photo
        if action == "decision":
            if d.get("bulk"):
                out["bulk"] = True
            if d.get("override"):
                out["override"] = True
        if action == "merged_from" and d.get("card"):
            out["card"] = d["card"]
        if action == "duplicate_kept_both" and d.get("cards"):
            out["cards"] = d["cards"]
        if action in ("exported", "redownloaded") and d.get("export_id"):
            out["export_id"] = d["export_id"]
        if action == "exported" and d.get("file"):
            out["file"] = d["file"]  # export file names hold no personal data
        for k in ("undid", "seconds", "after_days", "choice", "auto"):
            if k in d:
                out[k] = d[k]
        if "why" in d and action in ("reexport_needed", "needs_admin_cleared"):
            out["why"] = d["why"]  # one of our own sentences; elsewhere it can be a person's words, or quote the card
    elif action == "mc_trade_choice":
        out["choice"] = d
    return out


def _vals(added):
    out = []
    for k, v in (added or {}).items():
        # also the reformatted forms a later edit/export may show (330-555-0181, +13305550181, digits)
        if k == "phones":
            from . import mctrade_export as _mx

            for p in v:
                n_ = p.get("number") or ""
                out += [n_, _mx.phone(n_), _mx.phone(n_, "e164"), U._digits(n_)]
        elif isinstance(v, list):
            out += [str(e) for e in v]
        else:
            out.append(str(v))
    return out + [c for c in map(textclean.clean, out) if c not in out]  # as history written since 2026-12 has them


def _unmerge(x, tid, added, cid, replaced=None):
    """Remove from card tid the values a merge copied in from a card that is being deleted on request."""
    r = x.execute("SELECT fields, note FROM cards WHERE id=?", (tid,)).fetchone()
    if not r:
        return 0
    # both sides cleaned alike: history written before 2026-12 can hold a character the card's own text no longer has
    f, added, replaced = (textclean.clean(x) for x in (json.loads(r["fields"]), added, replaced or {}))
    n, src = 0, U.sources(tid)
    for k, v in added.items():
        if k == "note":
            x.execute("UPDATE cards SET note=? WHERE id=?", (_clean_note(r["note"] or "", cid, [added]), tid))
            n += 1
        elif k == "phones":
            gone = {U._digits(p.get("number")) for p in v}
            before = len(f.get("phones") or [])
            f["phones"] = [p for p in f.get("phones") or [] if U._digits(p.get("number")) not in gone]
            n += before - len(f["phones"])
        elif isinstance(v, list):
            before = len(f.get(k) or [])
            f[k] = [e for e in f.get(k) or [] if e not in v]
            n += before - len(f[k])
            if isinstance(replaced.get(k), list):
                # round 9: misread emails the merge replaced (unless somebody put one back since)
                f[k] = [e for e in replaced[k] if e not in f[k]] + f[k]
        elif f.get(k) == v:
            f[k] = replaced.get(k, "")
            n += 1  # round 8: a merge may have replaced a flagged value
        for ok in ("confirmed_ok", "confirmed_meta", "confirmed_by"):  # 'confirmed as correct' quotes the value
            if isinstance(f.get(ok), dict):
                f[ok].pop(k, None)
        if not f.get(k):  # nothing left to check: the mark and the source the merge brought along go too
            f["confidence"] = {n: c for n, c in (f.get("confidence") or {}).items() if n != k}
            f["needs_review"] = [n for n in f.get("needs_review") or [] if n != k]
            src.pop(k, None)
    x.execute("UPDATE cards SET fields=? WHERE id=?", (json.dumps(f), tid))
    U.set_meta(tid, field_sources=json.dumps(src))
    return n


# ---------------------------------------------------------------- retention
DRAFT_KEEP_S = 30 * 86400


def purge(now=None, who="retention"):
    """Delete card photos older than image_retention_days and stored export files older than export_retention_days.
    Card text (the contact details) stays, so approved contacts and the audit trail survive."""
    now = now or time.time()
    res = {"images": 0, "exports": 0}

    def gone(remove, *a):
        """One file that is in use must not stop the rest: it stays as it is, and the next run tries again."""
        try:
            remove(*a)
        except FileNotFoundError:
            pass
        except OSError as e:
            print("not deleted now, the clean-up tries again:", e, flush=True)
            res["failed"] = res.get("failed", 0) + 1
            return False
        return True

    # First what nobody can reach, also with automatic deletion off: that switch is about photos and copies people use
    _remove_listed()
    _empty_log()
    store.tidy_safety_copy(now - 30 * 86400)
    with U.db() as c:
        # undo snapshots hold full copies of card data but can only be used for 24 h: drop them after 2 days
        res["undo_snapshots"] = c.execute(
            "UPDATE actions SET snapshot='[]' WHERE ts<? AND snapshot!='[]'", (now - 2 * 86400,)
        ).rowcount
        c.execute("DELETE FROM drafts WHERE ts<? OR card_id NOT IN (SELECT id FROM cards)", (now - DRAFT_KEEP_S,))
    named = {r[0] for r in U.db().execute("SELECT stored FROM exports WHERE stored IS NOT NULL")}
    named |= {f"{n}.{k}" for n in named for k in U.COMPANION}
    for fn in os.listdir(U.EXP):  # an hour: the files of an export are there before its row
        fp = os.path.join(U.EXP, fn)
        if fn not in named and os.path.isfile(fp) and 0 < U._mtime(fp) < now - 3600:
            gone(os.remove, fp)
    if auth.get_setting("retention_enabled") != "1":
        return res
    di = int(auth.get_setting("image_retention_days"))
    de = int(auth.get_setting("export_retention_days"))
    for r in (
        U.db()
        .execute(
            "SELECT id,image,created FROM cards WHERE image IS NOT NULL AND image!='' AND status!='pending' AND created<?",
            (now - di * 86400,),
        )
        .fetchall()
    ):
        # F08: both sides, with thumbnails
        if not all([gone(U.remove_photo, n) for n in (r["image"], U.meta(r["id"]).get("back_image"))]):
            continue
        with U.db() as c:
            c.execute("UPDATE cards SET image='' WHERE id=?", (r["id"],))
        U.set_meta(r["id"], image_deleted=now)
        U.log(r["id"], who, "photo_deleted", detail={"after_days": di})
        res["images"] += 1
    for r in (
        U.db()
        .execute("SELECT id,stored,ts FROM exports WHERE stored IS NOT NULL AND ts<?", (now - de * 86400,))
        .fetchall()
    ):
        p = os.path.join(U.EXP, r["stored"])
        if not all([gone(os.remove, q) for q in [p] + [p + "." + n for n in U.COMPANION]]):
            continue
        with U.db() as c:
            c.execute("UPDATE exports SET stored=NULL WHERE id=?", (r["id"],))
        res["exports"] += 1
    # orphan photos (e.g. an upload that crashed before its card was saved) follow the same retention clock
    known = {r[0] for r in U.db().execute("SELECT image FROM cards WHERE image!=''")} | {
        r[0] for r in U.db().execute("SELECT back_image FROM card_meta WHERE back_image IS NOT NULL")
    }
    cutoff = min(now - di * 86400, now - 3600)  # older than the photo retention and than an hour
    # labelled correction photos follow the photo retention too (the benchmark keeps only what is still allowed)
    if os.path.isdir(U.CORR):
        for fn in os.listdir(U.CORR):
            fp = os.path.join(U.CORR, fn)
            if not fn.endswith(".json") and U._mtime(fp) < cutoff and gone(os.remove, fp):
                res["corrections"] = res.get("corrections", 0) + 1
        try:  # and the typed details go with their photo
            gone(_keep_examples, lambda name: os.path.isfile(os.path.join(U.CORR, name)))
        except ValueError as e:
            print("the list of test examples can't be read:", e, flush=True)
    for fn in os.listdir(U.UP):
        fp = os.path.join(U.UP, fn)
        if fn not in known and os.path.isfile(fp) and U._mtime(fp) < cutoff and gone(U.remove_photo, fn):
            res["orphans"] = res.get("orphans", 0) + 1
    for fn in os.listdir(U.THUMBS):  # F08: thumbnails whose photo is gone (e.g. deleted by an older version)
        base = fn.rsplit(".", 2)[0] if fn.endswith(".webp") else None
        if base and base not in known and not os.path.isfile(os.path.join(U.UP, base)):
            if gone(os.remove, os.path.join(U.THUMBS, fn)):
                res["orphan_thumbs"] = res.get("orphan_thumbs", 0) + 1
    if res["images"] or res["exports"] or res.get("orphans"):
        auth.alog(who, f"retention purge: {res['images']} photo(s), {res['exports']} export file(s) deleted")
    return res


JOB_KEEP_S = int(os.environ.get("JOB_KEEP_S", "7200"))


def prune_memory(now=None):
    """Audit 2026-10 P1 (F05): finished jobs and old throttle entries no longer pile up in memory for the whole uptime.
    A finished job is still found through its record in data/jobs_done (24 h) after it leaves memory."""
    from . import reader, phone

    now = now or time.time()
    n = 0
    with U.JLOCK:
        for jid in [
            k
            for k, j in U.JOBS.items()
            if j.get("state") in ("done", "error", "cancelled")
            and (j.get("finished") or j.get("created") or 0) < now - JOB_KEEP_S
        ]:
            U.JOBS.pop(jid, None)
            n += 1
        for k in [k for k, t in U.CANCELLED_BATCH.items() if t < now - 3600]:
            U.CANCELLED_BATCH.pop(k, None)
        reader.CANCELLED.intersection_update(set(U.JOBS) | set(reader.RUNNING))
    for cid in [c for c in list(U.AI_RETRIES) if c not in U.AI_WAIT]:
        U.AI_RETRIES.pop(cid, None)
    auth.prune_fails(now)
    phone.prune_bad(now)
    return n


def _retention_loop():
    while True:
        try:
            purge()
        except Exception as e:
            print("retention error:", e)
        for tidy in (prune_memory, U.prune_inbox):
            try:
                tidy()
            except Exception as e:
                print("clean-up error:", e)
        time.sleep(3600)


@U.router.post("/api/admin/retention/run")
def run_purge(request: Request):
    return purge(who=request.state.user["username"])


@U.router.get("/api/admin/retention/preview")
def purge_preview():
    di = int(auth.get_setting("image_retention_days"))
    now = time.time()
    n = (
        U.db()
        .execute(
            "SELECT COUNT(*) FROM cards WHERE image IS NOT NULL AND image!='' AND status!='pending' AND created<?",
            (now - di * 86400,),
        )
        .fetchone()[0]
    )
    total = U.db().execute("SELECT COUNT(*) FROM cards WHERE image IS NOT NULL AND image!=''").fetchone()[0]
    return {
        "would_delete": n,
        "photos_stored": total,
        "days": di,
        "enabled": auth.get_setting("retention_enabled") == "1",
    }
