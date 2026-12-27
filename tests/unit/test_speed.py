"""Speed with thousands of cards (2026-12). These tests count reads, SQL steps and threads, never seconds: a page that starts
to read the whole database once per card or per batch again fails here, on a slow machine as on a fast one."""

import asyncio, contextlib, hashlib, json, os, sqlite3, subprocess, sys, threading, time, types

import pytest
from test_app import mk

PW = "review-pass-123"
WHOLE = "SELECT * FROM cards ORDER BY id DESC"  # what store.all_() and ui._active() read


class Sql(list):
    """Every statement any connection ran."""

    def whole(self):
        return sum(s.strip() == WHOLE for s in self)

    def of(self, text):
        return [s for s in self if text in s]


@pytest.fixture()
def fresh(env, tmp_path, monkeypatch):
    """An empty database of its own, with every statement on every connection recorded (.sql) and an admin and a reviewer."""
    from app import auth, exporting

    ui, store = env["ui"], env["store"]
    sql, connect = Sql(), store.connect

    def recorded(*a, **k):
        c = connect(*a, **k)
        c.set_trace_callback(sql.append)
        return c

    monkeypatch.setattr(store, "connect", recorded)
    monkeypatch.setattr(store, "DB", str(tmp_path / "speed.db"))
    exporting.forget_people()  # card and export ids start at 1 again in this file
    auth.set_setting("mctrade_updates_enabled", "0")
    for name, role, ini in (("ann.admin", "admin", "AA"), ("rob.rev", "reviewer", "RR")):
        auth.create_user(name, name.title(), PW, role=role, initials=ini)
    users = {r["initials"]: dict(r) for r in auth.db().execute("SELECT * FROM users")}

    def req(ini="AA", **query):
        state = types.SimpleNamespace(user=users[ini])
        return types.SimpleNamespace(state=state, query_params=query, headers={}, client=None)

    n = iter(range(1, 10**6))

    def card(batch, status=None, by="RR", **f):
        """One made-up person nobody else resembles, unless the test says so."""
        i = next(n)
        h = hashlib.sha256(f"person {i}".encode()).digest()  # syllables, so the misread checks have nothing to say
        w = "".join("bdfglmprst"[x % 10] + "aeiou"[x // 10 % 5] for x in h[:16])
        cid = mk(
            ui,
            store,
            by=by,
            **{
                "first_name": w[:6].title(),
                "last_name": w[6:14].title(),
                "company": w[14:24].title(),
                "emails": [f"{w[6:14]}@{w[14:24]}.example"],
                "website": f"{w[14:24]}.example",
                "phones": [{"type": "work", "number": f"330-555-{i:04d}"}],
                "address": "",
                **f,
            },
        )
        ui.set_meta(cid, batch=batch, batch_label=batch.upper(), sha256=f"sha{i}")
        if status:
            store.update(cid, status=status, reviewer=by, note="")
        return cid

    yield types.SimpleNamespace(ui=ui, store=store, ex=exporting, auth=auth, sql=sql, req=req, card=card, users=users)
    exporting.forget_people()


@contextlib.contextmanager
def _vm_steps(store):
    """How much work SQLite does for this thread's queries (virtual machine steps, the same on every run)."""
    n, c = [0], store.db()._c
    c.set_progress_handler(lambda: n.__setitem__(0, n[0] + 1), 20)
    try:
        yield n
    finally:
        c.set_progress_handler(None, 0)


def _bulk(fr, ids, by="RR", **body):
    vs = {str(i): fr.ui.card_version(fr.store.get(i)) for i in ids}
    r = fr.ui.bulk(fr.req(by), {"ids": ids, "status": "approved", "versions": vs, **body})
    return r if isinstance(r, dict) else dict(json.loads(r.body), _code=r.status_code)


def _tables(store):
    return [
        [tuple(r) for r in store.db().execute(f"SELECT * FROM {t} ORDER BY 1")]
        for t in ("cards", "card_meta", "card_history", "actions")
    ]


# ---------------------------------------------------------------- one read per request, whatever the number of cards
def test_ai_queue_counts_only_live_cards_in_bounded_queries(fresh, monkeypatch):
    """Every visible tab polls this count every five seconds. A pending card can predate card_meta."""
    ui, store = fresh.ui, fresh.store
    monkeypatch.setattr(ui, "AI_WAIT", {})
    monkeypatch.setattr(ui, "AI_RUNNING", {})
    ui.db()
    fresh.sql.clear()
    assert ui.ai_queue()["waiting"] == 0 and not fresh.sql
    with store.tx():
        ids = [store.add("test", "", {}, "") for _ in range(501)]
        ui.set_meta(ids[1], archived=1)
        ui.set_meta(ids[2], archived=0)
        store.update(ids[3], status="approved")
        store.update(ids[4], status="rejected")
    for n in (10, 100, 500, 501):
        ui.AI_WAIT.update({i: (i, i) for i in ids[:n]})
        fresh.sql.clear()
        assert ui.ai_queue()["waiting"] == n - 3
        assert len(fresh.sql.of("SELECT")) == (n + 499) // 500
    ui.AI_WAIT[ids[-1] + 1] = (2, 3)  # deleted while waiting
    assert ui.ai_queue()["waiting"] == 498


def test_ai_estimate_waits_for_measurements_and_stops_counting_down_on_overrun(fresh, monkeypatch):
    from app import ai_check

    monkeypatch.setattr(ai_check, "time", types.SimpleNamespace(time=lambda: 1000))
    ui = fresh.ui
    cid = fresh.card("cold")
    monkeypatch.setattr(ui, "AI_WAIT", {cid: (1, 1)})
    monkeypatch.setattr(ui, "AI_RUNNING", {})
    monkeypatch.setattr(ui, "AI_TIMES", [])
    assert ui.ai_progress(cid)["position"] == 1
    assert ui.ai_progress(cid)["eta_seconds"] is None and ui.ai_queue()["eta_seconds"] is None
    ui.AI_WAIT.clear()
    ui.AI_RUNNING.update(cid=cid, since=990)
    assert ui.ai_progress(cid)["eta_seconds"] is None and ui.ai_queue()["eta_seconds"] is None
    ui.AI_TIMES.extend([170, 190])
    assert ui.ai_progress(cid)["eta_seconds"] == ui.ai_queue()["eta_seconds"] == 170
    ui.AI_RUNNING["since"] = 780
    assert ui.ai_progress(cid)["eta_seconds"] is None and ui.ai_queue()["eta_seconds"] is None
    ui.AI_RUNNING.clear()
    assert ui.ai_queue()["eta_seconds"] == 0 and ui.ai_progress(cid)["eta_seconds"] is None


def test_estimate_respects_the_automatic_wait_limit_but_manual_checks_can_wait_longer(fresh, monkeypatch):
    from app import ai_check

    ui = fresh.ui
    a, b, c = (fresh.card("event") for _ in range(3))
    monkeypatch.setattr(ai_check, "time", types.SimpleNamespace(time=lambda: 1000))
    monkeypatch.setattr(ui, "AI_MAX_WAIT", 180)
    monkeypatch.setattr(ui, "AI_WAIT", {cid: (1, cid) for cid in (a, b, c)})
    monkeypatch.setattr(ui, "AI_RUNNING", {})
    monkeypatch.setattr(ui, "AI_TIMES", [180])
    # The worker checks the time it takes to start a card, not to finish it.
    assert ui.ai_progress(b)["eta_seconds"] == 360
    assert ui.ai_progress(c, {"manual": True})["eta_seconds"] == 540
    ui.set_meta(b, ai_status="queued", ai_detail=json.dumps({"queued_at": 990}))
    for result in (ui.ai_queue(), ui.ai_progress(c), ui.card(b)["ai_progress"]):
        assert result["eta_seconds"] is None and result["wait_limit_seconds"] == 180
    # The oldest card is behind a newer one despite its lower ID. Its
    # existing wait matters even when the backlog alone would fit.
    ui.AI_WAIT.clear()
    ui.AI_WAIT.update({a: (3, 1), b: (2, 2)})
    ui.AI_TIMES[:] = [60]
    ui.set_meta(a, ai_status="queued", ai_detail=json.dumps({"queued_at": 830}))
    assert ui.ai_queue()["wait_limit_seconds"] == ui.card(a)["ai_progress"]["wait_limit_seconds"] == 180
    for cid in (a, b, c):
        ui.set_meta(cid, ai_status="queued", ai_detail=json.dumps({"queued_at": 830, "manual": True}))
    ui.AI_WAIT[c] = (4, 3)
    ui.AI_TIMES[:] = [180]
    assert ui.ai_queue()["eta_seconds"] == 540


def test_an_immediate_skip_does_not_calibrate_the_ai_clock(fresh, monkeypatch):
    from queue import PriorityQueue

    from app import ai_check

    ui = fresh.ui
    monkeypatch.setattr(ui, "AI_WAIT", {})
    monkeypatch.setattr(ui, "AI_Q", PriorityQueue())
    monkeypatch.setattr(ui, "AI_RUNNING", {})
    monkeypatch.setattr(ui, "AI_TIMES", [])
    monkeypatch.setattr(ui, "_ai_ready", lambda: True)
    cid = fresh.store.add("test", "", {}, "missing-fixture.jpg")

    def run():
        ui.AI_WAIT[cid] = (1, 1)
        ui.AI_Q.put((1, 1, cid, ["requested"]))
        ui._ai_worker_step()

    run()
    assert ui.meta(cid)["ai_status"] == "skipped" and not ui.AI_TIMES
    now = 1000
    monkeypatch.setattr(ai_check, "time", types.SimpleNamespace(time=lambda: now))

    def completed(*args):
        nonlocal now
        now += 180
        return True

    monkeypatch.setattr(ui, "_ai_run", completed)
    run()
    assert ui.AI_TIMES == [180] and not ui.AI_RUNNING


def test_bulk_approve_reads_the_cards_once(fresh):
    """Bulk approve read and decoded every card again for each card it approved, twice each with the dry run: 45 s for 200
    of 2,000 cards, with everybody else's save waiting."""
    ids = [fresh.card("b1") for _ in range(12)]
    fresh.card("b1", "approved")
    fresh.sql.clear()
    assert _bulk(fresh, ids, dry_run=True)["would_approve"] == ids
    assert fresh.sql.whole() <= 1, fresh.sql.whole()
    fresh.sql.clear()
    assert _bulk(fresh, ids)["updated"] == ids
    assert fresh.sql.whole() <= 1, fresh.sql.whole()


def test_single_save_reads_the_cards_at_most_twice(fresh):
    """Once for the checks, once for the answer (the card as saved)."""
    a = fresh.card("b1")
    fresh.card("b1", "approved")
    fresh.sql.clear()
    out = fresh.ui.update(
        a, fresh.req("RR"), {"status": "approved", "version": fresh.ui.card_version(fresh.store.get(a))}
    )
    assert out["status"] == "approved"
    assert fresh.sql.whole() <= 2, fresh.sql.whole()


def test_export_pages_and_batch_list_read_the_cards_once(fresh, monkeypatch):
    """The all-batches export check read the database again for every batch once one look-alike blocked it (over a minute at
    10,000 cards); the summary read it three times, the batch list once per batch with approved cards."""
    twin = {"first_name": "Tess", "last_name": "Twinning", "phones": [{"type": "work", "number": "330-555-9901"}]}
    fresh.card("b0", "approved", **twin)
    fresh.card("b0", "approved", **twin)
    for b in range(1, 7):
        fresh.card(f"b{b}", "approved")
    U, X = fresh.ui, fresh.ex
    loads, active = [], U._active  # a second copy of all the cards is no second read, but no page needs it either
    monkeypatch.setattr(U, "_active", lambda *a, **k: loads.append(1) or active(*a, **k))
    for what, page in (
        ("check", lambda: X.export_check(fresh.req(), "approved_new", "")),
        ("summary", lambda: X.export_summary(fresh.req(), "approved_new", "")),
        ("summary of a batch", lambda: X.export_summary(fresh.req("RR"), "approved_new", "b3")),
        ("batches", lambda: U.batches(fresh.req())),
    ):
        U.forget_cards()
        fresh.sql.clear()
        loads.clear()
        r = page()
        assert fresh.sql.whole() == len(loads) == 1, (what, fresh.sql.whole(), len(loads))
        if what == "check":
            assert r["duplicates"] and [b["batch"] for b in r["ok_batches"]] == [f"b{b}" for b in range(1, 7)]
        if what == "batches":
            assert {b["batch"]: b["ready"] for b in r}["b3"] == 1


def test_list_asks_for_a_setting_once_and_checks_a_card_once(fresh, monkeypatch):
    """The list asked for the same setting once per card, and worked out every card's checks twice at every poll."""
    ui = fresh.ui
    ids = [fresh.card("b1", title="CEO") for _ in range(9)]
    asked, checked = [], []
    get, hard = fresh.auth.get_setting, ui.hard_errors
    monkeypatch.setattr(fresh.auth, "get_setting", lambda k: asked.append(k) or get(k))
    monkeypatch.setattr(ui, "hard_errors", lambda f: checked.append(1) or hard(f))
    ui.forget_cards()
    first = ui.cards(fresh.req("RR"), None, "b1", False)
    assert sorted(c["id"] for c in first) == ids
    assert asked.count("mctrade_updates_enabled") == 1 and len(checked) == 9
    checked.clear()
    assert ui.cards(fresh.req("RR"), None, "b1", False) == first and not checked, "nothing changed: nothing to check"
    # an edit is other values: that one card is checked afresh, and says so
    fresh.store.update(ids[4], fields=fresh.store.get(ids[4])["fields"] | {"title": "Vlce Pres|dent"})
    now = {c["id"]: c for c in ui.cards(fresh.req("RR"), None, "b1", False)}
    assert len(checked) == 1 and now[ids[4]]["blocked"] and not now[ids[3]]["blocked"]
    # the setting is not remembered past the request
    fresh.auth.set_setting("mctrade_updates_enabled", "1")
    assert ui.card_route(ids[0], fresh.req("RR"))["dupes"]["updates_enabled"] is True


# ---------------------------------------------------------------- the batch list: work grows with the cards, not their square
def test_batch_list_work_grows_in_step_with_the_cards(fresh):
    """'Who scanned the first card of this batch' was looked up again for every card: 2.5 s at 2,000 cards, 17 s at 5,000."""

    def steps(who):
        with _vm_steps(fresh.store) as n:
            assert fresh.ui.batches(fresh.req(who))
        return n[0]

    def add():
        for i in range(120):
            fresh.card(f"b{i % 4}")

    add()
    small = {who: steps(who) for who in ("AA", "RR")}
    add()
    for who, n in small.items():
        assert steps(who) < 2.6 * n, (who, n, steps(who))  # twice the cards; their square would be 4 times the work


def test_first_scan_of_each_batch(fresh):
    """The grouped query names the same person as asking batch by batch: the lowest history number counts, whatever the card
    number or later scan rows, also when nobody is named."""
    ui, db = fresh.ui, fresh.store.db
    a, b, c = fresh.card("one", by=""), fresh.card("one", by=""), fresh.card("two", by="")
    for cid, who in ((b, "RR"), (a, "AA"), (c, None), (c, "AA"), (b, "AA")):
        ui.log(cid, who, "scanned")
    ui.log(a, "ZZ", "edited")
    slow = {
        r[0]: r[1]
        for r in db().execute(
            "SELECT m.batch, h.reviewer FROM card_meta m JOIN card_history h ON h.card_id=m.card_id AND h.action='scanned' "
            "ORDER BY h.id DESC"
        )
    }
    assert ui._first_scans() == slow == {"one": "RR", "two": None}
    assert {r["batch"]: (r["own"], r["owner"]) for r in ui.batches(fresh.req("AA"))} == {
        "one": (False, "Rob.Rev"),
        "two": (False, None),
    }


# ---------------------------------------------------------------- the shared copy of the cards
def _same_as_fresh_read(ui, store):
    cards, metas = ui._active(include_archived=True)
    assert repr(list(cards)) == repr(store.all_(None))  # repr: every value and type, 'created' to the last digit
    assert metas == ui.all_metas()


def test_unchanged_cards_are_not_read_again(fresh):
    ui = fresh.ui
    a = fresh.card("b1")
    _same_as_fresh_read(ui, fresh.store)
    fresh.sql.clear()
    for _ in range(5):
        assert [c["id"] for c in ui._active()[0]] == [a]
    assert fresh.sql.whole() == 0


def test_a_write_by_any_path_is_seen_by_the_next_read(fresh, tmp_path):
    ui, store = fresh.ui, fresh.store
    a, b = fresh.card("b1"), fresh.card("b1")

    def status(i):
        return next(c["status"] for c in ui._active()[0] if c["id"] == i)

    assert status(a) == "pending"
    store.update(a, status="approved", reviewer="RR")  # this thread's own connection
    assert status(a) == "approved"
    t = threading.Thread(target=lambda: ui.set_meta(a, archived=1))  # another request's connection
    t.start()
    t.join()
    assert [c["id"] for c in ui._active()[0]] == [b]
    assert [c["id"] for c in ui._active(include_archived=True)[0]] == [b, a]
    with sqlite3.connect(store.DB) as c:  # a connection the app knows nothing about
        c.execute("UPDATE cards SET status='rejected' WHERE id=?", (b,))
    assert status(b) == "rejected"
    c.close()
    code = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute(\"UPDATE cards SET status='pending'\"); c.commit()"
    subprocess.run([sys.executable, "-c", code, store.DB], check=True)  # another program
    assert status(b) == "pending"
    _same_as_fresh_read(ui, store)
    with store.db() as c:
        c.execute("DELETE FROM cards WHERE id=?", (b,))
    assert not ui._active()[0]


def test_a_restored_database_file_is_seen(fresh, tmp_path, monkeypatch):
    ui, store = fresh.ui, fresh.store
    fresh.card("b1")
    other = str(tmp_path / "other.db")
    with contextlib.closing(sqlite3.connect(other)) as to:
        store.db().backup(to)
    fresh.card("b1")
    assert len(ui._active()[0]) == 2
    monkeypatch.setattr(store, "DB", other)
    assert len(ui._active()[0]) == 1
    _same_as_fresh_read(ui, store)


def test_a_transaction_sees_its_own_changes_and_nobody_elses_page_does(fresh):
    ui, store = fresh.ui, fresh.store
    a = fresh.card("b1")
    seen = []

    def elsewhere():
        t = threading.Thread(target=lambda: seen.append(ui._active()[0][0]["status"]))
        t.start()
        t.join()

    ui._active()
    with contextlib.suppress(ZeroDivisionError):
        with ui.WRITE_LOCK, store.tx():
            fresh.sql.clear()
            assert ui._active()[0][0]["status"] == "pending" and fresh.sql.whole() == 0  # nothing changed yet
            store.update(a, status="approved", reviewer="RR")
            assert ui._active()[0][0]["status"] == "approved"
            elsewhere()
            1 / 0  # the save fails half-way
    assert seen == ["pending"]
    assert ui._active()[0][0]["status"] == "pending"  # rolled back


def test_what_one_request_sets_is_not_seen_by_another(fresh):
    """approval_check() notes a choice on the metas it got before it asks again; no other request may see it."""
    ui = fresh.ui
    a = fresh.card("b1")
    cards, metas = ui._active()
    metas[a]["kept_apart"] = "[1]"
    cards[0]["status"] = "approved"
    cards[0]["fields"]["first_name"] = "Changed"
    del cards[0]["fields"]["title"]
    _same_as_fresh_read(ui, fresh.store)


def test_no_page_changes_the_shared_copy(fresh):
    """Requests share the lists inside the fields; nothing the app shows or exports may change them."""
    ui, ex = fresh.ui, fresh.ex
    twin = {"first_name": "Tess", "last_name": "Twinning", "emails": ["tess@twinning.example"]}
    for b in ("b1", "b2"):
        fresh.card(b, "approved", **twin)
        fresh.card(b, "approved")
        fresh.card(b, title="Vlce Pres|dent", emails=["a@b", "x@y.example"], phones=[{"number": "555-0100"}])
    ui._active()
    had = ui._ROWS["data"]
    before = json.dumps(had["cards"])
    for who in ("AA", "RR"):
        ui.batches(fresh.req(who))
        for c in ui.cards(fresh.req(who), None, "b1", False) + ui.cards(fresh.req(who), None, "b2", False):
            ui.card_route(c["id"], fresh.req(who))
        for b in ("b1", "b2"):
            ex.export_check(fresh.req(who), "approved", b)
            ex.export_summary(fresh.req(who), "approved", b)
            for kind in ("xlsx", "csv", "vcf"):
                ex.do_export(kind, fresh.req(who, view="1"), "approved", b, True)
    ui._active()
    assert all(x is y for x, y in zip(ui._ROWS["data"]["cards"], had["cards"])) or before == json.dumps(
        ui._ROWS["data"]["cards"]
    )
    assert json.dumps(had["cards"]) == before
    _same_as_fresh_read(ui, fresh.store)


def test_requests_at_the_same_moment_share_one_read(fresh):
    """Five people's pages used to read and decode the same rows five times, taking turns at every single row."""
    ui = fresh.ui
    for _ in range(5):
        fresh.card("b1")
    ui.forget_cards()
    gate, got = threading.Barrier(8), []

    def page():
        fresh.store.db()
        gate.wait()
        got.append(len(ui._active()[0]))

    ts = [threading.Thread(target=page) for _ in range(8)]
    fresh.sql.clear()
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert got == [5] * 8 and fresh.sql.whole() == 1


def test_delete_on_request_empties_the_shared_copies(fresh, tmp_path, monkeypatch):
    """Privacy: a person deleted for good is not kept in memory until somebody happens to open a page."""
    from app import privacy

    ui = fresh.ui
    a = fresh.card("b1", first_name="Gonerila", last_name="Vanish", title="Vlce Pres|dent")
    fresh.card("b1")
    ui.cards(fresh.req(), None, "b1", False)
    assert "Gonerila" in repr(ui._ROWS["data"]) and "Pres|dent" in repr(ui._ROWS["data"]["checks"])
    running = ui._active()  # a request that is under way while the card is deleted
    monkeypatch.setattr(privacy, "TOMBSTONES", str(tmp_path / "tombstones.json"))
    privacy._hard_delete(a, fresh.users["AA"])
    assert ui._ROWS["data"] is None and ui._DC["ctx"] is None
    for c in running[0]:
        ui._field_checks(c["fields"], running[0])
    ui._active()
    assert "Gonerila" not in repr(ui._ROWS["data"]) and "Pres|dent" not in repr(ui._ROWS["data"])


def test_archived_cards_do_not_rebuild_the_lookalike_index(fresh):
    """The list looks at the active cards, an open card at all of them: with one archived card the two threw away each
    other's look-alike index at every click."""
    ui = fresh.ui
    a, old = fresh.card("b1"), fresh.card("b1")
    ui.set_meta(old, archived=1)
    ui.cards(fresh.req(), None, "b1", False)
    ctx = ui._DC["ctx"]
    assert ui.card_route(a, fresh.req())["dupes"]["queue"] == []
    assert ui._DC["ctx"] is ctx


# ---------------------------------------------------------------- bulk approve: a dry run only looks
@pytest.fixture()
def contact(monkeypatch):
    """One MC Trade contact, Mia Marlowe, who also turns up on a card."""
    from app import crm_source

    row = dict(profile_id="P-1", first_name="Mia", last_name="Marlowe", organization="Marlowe Mills", phone="")
    rows = [row | {"email": "mia@marlowe.example"}]
    monkeypatch.setattr(crm_source, "rows_for_hints", lambda: (rows, False))
    monkeypatch.setattr(crm_source, "real", lambda: rows)
    return dict(first_name="Mia", last_name="Marlowe", company="Marlowe Mills", emails=["mia@marlowe.example"])


def test_bulk_dry_run_and_refusal_store_nothing(fresh, contact):
    """With 'update existing' switched off, bulk approve adds a known MC Trade contact as new. The dry run and the answer
    'Nothing was changed yet' had already stored that choice, with a History row; now it is stored with the approval."""
    ui, store = fresh.ui, fresh.store
    mia = fresh.card("b1", **contact)
    same = {"emails": ["sam@samson.example"], "first_name": "Sam", "last_name": "Samson"}
    old = fresh.card("b2", "approved", by="RR", **same)
    sam = fresh.card("b1", **same)
    before = _tables(store)
    r = _bulk(fresh, [mia, sam], dry_run=True)
    assert r["would_approve"] == [mia, sam] and [x["id"] for x in r["lookalikes"]] == [sam]
    assert _tables(store) == before
    r = _bulk(fresh, [mia, sam], by="AA")
    assert r["_code"] == 409 and r["need"] == "confirm_cross_batch" and r["lookalikes"][0]["others"] == [old]
    assert _tables(store) == before
    assert _bulk(fresh, [mia, sam], confirm_cross_batch=True)["updated"] == [mia, sam]
    assert ui.meta(mia)["crm_action"] == "create_new" and not ui.meta(sam)["crm_action"]
    assert [h["action"] for h in ui.history(mia)] == ["scanned", "mc_trade_choice", "decision"]
    ui.undo(fresh.req("RR"), {"batch": "b1"})
    assert ui.meta(mia)["crm_action"] is None and store.get(mia)["status"] == "pending"  # one action, undone as one


def test_bulk_leaves_the_choice_on_a_skipped_card_open(fresh, contact):
    a, b = (
        fresh.card("b1", **contact),
        fresh.card("b1", **contact),
    )  # the same person twice in one batch: both are skipped
    before = _tables(fresh.store)
    r = _bulk(fresh, [a, b])
    assert r["updated"] == [] and {x["need"] for x in r["skipped"]} == {"resolve_duplicate"}
    assert _tables(fresh.store) == before


def test_bulk_dry_run_waits_for_no_save_and_no_save_for_it(fresh):
    ids = [fresh.card("b1") for _ in range(3)]
    got = []
    with fresh.ui.WRITE_LOCK, fresh.store.tx():  # somebody's save is under way
        t = threading.Thread(target=lambda: got.append(_bulk(fresh, ids, dry_run=True)), daemon=True)
        t.start()
        t.join(20)
        assert got and got[0]["would_approve"] == ids, "the dry run waited for the write lock"


def test_bulk_approve_still_checks_under_the_write_lock(fresh):
    """The one load happens inside the lock: a twin approved just before is seen."""
    twin = {"first_name": "Tess", "last_name": "Twinning", "emails": ["tess@twinning.example"]}
    a, b = fresh.card("b1", **twin), fresh.card("b1", **twin)
    assert _bulk(fresh, [a], dry_run=True)["skipped"][0]["need"] == "resolve_duplicate"
    held, res = [], []
    real = fresh.ui._active
    fresh.ui._active = lambda *x, **k: held.append(fresh.ui.WRITE_LOCK._is_owned()) or real(*x, **k)
    try:
        fresh.store.update(b, status="approved", reviewer="RR")
        res = _bulk(fresh, [a])
    finally:
        fresh.ui._active = real
    assert held == [True] and res["updated"] == [] and res["skipped"][0]["need"] == "resolve_duplicate"


# ---------------------------------------------------------------- nothing slow on the event loop
def _jpg():
    import io

    from PIL import Image

    b = io.BytesIO()
    Image.effect_noise((420, 260), 90).convert("RGB").save(b, "JPEG")
    return b.getvalue()


@pytest.fixture()
def off_loop(env, monkeypatch):
    """Lists every use of the database or the job lock ON an event loop: there it makes every open page wait."""
    from app import phone, reader

    ui, store, bad = env["ui"], env["store"], []

    def note(what):
        with contextlib.suppress(RuntimeError):
            asyncio.get_running_loop()
            f = sys._getframe(2)
            bad.append(f"{what} in {f.f_code.co_name} (called by {f.f_back.f_code.co_name})")

    db = store.db
    monkeypatch.setattr(store, "db", lambda: note("database") or db())

    class Lock:
        def __init__(self, lock):
            self.lock = lock

        def __enter__(self):
            note("lock")
            return self.lock.__enter__()

        def __exit__(self, *e):
            return self.lock.__exit__(*e)

    monkeypatch.setattr(ui, "JLOCK", Lock(ui.JLOCK))
    monkeypatch.setattr(reader, "run_photo", lambda data, fname: None)
    monkeypatch.setattr(ui, "_run", lambda *a, **k: None)  # the card stays waiting in line
    monkeypatch.setattr(phone, "allowed", lambda: True)
    return bad


def test_uploads_and_cancel_keep_the_event_loop_free(env, off_loop, monkeypatch):
    """An upload during a long save froze the whole server for up to 30 seconds: it waited for the database on the event loop."""
    from conftest import Client, new_user
    from app import bodylimit

    # the module the shared clients run: two older tests import app.main a second time and leave that copy as 'app.main'
    # on the package, so 'from app import main' can be another one
    main = sys.modules["app.main"]
    ui, rc, up = env["ui"], env["rev"], lambda: {"image": ("speed.jpg", _jpg(), "image/jpeg")}
    # a second reviewer of this test's own: other tests reset the shared one's password, which signs that person out
    two = new_user(env["adm"], "speed.two", "Sam Second")
    r = rc.post("/api/jobs", files=up(), data={"batch_label": "Speed loop"})
    assert r.status_code == 200, r.text
    r2 = rc.post("/api/jobs", files=up(), data={"batch": r.json()["batch"], "batch_label": "Speed loop"})
    assert r2.status_code == 200 and r2.json()["batch"] == r.json()["batch"], r2.text
    ids = [r.json()["job"], r2.json()["job"]]
    started = time.time()
    c = rc.post("/api/jobs/cancel", json={"ids": ids, "batch": r.json()["batch"], "all_waiting": True})
    assert c.json() == {"cancelled": 2, "kept": 0, "kept_ids": []}
    # The photo was already on its way when Cancel was pressed. Processing the reply and making
    # the next JPEG can take longer than the half-second grace period on a busy runner.
    with monkeypatch.context() as patch:
        patch.setattr(bodylimit, "time", types.SimpleNamespace(time=lambda: started))
        late = rc.post("/api/jobs", files=up(), data={"batch": r.json()["batch"], "batch_label": "Speed loop"})
    assert late.status_code == 409 and late.json()["cancelled"] is True
    other = two.post("/api/jobs", files=up(), data={"batch": r.json()["batch"]})
    assert other.status_code == 403 and other.json()["need"] == "not_your_batch"

    cid = mk(ui, env["store"], first_name="Loop", last_name="Free", emails=["loop@free.example"])
    monkeypatch.setattr(ui, "attach_back", lambda *a, **k: {"ok": True})
    assert rc.post(f"/api/cards/{cid}/back", files=up()).json() == {"ok": True}
    assert rc.post("/api/cards/99999999/back", files=up()).status_code == 404
    monkeypatch.setattr(main, "_ingest", lambda *a: cid)
    assert env["adm"].post("/api/scan", files=up()).json()["id"] == cid
    assert Client(main.app).get("/", follow_redirects=False).headers["location"].startswith("/login")
    assert not off_loop, off_loop


def test_phone_and_admin_uploads_keep_the_event_loop_free(env, off_loop, monkeypatch):
    from app import admin_files, phone
    from fastapi.testclient import TestClient
    from test_r15ui import _tpl_bytes

    ui = env["ui"]
    u = dict(ui.auth.db().execute("SELECT * FROM users WHERE username='rev'").fetchone())
    v = dict(user=u["id"], initials=u["initials"], display=u["display"], expires=time.time() + 600, claimed=time.time())
    v |= dict(
        sess="speed-sess", ip="testclient", batch="BPHONE-speed", batch_label="Phone", uploads=0, times=[], jobs=[]
    )
    v |= dict(used=[], earlier=[])
    monkeypatch.setitem(phone.TOKENS, "speed-qr", v)
    pc = TestClient(phone.phone_app)
    pc.cookies.set(phone.COOKIE, "speed-sess")
    r = pc.post(
        "/m/api/upload",
        files={"image": ("p.jpg", _jpg(), "image/jpeg")},
        data={"batch_label": "Speed phone"},
        headers={"Origin": "http://testserver", phone.CSRF_HEADER: phone.csrf_for("speed-sess")},
    )
    assert r.status_code == 200 and v["batch_label"] == "Speed phone", r.text
    ui.JOBS.pop(r.json()["job"], None)

    adm, csv = env["adm"], b"Profile ID,First Name,Last Name,Email\nP-9,Olive,Office,olive@office.example\n"
    for url, good, name in (
        ("/api/admin/mctrade-template", b"not a workbook", "bad.xlsx"),
        ("/api/admin/mctrade-template", _tpl_bytes(), "t.xlsx"),
        ("/api/admin/mctrade-contacts", csv, "c.csv"),
    ):
        assert adm.post(url, files={"image": (name, good, "x/y")}, params={"_nov": "1"}).status_code == 428
        r = adm.post(url, files={"image": (name, good, "x/y")})
        assert r.status_code == (422 if name == "bad.xlsx" else 200), r.text
    assert adm.post("/api/admin/mctrade-template/revert?to_none=1").status_code == 200
    assert adm.post("/api/admin/mctrade-contacts/remove").status_code == 200
    assert not off_loop, off_loop
    assert admin_files.contacts_info()["real"] is False


def test_photo_preparation_is_limited_for_everyone_together(env, monkeypatch):
    """Every upload started its own reader process at once: 15 of them (over 1 GB) with five people uploading stacks. Now a
    few at a time, also across the phone listener's own event loop, and the waiting ones hold no request thread."""
    from app import reader
    from starlette.concurrency import run_in_threadpool

    ui = env["ui"]
    limit = ui.PREP_POOL._max_workers
    assert limit == 2
    lock, now, top, threads, go = threading.Lock(), [0], [0], set(), threading.Event()

    def run_photo(data, fname):
        with lock:
            now[0] += 1
            top[0] = max(top[0], now[0])
            threads.add(threading.current_thread().name)
        go.wait(20)
        with lock:
            now[0] -= 1
        return None

    monkeypatch.setattr(reader, "run_photo", run_photo)
    monkeypatch.setattr(ui, "_enqueue_one", lambda data, fname, *a, **k: {"job": fname, "ahead": 0})
    done = []

    async def stack(who):
        ups = [asyncio.ensure_future(ui.enqueue_upload(b"x", f"{who}{i}.jpg", who=who)) for i in range(45)]
        while now[0] < limit:  # all places taken
            await asyncio.sleep(0.01)
        # 90 uploads wait, more than the 40 request threads: other requests are still answered
        assert await asyncio.wait_for(run_in_threadpool(lambda: "answered"), 20) == "answered"
        await asyncio.sleep(0.2)
        go.set()
        done.extend(await asyncio.gather(*ups))

    ts = [threading.Thread(target=lambda w=w: asyncio.run(stack(w))) for w in ("desk", "phone")]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert len({d["job"] for d in done}) == 90, "none is refused"
    assert top[0] == limit and all(t.startswith("photo-prep") for t in threads)
