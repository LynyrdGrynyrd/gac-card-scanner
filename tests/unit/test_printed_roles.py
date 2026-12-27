"""Keep employer labels and sales copy from occupying a missing job title."""

import pytest

from app import parser


@pytest.mark.parametrize("support", ["mira@oaklantern.com", "www.oak-lantern.com"])
def test_domain_supported_employer_after_person_is_not_a_title(support):
    f = parser.parse(f"Mira Woods\nOak Lantern\n{support}")
    assert f["company"] == "Oak Lantern"
    assert f["title"] == ""


@pytest.mark.parametrize("title", ["Designer", "Health Coach", "Auctioneer"])
def test_a_real_role_or_a_personal_mailbox_is_not_company_evidence(title):
    mailbox = title.replace(" ", "").lower()
    mail = f"{mailbox}@gmail.com" if title == "Auctioneer" else f"mira@{mailbox}.com"
    f = parser.parse(f"Mira Woods\n{title}\n{mail}")
    assert f["title"] == title


@pytest.mark.parametrize("copy", ["We Deliver More", "Care For Your Family", "Your Future Starts Here"])
def test_promotional_copy_does_not_fill_or_extend_the_job(copy):
    for role in ("", "Sales Director"):
        text = "\n".join(filter(None, ("Oak Lantern LLC", "Mira Woods", role, copy, "mira@oaklantern.com")))
        f = parser.parse(text)
        assert (f["title"], f["company"]) == (role, "Oak Lantern LLC")


def test_title_can_wrap_into_a_real_role():
    f = parser.parse("Oak Lantern LLC\nMira Woods\nDirector of\nCustomer Success\nmira@oaklantern.com")
    assert f["title"] == "Director of Customer Success"


def test_distinct_heading_with_unambiguous_job_above_name():
    head = "District Coordinator"
    f = parser.parse(
        f"{head}\n\nMira Woods\n\nOak Lantern LLC\nmira@oaklantern.com",
        [
            {"text": head, "top": 0.04, "rel_h": 1.0, "col": 0},
            {"text": "Mira Woods", "top": 0.22, "rel_h": 1.5, "col": 0},
        ],
    )
    assert f["title"] == head and f["company"] == "Oak Lantern LLC"
    assert "title" in f["needs_review"]


def test_title_search_does_not_claim_business_headings():
    for label in ("Manager Training Group", "Marketing", "The Travel Agent Company"):
        f = parser.parse(f"{label}\n\nMira Woods\n\nmira@oaklantern.com", [{"text": label, "top": 0.03, "rel_h": 1.9}])
        assert not f["title"]


@pytest.mark.parametrize(
    "job", ["Environmental Scientist", "Purchasing Buyer", "Senior Surveyor", "Finance Researcher"]
)
def test_role_after_a_gap_gets_a_check_when_the_name_and_job_are_separate(job):
    f = parser.parse(f"Mira Woods\n\n{job}\n\nOak Lantern LLC\nmira@oaklantern.com")
    assert f["title"] == job and f["company"] == "Oak Lantern LLC"
    assert "title" in f["needs_review"]


def test_job_words_in_other_contexts_are_not_a_role():
    for words in (
        "Science for Every Researcher",
        "Harbor Scientist LLC",
        "Call our investigator",
        "Economist Publishing",
    ):
        f = parser.parse(f"Mira Woods\n\n{words}\n\nmira@oaklantern.com")
        assert f["title"] == ""


def test_role_candidate_in_a_different_column_stays_out():
    f = parser.parse(
        "Mira Woods\n\nStaff Economist\n\nmira@oaklantern.com",
        [{"text": "Mira Woods", "col": 0}, {"text": "Staff Economist", "col": 1}],
    )
    assert f["title"] == ""


def test_discarded_promotional_heading_does_not_become_an_employer():
    s = "We Deliver More"
    f = parser.parse(f"Mira Woods\n{s}\nmira@oaklantern.com", [{"text": s, "top": 0.16, "rel_h": 1.2}])
    assert (f["title"], f["company"]) == ("", "")


def test_domain_can_confirm_a_brand_with_a_pronoun():
    f = parser.parse("Mira Woods\nYour Next Chapter\nmira@yournextchapter.com")
    assert (f["title"], f["company"]) == ("", "Your Next Chapter")
