"""Contact rows in business cards. The scanner must keep numbers separate and never dial a ZIP."""

import pytest

from app import address_evidence, mctrade_export, parser


def card(text):
    return parser.parse("Casey Gray\nGray Consulting LLC\n" + text)


def phones(text):
    return [(p["type"], p["number"]) for p in card(text)["phones"]]


@pytest.mark.parametrize("number", ["330-555-0118", "(330) 555-0118", "330/555-0118", "+1 330 555 0118"])
@pytest.mark.parametrize("postal", ["OH 44308", "OH 44308-2145"])
def test_postal_code_never_becomes_a_phone_prefix(number, postal):
    address = "12 Stone Rd, Akron, " + postal
    f = card(address + " " + number)
    assert f["address"] == address
    assert [(p["number"], p["valid"]) for p in f["phones"]] == [(number, True)]


@pytest.mark.parametrize("sep", [" ", " / ", "/"])
def test_distinct_numbers_in_a_single_row(sep):
    assert phones("Tel: (614) 555-0187" + sep + "330.555.0143 x407") == [
        ("work", "(614) 555-0187"),
        ("work", "330.555.0143 x407"),
    ]


def test_label_for_the_second_phone_does_not_change_the_first():
    assert phones("216-555-0137 / F: 216-555-0195") == [("work", "216-555-0137"), ("fax", "216-555-0195")]
    assert phones("216-555-0137 Ext. 92 Mobile: 330-555-0195") == [
        ("work", "216-555-0137 Ext. 92"),
        ("mobile", "330-555-0195"),
    ]
    assert phones("216-555-0137 (Fax)") == [("fax", "216-555-0137")]
    assert phones("+44 20 7946 0958") == [("work", "+44 20 7946 0958")]


def test_extension_is_retained_even_when_a_shorter_copy_appears_first():
    for sequence in ("216-555-0103\n216-555-0103 x91", "216-555-0103 x91\n216-555-0103"):
        assert phones(sequence) == [("work", "216-555-0103 x91")]


def test_short_cell_label_and_distinct_call_verb():
    for label in ("Cel", "CEL.", "Cel:", "Cel\n"):
        assert phones(label + " 330-555-0104") == [("mobile", "330-555-0104")]
    assert phones("Call 330-555-0104") == [("work", "330-555-0104")]


def test_direct_phone_label_is_not_an_address_ending_in_ct():
    for town in ("P.O. Box 348\nKent, OH 44240", "12 Pine Rd\nKent, OH 44240"):
        f = card(town + "\n\nDirect 216-555-0109")
        assert f["address"] == town.replace("\n", ", ")
        assert f["phones"][0]["number"] == "216-555-0109"
    assert "15 South Ct" in card("15 South Ct\nKent, OH 44240")["address"]


def test_interleaved_website_does_not_separate_the_street_from_its_city():
    street, town = "123 Birch Rd, Suite 456", "Kent, OH 44240"
    line = lambda t, col=0: {"text": t, "second": [t], "col": col}
    full = [line(street), line("forest.example"), line(town)]
    crop = [line(street), line(town)]

    def restore(lines, other=crop, candidate=street + ", " + town):
        f = {"address": town, "confidence": {"address": 0.9}}
        address_evidence.restore_street(f, {"address": candidate}, lines, other)
        return f

    fixed = restore(full)
    assert fixed["address"] == street + ", " + town
    assert fixed["confidence"]["address"] < 0.45
    assert restore([line(street, 1), *full[1:]])["address"] == town
    assert restore([line("98 Main Ave"), *full])["address"] == town
    assert restore([*full, line("Madison, WI 53703")])["address"] == town
    assert restore([line("122 Birch Rd, Suite 456"), *full[1:]])["address"] == town
    assert restore(full, candidate=street + ", Madison, WI 53703")["address"] == town


def test_a_line_break_before_the_zip_does_not_remove_it_from_the_export():
    f = card("4514 Hill Lane\nBoulder, CO\n80302-4551")
    assert f["address"] == "4514 Hill Lane, Boulder, CO 80302-4551"
    assert mctrade_export.split_address(f["address"])["zip"] == "80302-4551"
    assert not f["phones"]
    assert not card("Services Co\n12345")["address"]
    assert not card("Laura Smith, MD\n12345")["address"]


def read_line(primary, second):
    lines = [primary, "Akron, OH 44308"]
    return parser.parse("\n".join(lines), [{"text": primary, "second": [second]}])


def test_recover_house_number_only_when_the_second_reading_backs_the_whole_street():
    f = read_line("I6o7LakeView Rd", "1607 Lake View Rd")
    assert f["address"] == "1607 Lake View Rd, Akron, OH 44308"
    assert f["confidence"]["address"] < 0.45
    for second in ("1608 Lake View Rd", "1607 Lake View St", "1607 Lake Rd", ""):
        assert read_line("I6o7LakeView Rd", second)["address"] == "Akron, OH 44308"
    assert read_line("43B Elm St", "438 Elm St")["address"].startswith("43B Elm St")


def test_a_damaged_extension_label_needs_the_same_number_and_a_second_reading():
    text = "Office 330.555.0168 et 413"
    f = read_line(text, "Office 330.555.0168 ext 4I3")
    assert f["phones"] == [{"type": "work", "number": "330.555.0168 ext. 413", "valid": True}]
    assert f["confidence"]["phones"] < 0.6
    for second in ("Office 330.555.0169 ext 413", "Office 330.555.0168 et 413", ""):
        assert read_line(text, second)["phones"][0]["number"] == "330.555.0168"


def test_clipped_zip_needs_a_matching_street_context_and_second_reading():
    line = "Macon, GA 3120"
    text = "761 Oak Ln\n" + line
    readings = [{"text": line, "second": ["Macon, GA 31201"]}]
    f = parser.parse(text, readings)
    assert f["address"] == "761 Oak Ln, Macon, GA 31201"
    assert f["confidence"]["address"] < 0.45
    assert "31201" not in parser.parse(line, readings)["address"]
    for other in ("Macon, GA 31301", "Mason, GA 31201", "Macon, GA 3120"):
        assert parser.parse(text, [{"text": line, "second": [other]}])["address"] == "761 Oak Ln"


def test_phone_with_a_damaged_final_digit_needs_support_for_every_position():
    line = "Cell (216) 555-013)"
    f = read_line(line, "Cell (216) S55-0131")
    assert f["phones"] == [{"type": "mobile", "number": "(216) 555-0131", "valid": True}]
    assert f["confidence"]["phones"] < 0.6
    for second in ("Cell (216) 555-0135", "Cell (216) 555-0121", "Cell (216) 555-013)", ""):
        assert not read_line(line, second)["phones"][0]["valid"]
    assert read_line("Cell (216) 555-0134", "Cell (216) 555-0131")["phones"][0]["number"] == "(216) 555-0134"


def test_a_damaged_phone_label_needs_the_matching_number_and_an_intact_label():
    for line, other, kind in (
        ("Mcbile +1 216 555 0121", "Mobile: +1 216 S55 0121", "mobile"),
        ("Faxr: 330-555-0191", "Fax: 330-555-0191", "fax"),
    ):
        f = read_line(line, other)
        assert f["phones"][0]["type"] == kind
        assert f["confidence"]["phones"] < 0.6
    for line, other in (
        ("Mcbile 216-555-0192", "Mobile 216-555-0193"),
        ("Mary 216-555-0192", "Mobile 216-555-0192"),
        ("Office 216-555-0192", "Mobile 216-555-0192"),
        ("Call 216-555-0192", "Cell 216-555-0192"),
    ):
        assert read_line(line, other)["phones"][0]["type"] == "work"


def test_city_glued_to_state_is_split_only_when_both_spellings_agree():
    line = "South BendIN 46601"
    text = "25 Court St\n" + line
    f = parser.parse(text, [{"text": line, "second": ["South Bend, IN 46601"]}])
    assert f["address"] == "25 Court St, South Bend, IN 46601"
    assert "South Bend, IN" not in parser.parse(text, [{"text": line, "second": ["South Bend, IN 46701"]}])["address"]


def test_po_box_repair_requires_agreement_on_the_number():
    f = read_line("P.O. Bex 247", "P.O. Box 247")
    assert f["address"] == "P.O. Box 247, Akron, OH 44308" and f["confidence"]["address"] < 0.45
    for line, second in (("P.O. Bex 247", "P.O. Box 257"), ("P.O. Bay 247", "P.O. Box 247")):
        assert "Box" not in read_line(line, second)["address"]


def test_street_suffix_repair_keeps_primary_house_and_suite_numbers():
    line = "831 Elm Bouievard, Suite 205"
    f = read_line(line, "831 Elm Boulevard, Suite 20S")
    assert f["address"] == "831 Elm Boulevard, Suite 205, Akron, OH 44308"
    assert f["confidence"]["address"] < 0.45
    for other in ("831 Edm Boulevard, Suite 205", "881 Elm Boulevard, Suite 205", "831 Elm Avenue, Suite 205"):
        assert "Boulevard" not in read_line(line, other)["address"]
    assert read_line("12 Elm Road", "12 Elm Row")["address"].startswith("12 Elm Road")


def test_street_correction_needs_three_votes_and_preserves_city_and_all_digits():
    street = "42 Miler Drive, Suite 301"
    correct = "42 Miller Drive, Suite 301"
    city = ", Reno, NV 89501"

    def restore(alt=correct, first=correct, second=correct, locality="", another=""):
        f = {"address": street + city, "confidence": {"address": 0.85}, "other_address": another}
        full = [{"text": street, "second": [first]}]
        crop = [{"text": alt, "second": [second]}]
        address_evidence.restore_street(f, {"address": alt + locality}, full, crop)
        return f

    fixed = restore()
    assert fixed["address"] == correct + city and fixed["confidence"]["address"] < 0.45
    for args in (
        {"first": street},
        {"second": ""},
        {"locality": ", Las Vegas, NV 89101"},
        {"another": "12 North Ave, Reno, NV 89501"},
    ):
        assert restore(**args)["address"] == street + city
    for alternate in ("42 Miler Drive, Suite 302", "43 Miler Drive, Suite 301", "42 Miller Road, Suite 301"):
        assert restore(alternate, alternate, alternate)["address"] == street + city
