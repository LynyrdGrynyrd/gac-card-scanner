"""Resolve a damaged contact line only from the card's own readings."""

import pytest

from app import email_evidence, ocr, pipeline, qr


def line(text, *other):
    return {"text": text, "readings": [*other] if other else [text, text]}


@pytest.fixture
def scan(monkeypatch):
    def run(*contacts, codes=(), company="Birchwood Services", name="Nina Sanchez"):
        text = "\n".join([company, name, "Sales Manager", *(l["text"] for l in contacts)])
        page = {"engine": "test", "text": text, "lines": list(contacts)}
        monkeypatch.setattr(ocr, "run_ocr", lambda photo, engine: page)
        monkeypatch.setattr(qr, "decode", lambda photo: list(codes))
        return pipeline.scan(b"", use_vlm=False)["fields"]

    return run


def test_lost_website_after_an_email_with_a_misread_at_sign(scan):
    f = scan(line("nsanchezabirchwood.org"), line("www.birchwood.org"))
    assert f["emails"] == ["nsanchez@birchwood.org"]
    assert f["website"] == "www.birchwood.org"
    assert {"emails", "website"} <= set(f["needs_review"])


def test_restore_only_the_printed_host_preserving_its_path(scan):
    web = line("https://birch wood.org/events", "https://birchwood.org/events", "https://birch wood.org/events")
    f = scan(line("nina@birchwood.org"), web)
    assert f["website"] == "https://birchwood.org/events"
    assert f["confidence"]["website"] < 0.6


def test_only_an_explicit_printed_website_can_supply_the_url(scan):
    assert not scan(line("nina@birchwood.org"))["website"]
    web = line("www.birch wood.org", "www.birchwood.org", "www.birch wood.org")
    f = scan(line("nina@birchwood.org"), line("www.wood.org"), web)
    assert f["website"] == "www.wood.org", "two printed URLs must not be merged"
    code = "BEGIN:VCARD\nFN:Nina Sanchez\nURL:https://shop.example.org\nEND:VCARD"
    f = scan(line("nina@birchwood.org"), web, codes=[code])
    assert f["website"] == "https://shop.example.org"


@pytest.mark.parametrize("text", ["Visit wood.org", "Address: wood.org", "www.wood.org", "birch wood.org", "@wood.org"])
def test_never_attach_prose_to_a_domain(scan, text):
    f = scan(line("nina@birchwood.org"), line(text))
    assert "birchwood.org" not in f["website"]


def test_a_split_inside_the_login_does_not_lose_its_first_half(scan):
    mail = "ninasanchez@birchwood.org"
    f = scan(line("nina sanchez@birchwood.org", mail, "nina sanchez@birchwood.org", mail), line("www.birchwood.org"))
    assert f["emails"] == [mail]
    assert "emails" in f["needs_review"]
    assert f["email_evidence"][0]["readings"] == [mail, "nina sanchez@birchwood.org"]


def test_do_not_combine_a_label_with_the_printed_mailbox(scan):
    mail = "emailsanchez@birchwood.org"
    f = scan(line("Email sanchez@birchwood.org", mail, "Email sanchez@birchwood.org", mail), line("www.birchwood.org"))
    assert f["emails"] == ["sanchez@birchwood.org"]


def test_restore_a_split_initial_and_surname_only_from_two_intact_reads():
    addr = "nsanchez@birchwood.org"
    short = "z@birchwood.org"
    name = {"text": "Nina Sanchez", "second": ["Nina Sanchez"]}
    website = line("www.birchwood.org")
    split = line("nsanche z@birchwood.org", addr, "nsa z@birchwood org")

    def restore(full, crop):
        f = dict(first_name="Nina", last_name="Sanchez", emails=[short], confidence={"emails": 0.95})
        email_evidence.apply(f, full, crop, "\n".join(x["text"] for x in full))
        return f

    fixed = restore([name, split, website], [split])
    assert fixed["emails"] == [addr] and "emails" in fixed["needs_review"]
    assert restore([name, split, website], [])["emails"] == [short]
    assert restore([name, split], [split])["emails"] == [short]
    assert restore([split, website], [split])["emails"] == [short]
    # A separate line confirms the shorter mailbox in its own right. Keep both.
    assert restore([name, split, website, line(short)], [split])["emails"] == [short, addr]


def test_a_reader_can_lose_the_middle_of_a_name_in_a_guessed_mailbox(scan):
    damaged = line("nina .sanchezesanchz.org", "nina.sanchezesanchz.org", "nina sanchez esanchz org")
    f = scan(damaged, line("www.sanchez.org"), company="Sanchez Services")
    assert f["emails"] == ["nina.sanchez@sanchez.org"]
    assert "emails" in f["needs_review"]


def test_never_reconstruct_from_the_name_and_domain_alone(scan):
    f = scan(line("www.birchwood.org"))
    assert f["emails"] == []
    f = scan(line("nina.s@anchezebirchwood.org"), line("www.birchwood.org"))
    assert f["emails"] == ["nina.s@anchezebirchwood.org"]


def test_harmless_spaces_around_punctuation_do_not_create_a_dispute(scan):
    mail = "nina.sanchez@birchwood.org"
    f = scan(line(mail, mail, "nina. sanchez@birchwood.org", mail))
    assert f["emails"] == [mail]
    assert not f.get("email_evidence") and "emails" not in f["needs_review"]
    f = scan(line(mail, mail, "ninasanchez@birchwood.org", mail))
    assert f["emails"] == [mail] and "emails" in f["needs_review"]


def test_at_sign_on_second_read_confirms_boundary_of_guessed_address(scan):
    damaged = line("nina.sanchezbirchw0od.org", "nina.sanchezbirchw0od.org", "nina sanchez@birchwod org")
    f = scan(damaged, line("birchwood.org"))
    assert f["emails"] == ["nina.sanchez@birchwood.org"] and "emails" in f["needs_review"]


@pytest.mark.parametrize("company", ["Independent Studio", ""])
def test_guessed_login_requires_a_matching_company(scan, company):
    f = scan(line("nina.sanchezebirchw0od.org"), line("www.birchwood.org"), company=company)
    assert "nina.sanchez@birchwood.org" not in f["emails"]


def test_www_boundary_requires_a_separate_reading(scan):
    text = "wwwbirchwood.org"
    f = scan(line("nina@birchwood.org"), line(text, text, "www birchwood.org"))
    assert f["website"] == "www.birchwood.org" and "website" in f["needs_review"]
    f = scan(line("nina@birchwood.org"), line(text, text, text))
    assert f["website"] == text


def test_a_long_unconfirmed_host_starting_with_a_name_may_be_a_mailbox(scan):
    value = "perri.jonesegrve.org"
    f = scan({"text": value, "second": ["|"]}, name="Perry Jones")
    assert f["website"] == value and "website" in f["needs_review"]
    for site in [value, "perry.jones.org", "www.jonesegrve.org"]:
        f = scan({"text": site, "second": [site]}, name="Perry Jones")
        assert f["website"] == site and "website" not in f["needs_review"]


@pytest.mark.parametrize(
    "second_name,other,adopt",
    [
        ("Nina Alvarez", "nina.alvarez@birchwood.org", True),
        ("Nina Aivarez", "nina.alvarez@birchwood.org", False),
        ("Nina Alvarez", "nina.alvarez@birchwo0d.org", False),
        ("Nina Alvarez", "ninaalvarez@birchwood.org", False),
    ],
)
def test_resolve_two_email_spellings_only_with_an_independent_name(second_name, other, adopt):
    original = "nina.aivarez@birchwood.org"
    full = [{"text": "Nina Alvarez", "second": [second_name]}, line(original, original, "nina. aivarez©birchwood.org")]
    crop = [line(other, other, "nina a lva rez©birch wood org")]
    fields = {"first_name": "Nina", "last_name": "Alvarez", "emails": [original], "confidence": {"emails": 0.95}}
    email_evidence.apply(fields, full, crop, original)
    assert fields["emails"] == ([other] if adopt else [original])
    assert "emails" in fields["needs_review"]


def test_a_mangled_mailbox_is_not_a_second_website():
    # The crop saw www. On the first line a reader saw @ where the parser saw a letter.
    fields = {"emails": ["admin@birchwood.org"], "website": "adminabirchwood.org", "confidence": {}}
    site = line("www.birchwood.org")
    mailbox = line("adminabirchwood.org", "adminabirchwood.org", "admin@birchwood org")
    email_evidence.restore_website(fields, [mailbox], [site])
    assert fields["website"] == "www.birchwood.org" and fields["confidence"]["website"] < 0.6
    fields["website"] = "adminabirchwood.org"
    email_evidence.restore_website(fields, [line("adminabirchwood.org")], [site])
    assert fields["website"] == "adminabirchwood.org"


def test_a_domain_seen_only_in_a_code_cannot_move_a_missing_at_sign():
    damaged = "nina.sanchezebirchw0od.org"
    guess = "nina.s@nchezebirchw0od.org"
    fields = {
        "first_name": "Nina",
        "last_name": "Sanchez",
        "company": "Birchwood Services",
        "emails": [guess],
        "website": "birchwood.org",
        "confidence": {"emails": 0.5},
    }
    email_evidence.apply(fields, [line(damaged)], [], damaged)
    assert fields["emails"] == [guess]


def test_neither_missing_dot_nor_known_ending_alone_supplies_a_website(scan):
    f = scan(line("wwwbirchwood org"), line("nsanchez abirchwood org"))
    assert not f["website"] and not f["emails"]


def test_an_explicit_website_with_the_last_dot_lost_needs_a_second_source(scan):
    website = line("www.birchwoodorg")
    email = line("nsanchez@birchwood.org")
    f = scan(email, website)
    assert f["website"] == "www.birchwood.org" and f["confidence"]["website"] < 0.6
    assert not scan(website)["website"]
    assert not scan(email, website, company="Willow Products")["website"]
    assert not scan(email, line("www.birchwoodorg", "www.birchwoodorg", "www.birchw0odorg"))["website"]
    assert not scan(email, line("birchwoodorg"))["website"]
    assert not scan(line("sam@gmail.com"), line("www.gmailcom"), company="Gmail Sales")["website"]
    assert scan(email, website, line("www.willow.org"))["website"] == "www.willow.org"


def test_readers_cannot_corroborate_a_name_from_a_mailbox_alone():
    old = "nina.aivarez@birchwood.org"
    other = "nina.alvarez@birchwood.org"
    full = [line(old, old, "nina aivarez©birch wood org")]
    crop = [line(other, other, "nina alvarez©birch wood org")]
    dubious = {"text": "nina alvarez@service.org", "second": ["Nina Alvarez@service.org"]}
    fields = {"first_name": "Nina", "last_name": "Alvarez", "emails": [old], "confidence": {"emails": 0.95}}
    email_evidence.apply(fields, [dubious, *full], crop, old)
    assert fields["emails"] == [old] and "emails" in fields["needs_review"]
