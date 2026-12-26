"""Audit 2026-10 (Codex F10): merge.merge() is pure; it never edits the caller's fields (shared phone list/dicts)."""

import copy

import pytest
from app import merge


def _fields():
    return {
        "first_name": "Mary",
        "last_name": "Jones",
        "title": "Sales Manager",
        "company": "Acme Widgets Inc",
        "department": "",
        "emails": ["mjones@acmewidgets.com"],
        "website": "acmewidgets.com",
        "address": "",
        "social": [],
        "phones": [{"type": "work", "number": "330-555-0101", "valid": True}],
        "confidence": {"name": 0.9, "phones": 0.9, "emails": 0.95},
        "needs_review": [],
    }


OCR = "Mary Jones\nSales Manager\nAcme Widgets Inc\nC 330-555-0101\nF 330-555-0102\nmjones@acmewidgets.com\nacmewidgets.com"


def test_merge_does_not_mutate_input():
    f = _fields()
    before = copy.deepcopy(f)
    v = {
        "first_name": "Mary",
        "last_name": "Jones",
        "phones": [{"type": "mobile", "number": "330-555-0101"}, {"type": "fax", "number": "330-555-0102"}],
    }
    g = merge.merge(f, v, OCR)
    assert f == before, "the input fields were edited in place"
    assert g["phones"] is not f["phones"]


def test_phone_type_correction_is_a_visible_difference():
    f = _fields()
    g = merge.merge(f, {"phones": [{"type": "mobile", "number": "(330) 555-0101"}]}, OCR)
    assert f["phones"][0]["type"] == "work" and g["phones"][0]["type"] == "mobile"
    assert g.get("vlm_fields", {}).get("phone_types") == "vlm"
    assert f["phones"] != g["phones"]  # ui's diff (old vs merged) can now see the AI's phone suggestion


def test_vlm_added_phone_not_appended_to_input():
    f = _fields()
    g = merge.merge(f, {"phones": [{"type": "fax", "number": "330-555-0102"}]}, OCR)
    assert len(f["phones"]) == 1 and len(g["phones"]) == 2


# ---- 2026-12, found with the real model
BAKERY = "Zoltan Orosz\nHead Baker\nNorthside Bakehouse\nnorthsidebakehouse.com\nOffice 330-555-0123\nCell 234.555.0123"


def _bakery(**kw):
    return {
        "first_name": "Zoltan",
        "last_name": "Orosz",
        "company": "Northside Bakehouse",
        "emails": [],
        "phones": [{"type": "work", "number": "330-555-0123", "valid": True}],
        "confidence": {"name": 0.9, "company": 0.7, "phones": 0.9},
    } | kw


@pytest.mark.parametrize(
    "said", ["northsidebakehouse.com", "www.NorthsideBakehouse.com", "https://northsidebakehouse.com/"]
)
def test_a_web_address_never_replaces_the_company_name(said):
    for conf in (0.7, 0.4):
        g = merge.merge(_bakery(confidence={"company": conf}), {"company": said}, BAKERY)
        assert g["company"] == "Northside Bakehouse" and "company" not in g["vlm_fields"]
    assert merge.merge(_bakery(company=""), {"company": said}, BAKERY)["company"], "with nothing else it still helps"
    longer = merge.merge(_bakery(company="Northside"), {"company": "Northside Bakehouse"}, BAKERY)
    assert longer["company"] == "Northside Bakehouse"


def test_office_and_cell_with_the_same_last_seven_digits_stay_apart():
    v = {"phones": [{"type": "work", "number": "330-555-0123"}, {"type": "mobile", "number": "234-555-0123"}]}
    both = [{"type": "work", "number": "330-555-0123"}, {"type": "work", "number": "234-555-0123"}]
    kinds = lambda g: [(p["type"], p["number"]) for p in g["phones"]]
    want = [("work", "330-555-0123"), ("mobile", "234-555-0123")]
    assert kinds(merge.merge(_bakery(phones=both), v, BAKERY)) == want, "the office number became a cell number too"
    assert kinds(merge.merge(_bakery(), v, BAKERY)) == want, "the number the rules missed was dropped"


def test_a_misread_area_code_is_not_another_phone():
    v = {"phones": [{"type": "mobile", "number": "+1 380-555-0123"}]}
    f = _bakery()
    g = merge.merge(f, v, BAKERY)
    assert g["phones"] == f["phones"]
    merge.mark_disputed(g, v)
    assert "phones" in g["needs_review"]
    # without an area code on one side it is the same number, and an extension is not part of it
    for n in ("555-0123", "(330) 555-0123 ext. 12", "+1 330 555 0123"):
        g = merge.merge(f, {"phones": [{"type": "mobile", "number": n}]}, BAKERY)
        assert [(p["type"], p["number"]) for p in g["phones"]] == [("mobile", "330-555-0123")], n


def test_an_invented_common_name_does_not_replace_a_rare_one():
    f = _bakery()
    for first, last in (("John", "Smith"), ("Milton", "Ross")):
        g = merge.merge(f, {"first_name": first, "last_name": last}, BAKERY)
        assert (g["first_name"], g["last_name"]) == ("Zoltan", "Orosz")
        assert "name" in g["needs_review"], "the AI read another name: still a Check"
    # what the point is there for: repairing a misread first name
    g = merge.merge(
        _bakery(first_name="Jobn", last_name="Smith"), {"first_name": "John", "last_name": "Smith"}, "Jobn Smith"
    )
    assert (g["first_name"], g["last_name"]) == ("John", "Smith")
