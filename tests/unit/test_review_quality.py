"""Admin review totals are about work performed, not OCR accuracy. Only made-up contacts here."""

from test_app import mk
from test_speed import fresh  # noqa: F401


def add(env, batch, status="approved", archived=False):
    ui, store = env["ui"], env["store"]
    cid = mk(ui, store, first_name="Zinnia", emails=["private@example.org"])
    ui.set_meta(cid, batch=batch, batch_label="Private batch label", archived=int(archived))
    store.update(cid, status=status, reviewer="ZZ", note="private note")
    return cid


def report(env, batch, archived=False):
    r = env["adm"].get("/api/admin/quality", params={"batch": batch, "archived": archived})
    assert r.status_code == 200, r.text
    for private in ("Zinnia", "private", "ZZ", "example.org", "Private batch label", batch):
        assert private not in r.text
    return r.json()


def test_only_admins_get_the_quality_view(env):
    assert env["rev"].get("/api/admin/quality").status_code == 403
    assert env["rev"].get("/api/admin/quality/batches").status_code == 403
    assert "Review quality" not in env["rev"].get("/ui").text
    assert "Review quality" in env["adm"].get("/ui").text


def test_latest_approval_and_distinct_edited_fields_per_card(env):
    batch = "quality-fall-event"
    log = env["ui"].log
    a, b, c = [add(env, batch) for _ in range(3)]
    log(a, "ZZ", "decision", "pending", "approved", {"bulk": True, "check": ["emails"]})
    change = {"from": "private@example.org", "to": "zinnia@example.org"}
    log(a, "ZZ", "edited", detail={"emails": change, "first_name": change, "last_name": change, "private": change})
    log(a, "ZZ", "edited", detail={"emails": change})
    log(a, "ZZ", "decision", "pending", "approved", {"review_ms": 15_000, "override": "private reason"})
    log(b, "ZZ", "edited", detail={"note": change})
    log(b, "ZZ", "decision", "pending", "approved", {"review_ms": 9_000})
    log(c, "ZZ", "decision", "pending", "approved", {"bulk": True, "review_ms": 4_000, "check": ["title"]})
    log(c, "ZZ", "ai_checked", detail={"changed": {"phones": change}})
    for status in ("pending", "rejected"):
        other = add(env, batch, status)
        log(other, "ZZ", "decision", "pending", "approved", {"review_ms": 3_000})
        log(other, "ZZ", "edited", detail={"phones": change})
    add(env, batch, archived=True)
    add(env, batch + "-other")
    data = report(env, batch)
    assert (data["approved"], data["pending"], data["rejected"]) == (3, 1, 1)
    assert (data["individual"], data["bulk"], data["bulk_checked"]) == (2, 1, 1)
    assert (data["timed"], data["median_ms"], data["p95_ms"]) == (2, 12_000, 15_000)
    assert data["edited"] == 1
    assert data["fields"]["name"] == data["fields"]["emails"] == 1
    assert sum(data["fields"].values()) == 2
    assert report(env, batch, archived=True)["approved"] == 1


def test_no_timing_is_distinct_from_zero_and_no_unrecorded_approvals_assumed(env):
    batch = "quality-winter-event"
    empty = report(env, batch)
    assert empty["median_ms"] is None and empty["p95_ms"] is None
    assert empty["approved"] == empty["timed"] == 0
    add(env, batch)  # older records without history
    for invalid in (None, 0, -5, 86_400_001, True, "4000"):
        cid = add(env, batch)
        env["ui"].log(cid, "ZZ", "decision", "pending", "approved", {"review_ms": invalid})
    data = report(env, batch)
    assert data["timed"] == 0 and data["median_ms"] is None and data["p95_ms"] is None
    assert data["approved"] == 7 and data["individual"] == 6


def test_active_and_archived_totals_are_separate_even_for_the_same_label(env):
    batch = "quality-spring-event"
    active = add(env, batch)
    archived = add(env, batch, archived=True)
    env["ui"].log(active, "ZZ", "decision", "pending", "approved", None)
    env["ui"].log(archived, "ZZ", "decision", "pending", "approved", {"bulk": True})
    assert report(env, batch)["individual"] == 1
    assert report(env, batch, archived=True)["bulk"] == 1


def test_quality_picker_lists_each_batch_once_and_matches_unbatched_totals(fresh):  # noqa: F811
    batch = "quality-late-arrivals"
    for _ in range(2):
        fresh.card(batch)
        earlier = fresh.card(batch, status="approved")
        fresh.ui.set_meta(earlier, batch=None, batch_label=None)
    fresh.ui.set_meta(fresh.card(batch + "-archive"), archived=1)
    choices = fresh.auth.quality_batches()
    assert all(set(o) == {"batch", "batch_label"} for o in choices)
    assert sum(o["batch"] == batch for o in choices) == 1
    assert sum(o["batch"] == "__none__" for o in choices) == 1
    assert not any(o["batch"] == batch + "-archive" for o in choices)
    assert fresh.auth.quality_report("__none__")["approved"] == 2
    archived = fresh.auth.quality_batches(archived=True)
    assert any(o["batch"] == batch + "-archive" for o in archived)
    assert not any(o["batch"] == batch for o in archived)


def test_timing_percentile_and_missing_or_redacted_history(fresh):  # noqa: F811
    for t in range(1, 21):
        cid = fresh.card("timings", status="approved")
        fresh.ui.log(cid, "RR", "decision", "pending", "approved", {"review_ms": 1_000 * t})
    for detail in ("obsolete", {"redacted": True, "bulk": True}):
        cid = fresh.card("timings", status="approved")
        fresh.ui.log(cid, "RR", "decision", "pending", "approved", detail)
    fresh.ui.log(123456, "RR", "decision", "pending", "approved", {"redacted": True})  # deleted card
    data = fresh.auth.quality_report()
    assert (data["approved"], data["individual"], data["bulk"]) == (22, 20, 0)
    assert (data["timed"], data["median_ms"], data["p95_ms"]) == (20, 10_500, 19_000)
