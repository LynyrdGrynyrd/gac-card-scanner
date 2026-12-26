"""Cards that still carry a "Check" (2026-12): a value copied to another card brings its mark along. Made-up people only."""

import json

import pytest
from test_dup_export import _ph
from test_speed import fresh  # noqa: F401 (fixtures)

LOW = {"confidence": {"emails": 0.5}}


def _v(fr, cid):
    return fr.ui.card_version(fr.store.get(cid))


# ---- a copied value brings its mark and its source
def _twins(fr, a, b):
    """Two photos of one person in one batch: a is kept, b is merged into it."""
    p = dict(first_name="Amber", last_name="Freemont", company="Center Group", phones=_ph(9001))
    p |= {"website": "center-group.example"}
    kept, copy_ = fr.card("b1", **(p | {"emails": []} | a)), fr.card("b1", **(p | b))
    return kept, copy_


def _merge(fr, copy_, kept):
    out = fr.ui.update(copy_, fr.req("RR"), {"merge_into": kept, "version": _v(fr, copy_)})
    assert isinstance(out, dict), out.body
    return fr.ui.card_route(kept, fr.req())


MAIL = {"emails": ["amberfreemont@center-group.example"]}


@pytest.mark.parametrize("src", [None, "ai"])
def test_a_merged_email_keeps_its_check(fresh, src):  # noqa: F811
    kept, copy_ = _twins(fresh, {}, MAIL | (LOW if src is None else {"confidence": {"emails": 0.95}}))
    if src:
        fresh.ui.set_meta(copy_, field_sources=json.dumps({"emails": src}))
    assert fresh.ui.card_route(copy_, fresh.req())["low"] == ["emails"]
    d = _merge(fresh, copy_, kept)
    assert d["card"]["fields"]["emails"] == MAIL["emails"] and d["low"] == ["emails"]
    assert d["sources"].get("emails") == src
    assert any("Hard to read: Email" in a["text"] for a in d["attention"])


def test_a_merged_email_nobody_doubts_brings_no_check(fresh):  # noqa: F811
    kept, copy_ = _twins(fresh, {"confidence": {"title": 0.9}}, MAIL | LOW)
    fresh.ui.set_meta(copy_, field_sources=json.dumps({"emails": "edited:RR"}))
    d = _merge(fresh, copy_, kept)
    assert d["card"]["fields"]["emails"] == MAIL["emails"] and d["low"] == []


def test_a_doubtful_second_email_marks_a_field_somebody_had_edited(fresh):  # noqa: F811
    kept, copy_ = _twins(fresh, {"emails": ["office@center-group.example"]}, MAIL | LOW)
    fresh.ui.set_meta(kept, field_sources=json.dumps({"emails": "edited:RR", "title": "edited:RR"}))
    d = _merge(fresh, copy_, kept)
    assert len(d["card"]["fields"]["emails"]) == 2 and d["low"] == ["emails"]
    assert d["sources"] == {"title": "edited:RR"}


def test_a_clear_second_email_leaves_the_mark_of_the_first(fresh):  # noqa: F811
    kept, copy_ = _twins(
        fresh, {"emails": ["office@center-group.example"]} | LOW, MAIL | {"confidence": {"emails": 0.95}}
    )
    d = _merge(fresh, copy_, kept)
    assert len(d["card"]["fields"]["emails"]) == 2 and d["low"] == ["emails"]


def test_the_back_of_a_card_brings_its_check(fresh):  # noqa: F811
    ui, store = fresh.ui, fresh.store
    cid = fresh.card("b1")
    back = {"address": "88 Mill St, Akron", "confidence": {"address": 0.5, "title": 0.95}, "needs_review": ["address"]}
    back |= {"title": "Buyer", "first_name": "", "last_name": "", "emails": [], "phones": []}
    store.update(cid, fields=store.get(cid)["fields"] | {"title": ""})
    r = {"fields": back, "text": "Buyer 88 Mill St, Akron"}
    out = ui._attach_back_write(cid, store.get(cid), r, "x_back.jpg", "AA", fresh.users["AA"])
    assert sorted(out["filled"]) == ["address", "title"]
    assert out["card"]["low"] == ["address"] and out["card"]["sources"] == {"address": "back", "title": "back"}
