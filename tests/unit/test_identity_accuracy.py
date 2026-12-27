"""Fictional cards for cross-checking identity and role evidence with the layout and second reader."""

import pytest

from app import parser


def test_keep_an_attached_ampersand_in_a_heading():
    for head in ("WILLOW &ASSOCIATES", "WILLOW& ASSOCIATES", "WILLOW & ASSOCIATES"):
        f = parser.parse(
            head + "\nMorgan Green\nDirector\nmg@willow.example",
            [{"text": head, "top": 0.05, "second": ["WILLOW & ASSOCIATES"]}],
        )
        assert f["company"].casefold() == "willow & associates"


def test_a_mixed_case_role_can_recover_its_word_boundary():
    line = "Attorneyat Law"
    f = parser.parse("Willow LLC\nMorgan Green\n" + line, [{"text": line, "second": ["Attorney at Law"]}])
    assert f["title"] == "Attorney at Law"
    assert parser._heading_spaces("Investments", ["Invest Mentors"]) == "Investments"


def test_a_leading_job_phrase_is_not_a_first_and_last_name():
    f = parser.parse("Willow LLC\nVice President, Regional Sales\ninfo@willow.example")
    assert not f["first_name"] and not f["last_name"]
    assert f["title"] == "Vice President, Regional Sales"


def test_a_dropped_double_letter_in_an_organization_label():
    def read(other):
        s = "Ofice of Student Affairs"
        return parser.parse(
            "Willow College\nMorgan Green\nDirector\n" + s,
            [{"text": s, "second": [other]}],
        )

    f = read("Office of Student Affairs")
    assert f["department"] == "Office of Student Affairs" and f["title"] == "Director"
    assert f["confidence"]["department"] < 0.6
    for other in ("Office of Public Affairs", "", "Officer of Student Affairs"):
        assert read(other)["department"] != "Office of Student Affairs"


def _read(name, login, *readings):
    return parser.parse(
        f"Maple Glen LLC\n{name}\nAccount Executive\n{login}@mapleglen.example",
        [{"text": name, "second": list(readings)}],
    )


def _identity(f):
    return f["first_name"], f["last_name"], f["credentials"]


@pytest.mark.parametrize(
    "first,second,login,want",
    [
        ("Rachei Shaw", "Rachel Shaw", "rachel.shaw", ("Rachel", "Shaw", "")),
        ("ANNAEVANS", "ANNA EVANS", "anna_evans", ("Anna", "Evans", "")),
        ("ELIZABETHFRY, CPA", "Elizabeth Fry, CPA", "elizabeth.fry", ("Elizabeth", "Fry", "CPA")),
        ("DOM1NIC KIM", "DOMINIC KIM", "dominic.kim", ("Dominic", "Kim", "")),
    ],
)
def test_complete_mailbox_and_independent_reading_support_a_name(first, second, login, want):
    f = _read(first, login, second)
    assert _identity(f) == want
    assert f["confidence"]["name"] < 0.6 and "name" in f["needs_review"]
    assert f["company"] == "Maple Glen LLC" and f["title"] == "Account Executive"


@pytest.mark.parametrize(
    "line,login,second",
    [
        ("Elena Rose", "elena.rose", "Elisa Rose"),
        ("Steven Marks", "steve.marks", "Steve Marks"),
        ("Dana Cole", "dan.cole", "Dan Cole"),
        ("José Ruiz", "jose.ruiz", "Jose Ruiz"),
        ("Mary Ann Avery", "mary.avery", "Mary Avery"),
        ("Rachei Shaw", "rachel.shaw", ""),
        ("Rachei Shaw", "rshaw", "Rachel Shaw"),
        ("Rachei Shaw", "rachel.shaw2", "Rachel Shaw"),
        ("Rachei Shaw", "rachel.shaw", "Rebecca Shaw"),
    ],
)
def test_email_or_second_pass_alone_does_not_rewrite_a_name(line, login, second):
    f = _read(line, login, second)
    assert f"{f['first_name']} {f['last_name']}" == line


def test_two_personal_logins_are_ambiguous_and_contact_labels_are_not_surnames():
    f = _read("Rachei Shaw", "rachel.shaw@example.org\nrichard.shaw", "Rachel Shaw")
    assert f["first_name"] == "Rachei"
    f = parser.parse("Dana\nOffice\nTel 330\nMobile\nEmail")
    assert f["last_name"] != "Office"


def test_a_single_letter_detached_from_a_surname_needs_email_evidence_and_a_check():
    for login in ("aslater", "anya.slater"):
        f = _read("Anya S later, CPA", login)
        assert _identity(f) == ("Anya", "Slater", "CPA") and "name" in f["needs_review"]
    for name in ("Anya S Later", "Anya S. Later"):
        assert _identity(_read(name, "aslater")) == ("Anya", "Later", "")
    assert _read("Anya S later", "office")["last_name"] != "Slater"


def test_independent_agreement_on_the_surname_outweighs_a_conflicting_login():
    f = _read("Olivia Wells, MBA", "olivia.welis", "Olivia Wells, M.B.A.")
    assert _identity(f) == ("Olivia", "Wells", "MBA")
    assert {"name", "emails"} <= set(f["needs_review"])
    # Agreement must be on the whole printed surname, not a substring.
    f = _read("Sara Brovne", "sara.browne", "Sara Brovnell")
    assert f["last_name"] == "Browne" and "name" in f["needs_review"]


def test_credential_attached_to_surname_needs_both_reading_and_login():
    f = _read("Alex LaneEs.", "alane", "Alex Lane, Esq.")
    assert _identity(f) == ("Alex", "Lane", "Esq.") and "name" in f["needs_review"]
    assert not _read("Alex LaneEs.", "office", "Alex Lane, Esq.")["credentials"]
    assert not _read("Alex LaneEs.", "alane", "Alex Lane, MBA")["credentials"]


def test_layout_heading_spacing_never_changes_letters_or_splits_a_typographic_brand():
    f = parser.parse(
        "RIVER BENDACCOUNTSERVICES\nSam Woods\nSALESCOORDINATOR\nswoods@riverbend.example",
        [
            {"text": "RIVER BENDACCOUNTSERVICES", "second": ["RIVER BEND ACCOUNT SERVICES"]},
            {"text": "SALESCOORDINATOR", "second": ["SALES COORDINATOR"]},
        ],
    )
    assert f["company"] == "River Bend Account Services" and f["title"] == "Sales Coordinator"
    for alt in ("RIVER BANK SERVICES", "R I V E R B E N D"):
        f = parser.parse(
            "RIVERBEND\nSam Woods\nOwner\nswoods@riverbend.example",
            [{"text": "RIVERBEND", "second": [alt]}],
        )
        assert f["company"] == "Riverbend"


def test_a_broken_site_cannot_outrank_the_printed_employer():
    f = parser.parse(
        "RIVER BENDACCOUNTSERVICES\nSam Woods\nOwner\nwww.riverbendorg\nswoods@riverbend.org",
        [{"text": "RIVER BENDACCOUNTSERVICES", "second": ["RIVER BEND ACCOUNT SERVICES"]}],
    )
    assert f["company"] == "River Bend Account Services"


def _job(role, unit, employer="Rill Bridge LLC", email="swoods@rillbridge.example", meta=None):
    return parser.parse("\n".join(filter(None, (employer, "Sam Woods", role, unit, email))), meta)


@pytest.mark.parametrize("unit", ["Human Resources", "Member Services", "Community Outreach", "Bureau of Planning"])
def test_a_standalone_unit_after_a_role_has_its_own_field_and_a_check(unit):
    f = _job("Senior Analyst", unit)
    assert (f["title"], f["department"], f["company"]) == ("Senior Analyst", unit, "Rill Bridge LLC")
    assert "department" in f["needs_review"]


@pytest.mark.parametrize("role", ["Department Manager", "Director, Office of Grants", "Dean of the College of Nursing"])
def test_a_job_naming_a_unit_is_still_a_title(role):
    f = _job(role, "")
    assert (f["title"], f["department"]) == (role, "")


def test_a_named_office_can_refer_to_another_role():
    f = _job("Assistant", "Office of the President")
    assert (f["title"], f["department"]) == ("Assistant", "Office of the President")


def test_a_wrapped_title_does_not_become_a_department():
    for unit in ("Human Resources", "Client Services"):
        f = _job("Director of", unit)
        assert (f["title"], f["department"]) == (f"Director of {unit}", "")
    f = _job("Founder", "Board Member")
    assert f["title"] == "Founder, Board Member" and not f["department"]


def test_a_department_needs_an_independent_employer_and_adjacent_role():
    f = _job("Senior Analyst", "Summit Services", "", "swoods@summitservices.example")
    assert f["company"] == "Summit Services" and not f["department"]
    f = _job(
        "Senior Analyst",
        "Member Services",
        meta=[{"text": "Member Services", "col": 1}, {"text": "Senior Analyst", "col": 0}],
    )
    assert not f["department"]
    for line in ("Atlanta Services LLC", "Programs Director", "Our Team Cares", "Public Relations", "Vice President"):
        f = _job("Director", line, "Rill Bridge LLC", "swoods@publicrelations.example")
        assert not f["department"]
