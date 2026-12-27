"""Review-only ranking must ground every alternative in the pictured card."""

import copy
import json

import pytest

from app import review_suggestions as review


def _mail(*reads):
    return {"text": reads[0], "readings": list(reads), "box": [0.1, 0.2, 0.8, 0.06]}


def _lines(first="Orchid", second="Supply", **change):
    return [
        {"text": first, "box": [0.1, 0.1, 0.5, 0.07], "col": 0},
        dict({"text": second, "box": [0.1, 0.19, 0.45, 0.07], "col": 0}, **change),
    ]


def test_review_proposes_a_complete_reading_without_mutating_any_input():
    f = {
        "first_name": "Sam",
        "last_name": "North",
        "emails": ["sam.n0rth@orchid.example.com"],
        "website": "www.orchid.example.com",
        "needs_review": ["emails"],
    }
    a = "sam.north@orchid.example.com"
    lines = [_mail(f["emails"][0], a, a)]
    before = copy.deepcopy((f, lines))
    (item,) = review.suggest(f, lines)
    assert item["field"] == "emails" and item["source"] == "email" and item["value"] == a
    assert item["box"] == lines[0]["box"] and item["reason"]
    assert "confidence" not in item and "score" not in item
    assert json.loads(json.dumps(item)) == item
    assert (f, lines) == before
    assert review.suggest(f, lines, skip={"emails"}) == []


@pytest.mark.parametrize(
    "value",
    [
        "sam.north @orchid.example.com",
        "sam. north@orchid.example.com",
        "sam..north@orchid.example.com",
        "person@@orchid.example.com",
        "@handle",
        "sam@invalid",
        "someone@-orchid.example.com",
        "a@orchid.example.com other@orchid.example.com",
        "junk\nsam@orchid.example.com",
        "sam@orchid.example.com/secret",
    ],
)
def test_no_partial_addresses_or_stitching(value):
    f = {"website": "orchid.example.com"}
    assert not list(review._emails(f, [_mail(value, value, value)]))


def test_no_duplicate_case_variants_and_no_multiple_address_replacements():
    a = "mail@bank.example.com"
    b = "info@bank.example.com"
    lines = [_mail(a, a, a)]
    assert not review.suggest({"emails": [a.upper()], "needs_review": ["emails"]}, lines)
    assert not review.suggest({"emails": [b, "work@bank.example.com"], "needs_review": ["emails"]}, lines)
    assert not review.suggest({"emails": [b], "confidence": {"emails": 0.95}}, lines)
    assert [x["value"] for x in review.suggest({}, lines * 2)] == [a]


def test_two_lines_are_combined_for_a_domain_backed_partial_company():
    f = {"company": "Orchid", "website": "www.orchid.example.com", "confidence": {"company": 0.9}}
    lines = _lines()
    (c,) = review.suggest(f, lines)
    assert c["field"] == "company" and c["value"] == "Orchid Supply"
    assert c["source"] == "adjacent" and c["box"] == [0.1, 0.1, 0.5, 0.16]
    assert review.suggest(f, lines, skip={"company"}) == []
    assert review.suggest(dict(f, company="Different Employer"), lines) == []
    assert review.suggest(dict(f, company="ORCHID SUPPLY"), lines) == []


@pytest.mark.parametrize(
    "change",
    [
        {"col": 1},
        {"box": None},
        {"box": [0.8, 0.19, 0.15, 0.06]},
        {"box": [0.1, 0.7, 0.4, 0.07]},
        {"box": [0.1, 0.2, -0.2, 0.15]},
    ],
)
def test_no_join_across_columns_or_gaps(change):
    assert not any(c.source == "adjacent" for c in review._companies({}, _lines(**change)))


@pytest.mark.parametrize(
    "text",
    [
        "Service with heart",
        "Sam North",
        "Senior Analyst",
        "Member Success",
        "John@orchid.example.com",
        "555-0101",
        "Your success matters",
    ],
)
def test_no_appending_contact_details_or_taglines(text):
    f = dict(
        first_name="Sam",
        last_name="North",
        department="Member Success",
        company="Orchid",
        needs_review=["company"],
        website="orchid.example.com",
    )
    assert not review.suggest(f, _lines(second=text))


def test_fits_have_exactly_one_weight_per_feature_and_an_intercept():
    a = "sam@orchid.example.com"
    lines = _lines() + [_mail(a, a)]
    emails = list(review._emails({}, lines))
    firms = list(review._companies({}, lines))
    assert emails and {c.source for c in firms} == {"line", "adjacent"}
    for candidates, weights in [(emails, review._review_weights.EMAIL), (firms, review._review_weights.COMPANY)]:
        for c in candidates:
            assert len(c.features) + 1 == len(weights)
            assert 0 < review._score(c, weights) < 1


def test_no_lines_and_confident_company_are_left_alone():
    assert review.suggest({}, None) == []
    assert review.suggest({}, []) == []
    assert not review.suggest({"company": "Orchid Supply", "confidence": {"company": 0.99}}, _lines())


def test_independent_company_candidate_keeps_the_original_printed_words():
    f = {"website": "orchid.example.com"}
    lines = [{"text": "ORCHID SUPPLY", "box": [0.1, 0.3, 0.3, 0.1], "rel_h": 1.4}]
    (c,) = review.suggest(f, lines)
    assert c["source"] == "line"
    assert c["value"] == "ORCHID SUPPLY"
    assert c["box"] == lines[0]["box"]


@pytest.mark.parametrize(
    ("original", "changed"),
    [
        ("office@orchid.example.com", "0ffice@orchid.example.com"),
        ("sam.north@orchid.example.com", "sam.n0rth@orchid.example.com"),
        ("sam.north@orchid.example.com", "sam.north@orchid.exarnple.com"),
    ],
)
def test_repeated_misread_does_not_displace_a_supported_mailbox(original, changed):
    f = {"first_name": "Sam", "last_name": "North", "emails": [original], "needs_review": ["emails"]}
    assert not review.suggest(f, [_mail(changed, changed, changed)])


def test_a_repeated_mailbox_keeps_the_printed_spelling():
    line = _mail(
        "Email: Quinn.North@orchid.example.com", "quinn.north@orchid.example.com", "Quinn.North@orchid.example.com"
    )
    (item,) = review.suggest({}, [line])
    assert item["value"] == "Quinn.North@orchid.example.com"


def test_only_two_different_mailboxes_are_proposed():
    lines = [_mail(a, a, a) for a in ["one@oak.example.com", "two@oak.example.com", "three@oak.example.com"]]
    result = review.suggest({}, lines)
    assert len({s["value"] for s in result}) == 2


def test_standard_scan_never_runs_the_ranker_and_qr_fields_are_protected(monkeypatch):
    from app import pipeline

    seen = []
    actual = review.suggest

    def suggest(f, lines, *, skip):
        seen.append(skip)
        return actual(f, lines, skip=skip)

    monkeypatch.setattr(review, "suggest", suggest)
    monkeypatch.setattr(
        pipeline.ocr, "run_ocr", lambda *args: {"engine": "sample", "text": "Orchid\nSupply", "lines": _lines()}
    )
    monkeypatch.setattr(
        pipeline.qr,
        "decode",
        lambda data: [
            "BEGIN:VCARD\nVERSION:3.0\nN:North;Sam;;;\nFN:Sam North\nORG:Orchid\nEMAIL:sam@orchid.example.com\nEND:VCARD"
        ],
    )
    original = pipeline.scan(b"", use_vlm=False)
    assert not seen
    assert "suggestions" not in original
    result = pipeline.scan(b"", use_vlm=False, review=True)
    assert len(seen) == 1 and {"company", "emails"} <= seen[0]
    assert result == {"suggestions": []}
