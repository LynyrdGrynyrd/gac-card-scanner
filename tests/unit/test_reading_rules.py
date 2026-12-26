"""2026-12: reading rules for names, letters after the name, addresses, phones, emails and contact QR codes.
Made-up people, example domains and 555 numbers only."""

import json, pathlib

import pytest
from test_app import mk
from app import merge, mctrade_export as mx, ocr, parser, pipeline, qr, ui


def _name(line, email="", *more):
    f = parser.parse("\n".join(["Northfield Tools", line, *more, email, "330-555-0142"]))
    return f["first_name"], f["last_name"], f["credentials"], f["title"], f["confidence"]["name"]


@pytest.fixture
def scan(monkeypatch):
    """The whole pipeline on given text (and QR content); OCR and QR reading are replaced."""

    def go(text, *codes, vlm=None):
        monkeypatch.setattr(ocr, "run_ocr", lambda d, e=None: {"text": text, "engine": "tesseract", "lines": None})
        monkeypatch.setattr(qr, "decode", lambda d: list(codes))
        f = pipeline.scan(b"x", use_vlm=False, vlm_result=vlm)["fields"]
        return f, set(ui.low_fields(f))

    return go


# ---------------------------------------------------------------- letters after a name
@pytest.mark.parametrize(
    "line,want",
    [
        ("John Smith, CPA, Partner", ("John", "Smith", "CPA", "Partner")),
        ("Karen Walsh IOM", ("Karen", "Walsh", "IOM", "")),
        ("Karen Walsh, IOM, CAE", ("Karen", "Walsh", "IOM, CAE", "")),
        ("Karen Walsh.IOM", ("Karen", "Walsh", "IOM", "")),
        ("Priya Nair, Ph.D.", ("Priya", "Nair", "Ph.D.", "")),
        ("Mark Lowe, Esg.", ("Mark", "Lowe", "Esq.", "")),
        ("Laura Hayes, SHRM-CP", ("Laura", "Hayes", "SHRM-CP", "")),
        ("Laura Hayes, CEcD", ("Laura", "Hayes", "CEcD", "")),
        ("Jane Roe, MD", ("Jane", "Roe", "MD", "")),
        ("Jane Roe, PA", ("Jane", "Roe", "PA", "")),
    ],
)
def test_letters_after_a_name_are_credentials(line, want):
    assert _name(line)[:4] == want


@pytest.mark.parametrize(
    "line,email,want",
    [
        ("Anna Ma", "", ("Anna", "Ma")),
        ("Anna Ma", "ama@northfieldtools.com", ("Anna", "Ma")),
        ("Tony Do", "tdo@northfieldtools.com", ("Tony", "Do")),
        ("Lisa Pe", "", ("Lisa", "Pe")),
        ("Kelly Ba", "", ("Kelly", "Ba")),
        ("Nora Cole", "", ("Nora", "Cole")),
        ("KIM LEE", "", ("Kim", "Lee")),
        ("Mac Miller", "", ("Mac", "Miller")),
        ("Md Rahman", "mrahman@northfieldtools.com", ("Md", "Rahman")),
        ("Tom Baker", "", ("Tom", "Baker")),
    ],
)
def test_short_last_names_stay_last_names(line, email, want):
    got = _name(line, email)
    assert got[:2] == want and got[2] == ""


def test_last_name_in_capitals_is_no_credential():
    assert _name("Mary Ann COX")[:3] == ("Mary Ann", "Cox", "")
    got = _name("Robert James KIM", "info@northfieldtools.com")
    assert got[:3] == ("Robert", "Kim", "") and got[4] <= 0.5


@pytest.mark.parametrize(
    "line,boxes,want",
    [
        ("MARY BETH KELLER", "marybethkeller mkeller marybeth", ("Mary Beth", "Keller", "")),
        ("Mary Beth KELLER", "marybethkeller", ("Mary Beth", "Keller", "")),
        ("MARY\nBETH KELLER", "marybethkeller", ("Mary Beth", "Keller", "")),
        ("PETER VAN DYKE", "pvandyke peter.vandyke peter", ("Peter", "van Dyke", "")),
        ("PETER\nVAN DYKE", "pvandyke", ("Peter", "van Dyke", "")),
        ("HANS VON BERG", "hvonberg", ("Hans", "von Berg", "")),
        ("ANA GARCIA LOPEZ", "agarcialopez agarcia", ("Ana", "Garcia Lopez", "")),
        ("Ana GARCIA LOPEZ", "agarcia", ("Ana", "Garcia Lopez", "")),
        ("MARY SMITH JONES", "msmithjones", ("Mary", "Smith Jones", "")),
        ("JOHN DAVID SMITH", "johndavidsmith", ("John David", "Smith", "")),
        ("ANA GARCIA LOPEZ IOM", "agarcialopez", ("Ana", "Garcia Lopez", "IOM")),
        ("JANE WALSH IOM", "jwalsh", ("Jane", "Walsh", "IOM")),
        ("Jane Walsh XYZ", "jwalsh", ("Jane", "Walsh", "XYZ")),
        ("LAURA ST. JOHN", "lstjohn", ("Laura", "St. John", "")),
        ("MARIA DE LOS SANTOS", "maria", ("Maria", "de los Santos", "")),
        ("SEAN O'HARA", "sohara", ("Sean", "O'Hara", "")),
        ("EVA SMITH-ROWE", "eva", ("Eva", "Smith-Rowe", "")),
        # the whole last name in the mailbox: DO and MA are no degrees here, CPA still is one
        ("MINH VAN DO", "mvando minhvando mdo", ("Minh", "van Do", "")),
        ("TUAN VAN MA", "tuanvanma tvanma", ("Tuan", "van Ma", "")),
        ("PETER VAN DO, MD", "pvando", ("Peter", "van Do", "MD")),
        ("JANE VAN DYKE CPA", "jvandyke janevandykecpa", ("Jane", "van Dyke", "CPA")),
        ("KIM LE PA", "klepa kle", ("Kim", "Le", "PA")),
        ("JO ANN KELLER", "jkeller", ("Jo Ann", "Keller", "")),
    ],
)
def test_a_name_in_capitals_with_its_email(line, boxes, want):
    # the mailbox that spells the whole last name made 'KELLER' letters after the name
    for box in boxes.split():
        assert _name(line, f"{box}@northfieldtools.com")[:3] == want, box


def test_unknown_letters_after_a_name_in_capitals_are_marked():
    assert _name("JANE WALSH XYZ", "jwalsh@northfieldtools.com") == ("Jane", "Walsh", "XYZ", "", 0.5)
    # a last name that is also a first name: the mailbox ends there, so CMRP is not part of it
    for line, box in [
        ("KAREN SCOTT CMRP", "kscott"),
        ("THOMAS LEE CMRP", "tlee"),
        ("DANA DE LA CRUZ CSCP", "ddelacruz"),
    ]:
        first, last = line[:-5].split(" ", 1)
        got = _name(line, f"{box}@northfieldtools.com")
        assert (got[0].upper(), got[1].upper(), got[2]) == (first, last, line[-4:]) and got[4] <= 0.5, line
    assert _name("Karen Scott CTFA", "kscott@northfieldtools.com")[:3] == ("Karen", "Scott", "CTFA")
    # letters with a vowel in a line of capitals can be a last name ('RUIZ'): marked, whichever it is
    for line in ("KAREN SCOTT CTFA", "ANA SCOTT RUIZ", "NORA R. SCOTT CPIM"):
        assert _name(line, f"{line[0].lower()}scott@northfieldtools.com")[4] <= 0.5, line


def test_a_short_last_name_in_capitals_after_a_double_first_name():
    for line, box, want in [
        ("MARY ANN COLE", "maryann", ("Mary Ann", "Cole", "")),
        ("MARY ANN BYRD", "maryann", ("Mary Ann", "Byrd", "")),
        ("MARY JO KELLER", "mkeller", ("Mary Jo", "Keller", "")),
        ("CARL COLE PE", "carl", ("Carl", "Cole", "PE")),
    ]:
        assert _name(line, f"{box}@northfieldtools.com")[:3] == want
    # maryann@ does not say whether 'DO' is her last name or a degree
    assert _name("Mary Ann DO", "maryann@northfieldtools.com")[4] <= 0.5


def test_letters_after_a_last_name_on_its_own_line(scan):
    assert _name("DEAN\nWINSLOW, CPA", "dwinslow@northfieldtools.com")[:3] == ("Dean", "Winslow", "CPA")
    assert _name("DANA\nWHITMAN, Owner", "info@northfieldtools.com")[:4] == ("Dana", "Whitman", "", "Owner")
    # 'Kwame' is not on the list of first names: no name, which stops the approval, instead of Mr. 'Boateng Cpa'
    for cr in ("CPA", "CCIM", "Jr."):
        assert "Boateng" not in _name(f"KWAME\nBOATENG {cr}", "kboateng@northfieldtools.com")[0]


@pytest.mark.parametrize("cr", ["CPA", "MBA, CFA", "Ph.D.", "Jr.", "III"])
@pytest.mark.parametrize("name", ["Dean Whitman", "Dean Foster", "Grace Church", "Tom Banker", "Joy Law"])
def test_a_name_that_is_also_a_job_or_a_company_word_keeps_its_letters(name, cr):
    a, b = name.lower().split()
    for box in (a[0] + b, a + b, b + a[0], a, f"{a}.{b}"):
        for sep in (", ", " "):
            got = _name(f"{name}{sep}{cr}", f"{box}@northfieldtools.com", "Account Executive")
            assert got[:4] == (*name.split(), cr, "Account Executive"), (box, sep)


@pytest.mark.parametrize("above", [True, False])
@pytest.mark.parametrize(
    "line,boxes,want",
    [
        ("Mark R. Baker, CPA", "mark.baker mark mrbaker mbaker info", ("Mark", "Baker", "CPA")),
        ("MARK R. BAKER, CPA", "mark.baker mbaker info", ("Mark", "Baker", "CPA")),
        ("Mark R. Baker", "mbaker info", ("Mark", "Baker", "")),
        ("Dean R. Whitman, CPA", "dean drwhitman dwhitman info", ("Dean", "Whitman", "CPA")),
        ("R. Dean Whitman, CPA", "rwhitman", ("R. Dean", "Whitman", "CPA")),
        ("Dean Van Horn, CPA", "dean deanvanhorn dean.vanhorn info", ("Dean", "Van Horn", "CPA")),
        ("Dean von Trapp, PE", "dean.vontrapp", ("Dean", "von Trapp", "PE")),
        ("Grace A. Church, CPA", "grace gachurch gchurch", ("Grace", "Church", "CPA")),
        ("Matthew J. Sales, PE", "matthew.sales msales", ("Matthew", "Sales", "PE")),
        ("Kwame Baker, CPA", "kbaker kwame.baker", ("Kwame", "Baker", "CPA")),  # not on the list of first names
    ],
)
def test_a_middle_part_does_not_turn_a_name_into_a_job(line, boxes, want, above):
    for box in boxes.split():
        card = (
            ["Northfield Tools", line, "Account Executive"]
            if above
            else [line, "Account Executive", "Northfield Tools"]
        )
        f = parser.parse("\n".join([*card, "330-555-0142", f"{box}@northfieldtools.com"]))
        assert (f["first_name"], f["last_name"], f["credentials"]) == want, box


@pytest.mark.parametrize(
    "line,boxes,want",
    [
        ("Juan Carlos Pastor", "jpastor juan.pastor", ("Juan Carlos", "Pastor", "", "")),
        ("Ana Maria Pastor", "apastor", ("Ana Maria", "Pastor", "", "")),
        ("Jo Ann Pastor", "jpastor", ("Jo Ann", "Pastor", "", "")),
        ("Lee Ann Sales", "lsales", ("Lee Ann", "Sales", "", "")),
        ("Laura Moreno Pastor", "laura.pastor", ("Laura", "Pastor", "", "")),
        ("Tamara Van Coach CPA", "tvancoach tamara info", ("Tamara", "Van Coach", "CPA", "")),
        ("MONICA DE LA PASTOR CPA", "mdelapastor", ("Monica", "de la Pastor", "CPA", "")),
        # the same with letters behind it, without a comma
        ("Juan Carlos Pastor CPA", "jpastor", ("Juan Carlos", "Pastor", "CPA", "")),
        ("Mary Ann Baker CPA", "mbaker mary.baker info", ("Mary Ann", "Baker", "CPA", "")),
        ("Mary Beth Baker RN", "mbaker", ("Mary Beth", "Baker", "RN", "")),
        ("Dana Whitman Owner CPA", "dwhitman", ("Dana", "Whitman", "", "Owner CPA")),
        # beside another last name it is the job, and Le is a last name of its own
        ("Laura Lee Nurse RN", "llee", ("Laura", "Lee", "", "Nurse RN")),
        ("Karen Scott Nurse RN", "karenscott karen.scott", ("Karen", "Scott", "", "Nurse RN")),
        ("David Johnson Nurse", "david.johnson djohnson", ("David", "Johnson", "", "Nurse")),
        ("Laura Moreno Pastor", "lmoreno info", ("Laura", "Moreno", "", "Pastor")),
        ("Peter Van Dyke Pastor", "pvandyke info", ("Peter", "Van Dyke", "", "Pastor")),
        ("Joy Le Owner", "jle joy info", ("Joy", "Le", "", "Owner")),
    ],
)
def test_a_last_name_that_is_also_a_job_word(line, boxes, want):
    # the job word was cut off as the title, so 'Carlos' or 'Van' was the last name, without a mark
    for box in boxes.split():
        assert _name(line, f"{box}@northfieldtools.com")[:4] == want, box


def test_a_job_word_behind_a_middle_name_is_marked():
    got = _name(
        "Thomas James Baker CPA", "mbaker@northfieldtools.com"
    )  # James is no last name, but the mailbox differs
    assert got[1:3] == ("Baker", "CPA") and got[4] <= 0.5


def test_a_company_word_with_letters_behind_it():
    # unknown letters after a last name that is also a company word: not separated, but marked
    assert _name("Nora Law, CWI", "noralaw@northfieldtools.com")[4] <= 0.5
    # a firm or a job with letters does not become the person, also when the mailbox is its name
    for l, box in [
        ("Lakeside Dental, PA", "lakesidedental"),
        ("Joy Market, LLC", "joymarket"),
        ("Head Coach, MS", "hcoach"),
    ]:
        assert _name(l, f"{box}@gmail.com", "Dana Whitman", "Owner")[:2] == ("Dana", "Whitman"), l


def test_dean_as_a_first_name_beside_a_title():
    mail = "dfoster@northfieldtools.com"
    assert _name("Dean Foster, CPA, Partner", mail)[:4] == ("Dean", "Foster", "CPA", "Partner")
    assert _name("Dean Foster, Owner", mail)[:4] == ("Dean", "Foster", "", "Owner")
    assert _name("Dean Foster, CPA", "info@northfieldtools.com")[:3] == ("Dean", "Foster", "CPA")
    # but a job, a church or a firm above the person is still not the person
    for l, box in [("Dean, Business School", "dean"), ("Grace Church, Akron", "grace"), ("Joy Market, LLC", "joy")]:
        assert _name(l, f"{box}@northfieldtools.com", "Dana Whitman", "Owner")[:2] == ("Dana", "Whitman")


# ---------------------------------------------------------------- a job title beside the name
@pytest.mark.parametrize("box", ["dwhitman", "info"])
@pytest.mark.parametrize(
    "tail,title",
    [
        (" Owner", "Owner"),
        (" Notary", "Notary"),
        (" CEO", "CEO"),
        (" Founder & CEO", "Founder & CEO"),
        (" Owner/Broker", "Owner/Broker"),
        (" General Manager", "General Manager"),
        (" Real Estate Agent", "Real Estate Agent"),
        (" - Owner", "Owner"),
        (", Owner, License #4521", "Owner"),
    ],
)
def test_title_beside_the_name(box, tail, title):
    f = parser.parse(f"Lakeside Dental LLC\nDana Whitman{tail}\n{box}@lakesidedental.com\n330-555-0142")
    assert (f["first_name"], f["last_name"], f["title"]) == ("Dana", "Whitman", title)
    assert f["confidence"]["name"] >= 0.6 and f["company"] == "Lakeside Dental LLC"


@pytest.mark.parametrize(
    "line,want",
    [
        ("Martha Van Buren Owner", ("Martha", "Van Buren", "", "Owner")),
        ("Mary Jo Keller Realtor", ("Mary Jo", "Keller", "", "Realtor")),
        ("John Smith CPA Partner", ("John", "Smith", "CPA", "Partner")),
        ("Mary Ann Baker", ("Mary Ann", "Baker", "", "")),  # last names that are jobs too
        ("Holly Dean Realtor", ("Holly", "Dean", "", "Realtor")),
    ],
)
def test_title_beside_the_name_leaves_the_name_whole(line, want):
    assert _name(line)[:4] == want


def test_a_job_title_is_never_a_second_last_name():
    assert parser.split_person(["Dana", "Whitman", "Owner"], ["dwhitman"]) == ("Dana", "Owner", False)
    got = _name("Dana Whitman Coach", "info@northfieldtools.com")  # a job or a last name: marked
    assert got[:4] == ("Dana", "Whitman", "", "Coach") and got[4] <= 0.5


@pytest.mark.parametrize("line", ["Austin Branch Manager", "Paris Fashion Designer", "Jordan Creek Property Manager"])
def test_a_title_line_that_starts_like_a_name_is_not_the_person(line):
    f = parser.parse(f"Northfield Tools\n{line}\nDana Whitman\ninfo@northfieldtools.com")
    assert (f["first_name"], f["last_name"], f["title"]) == ("Dana", "Whitman", line)


def test_a_place_and_a_job_is_no_person_beside_an_unknown_first_name():
    f = parser.parse("Tika Adhikari\nAustin Branch Manager\n330-555-0142")
    assert (f["first_name"], f["last_name"], f["title"]) == ("Tika", "Adhikari", "Austin Branch Manager")


# ---------------------------------------------------------------- particles, two last names, two first names
@pytest.mark.parametrize(
    "line,want",
    [
        ("Martha Van Buren", ("Martha", "Van Buren")),
        ("Carlos De Leon", ("Carlos", "De Leon")),
        ("Erik von Trapp", ("Erik", "von Trapp")),
        ("Maria de la Cruz", ("Maria", "de la Cruz")),
        ("Kim St. John", ("Kim", "St. John")),
        ("De La Cruz, Maria", ("Maria", "De La Cruz")),
        ("van der Berg, John", ("John", "van der Berg")),
        ("Shaun O' Brien", ("Shaun", "O'Brien")),
        ("Mary Jo Keller", ("Mary Jo", "Keller")),
        ("Billy Ray Harmon", ("Billy Ray", "Harmon")),
        ("Lee Ann Phillips", ("Lee Ann", "Phillips")),
        ("Anne-Marie Dubois", ("Anne-Marie", "Dubois")),
    ],
)
def test_particles_and_double_first_names(line, want):
    got = _name(line, "", "Sales Manager")  # a name with nothing else to back it always gets a Check
    assert got[:2] == want and got[4] >= 0.6


def test_two_last_names_are_kept_when_the_email_shows_them():
    for box in ("mgarcialopez", "mgarcia", "maria.garcia"):
        assert _name("Maria Garcia Lopez", f"{box}@northfieldtools.com")[:2] == ("Maria", "Garcia Lopez"), box
    # no proof: the last word as before, but marked for a check
    for mail in ("", "info@northfieldtools.com", "maria@northfieldtools.com"):
        got = _name("Maria Garcia Lopez", mail)
        assert got[:2] == ("Maria", "Lopez") and got[4] <= 0.5, mail
    # the email leaves the middle name out too
    assert _name("John Walter Smith", "jsmith@northfieldtools.com")[:2] == ("John", "Smith")


def test_an_initial_before_the_first_name():
    for box in ("jdavidsmith", "david.smith", "jsmith", "dsmith"):
        assert _name("J. David Smith", f"{box}@northfieldtools.com")[:2] == ("J. David", "Smith")
    assert _name("J. Garcia Lopez", "jgarcialopez@northfieldtools.com")[:2] == ("J.", "Garcia Lopez")


def test_ai_answer_keeps_two_last_names_too():
    base = parser.parse("Lopez\nSales Manager\nmgarcialopez@northfieldtools.com")
    text = "Maria Garcia Lopez\nSales Manager\nmgarcialopez@northfieldtools.com"
    out = merge.merge(base, {"first_name": "Maria", "last_name": "Garcia Lopez"}, text)
    assert (out["first_name"], out["last_name"]) == ("Maria", "Garcia Lopez")
    base = parser.parse("Lopez\nSales Manager\ninfo@northfieldtools.com")
    out = merge.merge(base, {"first_name": "Maria", "last_name": "Garcia Lopez"}, text.replace("mgarcialopez", "info"))
    assert out["last_name"] == "Lopez" and out["confidence"]["name"] <= 0.5


# ---------------------------------------------------------------- the email never rewrites a printed name silently
@pytest.mark.parametrize(
    "line,email,want",
    [
        ("Steven Miller", "steve.miller", ("Steven", "Miller")),
        ("Erica Allen", "eric.allen", ("Erica", "Allen")),
        ("Christina Allen", "crallen", ("Christina", "Allen")),
        ("Peter Schneider", "pschneid", ("Peter", "Schneider")),
        ("Dana Mills", "dana.miller", ("Dana", "Mills")),
        ("Karen Hartman", "hartmank", ("Karen", "Hartman")),
        ("Shaun O'Brien", "sobrien", ("Shaun", "O'Brien")),
    ],
)
def test_email_does_not_change_a_printed_name(line, email, want):
    assert _name(line, email + "@northfieldtools.com")[:2] == want


def test_misread_last_name_takes_the_email_spelling_but_is_marked(scan):
    f, low = scan("Northfield Tools\nFarid Penbeiton\nSales Manager\nfpemberton@northfieldtools.com\n330-555-0142")
    assert (f["first_name"], f["last_name"]) == ("Farid", "Pemberton")
    assert "name" in low and f["auto_fixed"]["last_name"] == "Farid Penbeiton"
    # a misread first name is marked, never replaced
    f, low = scan("Northfield Tools\nTimothv Burke\nSales Manager\ntimothy.burke@northfieldtools.com\n330-555-0142")
    assert f["first_name"] == "Timothv" and "name" in low


def test_a_misread_name_does_not_change_a_correct_email(scan):
    for name, box, want in [
        ("Carneron Hale", "cameron.hale", ("Carneron", "Hale")),
        ("Wiiliam Hale", "william.hale", ("Wiiliam", "Hale")),
        ("Dana Whitrnan", "dwhitman", ("Dana", "Whitman")),  # 8 letters, but no login cut at 8
    ]:
        f, low = scan(f"Northfield Tools\n{name}\nOwner\n330-555-0142\n{box}@northfieldtools.com")
        assert f["emails"] == [f"{box}@northfieldtools.com"] and "name" in low
        assert (f["first_name"], f["last_name"]) == want


def test_unknown_first_name_on_a_visibly_misread_line_is_marked():
    mail = "mthomas@northfieldtools.com"
    got = _name("Maio Thomas, Esg", mail)
    assert got[:3] == ("Maio", "Thomas", "Esq") and got[4] <= 0.5
    assert _name("Maio Thomas, Esq", mail)[4] >= 0.6
    assert _name("Mark Thomas, Esg.", mail)[4] >= 0.6


def test_review_page_shows_the_changed_mark_on_the_last_name():
    js = (pathlib.Path(ui.__file__).parent / "static/ui/views/review.js").read_text(encoding="utf-8")
    seg = js[js.index("AFID = {") : js.index("Object.keys(af)")]
    assert 'last_name: "last_name"' in seg


def test_only_a_misreading_of_the_mailbox_name_counts():
    one = lambda first, last, box: parser.name_by_email(first, last, [box + "@northfieldtools.com"])
    # as printed, a shortened login, another name altogether, an accent, a nickname: nothing to do
    for first, last, box in [
        ("Thomas", "Thompson", "tthompso"),
        ("José", "Ordóñez", "jose.ordonez"),
        ("Bob", "Smith", "robert.smith"),
        ("Lisa", "Marsh", "lisa.marshall"),
        ("Mary Jo", "Keller", "maryjo.keller"),
        ("Dana", "Whitt", "info"),
        ("Dana", "Whitt", "dana"),
    ]:
        assert one(first, last, box) == ("", False), box
    assert one("Michael", "Lueas", "lucas") == ("Lucas", True)
    assert one("Robcrt", "Burk", "robert.burke") == ("Burke", True)
    # too little to go on for a new spelling, enough for a second look
    for first, last, box in [
        ("Michael", "Lvcas", "mrlucas"),
        ("Taylor", "Davcnport", "tdavenpo"),
        ("David", "Ll", "dli"),
        ("Josefina", "Maeías", "jmacias"),
        ("Michaei", "Lucas", "michaellucas"),
        ("Mare", "Schroeder", "marc.schroeder"),
        ("Ara", "Castillo", "castillo.ana"),
        ("Mark", "Jchnston", "mjohnsto"),  # a login cut at 8 letters is no spelling to copy
    ]:
        assert one(first, last, box) == ("", True), box


# ---------------------------------------------------------------- which line is the person
def test_shop_name_is_not_the_person():
    f = parser.parse("Tika Adhikari\nOwner\nHimal Grocery\nhimalgrocery@gmail.com\n330-555-0142")
    assert (f["first_name"], f["last_name"], f["title"]) == ("Tika", "Adhikari", "Owner")
    assert f["confidence"]["name"] <= 0.5
    f = parser.parse("Taylor Heating\nOluwaseun Adebayo\nSales Manager\ninfo@taylorheating.com\n330-555-0142")
    assert (f["first_name"], f["last_name"], f["company"]) == ("Oluwaseun", "Adebayo", "Taylor Heating")
    # a firm of three last names is not a person either
    f = parser.parse("Taylor, Garcia and Vasquez\nNichole Hatfield\nPartner\ninfo@tgvlaw.com")
    assert (f["first_name"], f["last_name"]) == ("Nichole", "Hatfield")
    # her own name as the website is no shop
    f = parser.parse("Jane Taylor\nPhotographer\nwww.janetaylor.com\n330-555-0142")
    assert (f["first_name"], f["last_name"]) == ("Jane", "Taylor") and f["confidence"]["name"] >= 0.6


@pytest.mark.parametrize("second", ["Home Loans", "Lawn Care", "Howard Hanna", "Keller Williams"])
@pytest.mark.parametrize(
    "name,contact,sure",
    [
        ("Susan Miller", "susan.miller@aol.com", True),
        ("David Brown", "dbrown@davidbrown.com\nwww.davidbrown.com", True),
        ("Jane Taylor", "janetaylor@gmail.com", False),  # could be the name of a shop as well: marked
    ],
)
def test_own_name_as_mailbox_or_website_stays_the_person(name, contact, sure, second):
    f = parser.parse(f"{name}\n{second}\nRealtor\n{contact}\n330-555-0142")
    assert f"{f['first_name']} {f['last_name']}" == name and f["title"] == "Realtor"
    assert (f["confidence"]["name"] >= 0.6) is sure


def test_the_is_no_first_name():
    for rest in ("", "www.thekettle.com", "thekettle@gmail.com"):
        f = parser.parse(f"THE KETTLE\nDana Whitman\nOwner\n330-555-0142\n{rest}")
        assert (f["first_name"], f["last_name"], f["title"]) == ("Dana", "Whitman", "Owner"), rest
    assert parser.parse("THE KETTLE\n330-555-0142")["first_name"] == "" and not parser._first_name("The")


def test_two_people_or_two_offices_are_marked():
    f = parser.parse(
        "Tom Hartley\nSusan Hartley\nBroker\ntom@hartley.com\nsusan@hartley.com\n330-555-0111\n330-555-0122"
    )
    assert all(f["confidence"][k] <= 0.5 for k in ("name", "emails", "phones"))
    f = parser.parse("Tom Hartley\nBroker\ntom@hartley.com\ninfo@hartley.com\n330-555-0111")
    assert all(f["confidence"][k] >= 0.6 for k in ("name", "emails", "phones"))
    for block in (
        "12 E Exchange St\nAkron, OH 44308\n55 Public Sq\nCleveland, OH 44113",
        "12 E Exchange St\n55 Public Sq\nAkron, OH 44308\nCleveland, OH 44113",
    ):
        f = parser.parse(f"Dana Whitt\nAttorney\n{block}\n330-555-0111")
        assert f["address"] == "12 E Exchange St, Akron, OH 44308"
        assert f["other_address"] == "55 Public Sq, Cleveland, OH 44113"
        assert "address" in ui.low_fields(f)
    assert not ui.address_validates("12 E Exchange St, 55 Public Sq, Akron, OH 44308, Cleveland, OH 44113")


# ---------------------------------------------------------------- streets, separators, websites
@pytest.mark.parametrize(
    "printed,want,sure",
    [
        ("410WMarket St", "410 W Market St", True),
        ("3320 WUnion Lane", "3320 W Union Lane", True),
        ("PO Box8820", "PO Box 8820", True),
        ("4i0 W Market St", "410 W Market St", False),
        ("656oHernandez Port St", "6560 Hernandez Port St", False),
        ("12B Main St", "12B Main St", True),
        ("45 E. Main St", "45 E. Main St", True),
        ("410 I St NW", "410 I St NW", True),
    ],
)
def test_street_with_a_misread_house_number(printed, want, sure):
    f = parser.parse(f"Dana Whitt\nSales Manager\n{printed}\nAkron, OH 44303\n330-555-0142")
    assert f["address"] == f"{want}, Akron, OH 44303"
    assert ("address" not in ui.low_fields(f)) is sure


def test_company_that_starts_with_a_number_is_no_street():
    for firm in ("5S Solutions LLC", "4E Consulting"):
        assert parser.parse(f"{firm}\nDana Whitt\nOwner\n330-555-0142")["address"] == ""


def test_lost_street_is_marked():
    f = parser.parse("Dana Whitt\nSales Manager\ngo6 W Oak Hill Trail\nAkron, OH 44303\n330-555-0142")
    assert f["address"] == "Akron, OH 44303" and "address" in ui.low_fields(f)
    f = parser.parse("Dana Whitt\nSales Manager\nAkron, OH 44303\n330-555-0142")
    assert "address" not in ui.low_fields(f)


@pytest.mark.parametrize("sep", [" | ", "|", " • ", " · ", " 1 ", " I ", " l "])
def test_contact_items_on_one_line(sep):
    items = ["O 330.555.0177", "C 330.555.0178", "dana@northfieldtools.com", "www.northfieldtools.com"]
    f = parser.parse("Dana Whitt\nSales Manager\n" + sep.join(items))
    assert [(p["type"], p["number"], p["valid"]) for p in f["phones"]] == [
        ("work", "330.555.0177", True),
        ("mobile", "330.555.0178", True),
    ]
    assert f["emails"] == ["dana@northfieldtools.com"] and f["website"] == "www.northfieldtools.com"


def test_unusual_website_endings():
    f = parser.parse("Dana Whitt\nwww.hillco.jobs")
    assert f["website"] == "www.hillco.jobs" and "website" in ui.low_fields(f)
    f = parser.parse("Dana Whitt\nwww.hillco.corn")  # '.com' misread: shown, but marked
    assert "website" in ui.low_fields(f)
    assert parser.parse("Dana Whitt\nwww.hillco.com")["confidence"]["website"] >= 0.6


# ---------------------------------------------------------------- phone length
@pytest.mark.parametrize(
    "number,ok",
    [
        ("(440) 555-0174", True),
        ("1-440-555-0174", True),
        ("+1 440 555 0174 ext. 1234", True),
        ("440-555-0174 x22", True),
        ("+44 20 7946 0958", True),
        ("020 7946 0958", True),
        ("(4409555-0174", False),
        ("(330) 5555-0173", False),
        ("+1 330 555 01033", False),
        ("440-555-0174 opt 2", True),
        ("440-555-0174, press 3", True),
        ("555-0174 opt 2", False),
        ("555-0174", False),
        ("555-0174 x12345", False),
    ],
)
def test_phone_with_a_digit_too_many_is_not_valid(number, ok):
    assert parser.phone_digits_ok(number) is ok and ui.phone_ok(number) is ok
    err = ui.validate({"first_name": "Dana", "phones": [{"type": "work", "number": number}]})
    assert ("phones" in err) is not ok


def test_number_with_a_leading_zero(scan):
    for n in ("0917-555-0123", "0161.555.0134"):  # complete numbers in other countries
        f, low = scan(f"Dana Whitt\nSales Manager\nNorthfield Tools\n{n}")
        assert f["phones"][0]["number"] == n
    # on a card with a US address it is the letter O (office)
    f, low = scan("Dana Whitt\nSales Manager\nNorthfield Tools\n0330-555-0134\n12 Main St\nAkron, OH 44308")
    assert f["phones"][0]["number"] == "330-555-0134" and "phones" in low


def test_phone_labels_on_their_own_lines(scan):
    kinds = lambda f: [(p["type"], p["number"][-2:]) for p in f["phones"]]
    card = "Dana Whitt\nOwner\n{}\ndana@northfieldtools.com"
    f, low = scan(card.format("Phone\n330-555-0142\nFax:\n330-555-0143"))
    assert kinds(f) == [("work", "42"), ("fax", "43")] and "phones" not in low
    f, low = scan(card.format("Fax\n330-555-0143"))
    assert kinds(f) == [("fax", "43")] and f["title"] == "Owner"
    # which number is the fax cannot be told from the order of the lines
    for block in (
        "Phone\nFax\n330-555-0142\n330-555-0143",
        "330-555-0142\nPhone\n330-555-0143\nFax",
        "330-555-0142\nFax\n330-555-0143\nCell",
    ):
        f, low = scan(card.format(block))
        assert kinds(f) == [("work", "42"), ("work", "43")] and "phones" in low, block


def test_phone_message_says_what_is_wrong(scan):
    err = lambda n: ui.validate({"first_name": "Dana", "phones": [{"number": n}]})["phones"]
    assert "too many digits" in err("(4409555-0174") and "incomplete" in err("555-0174")
    f, low = scan("Dana Whitt\nSales Manager\nNorthfield Tools\n(4409555-0174")
    assert f["phones"][0]["valid"] is False and "phones" in low


# ---------------------------------------------------------------- email domain and website
@pytest.mark.parametrize(
    "mail,web,company",
    [
        ("dana.whitt@gmail.com", "www.gmci.com", "GMCI Inc"),
        ("dana.whitt@aol.com", "www.acl.com", "ACL Services"),
        ("dana.whitt@msn.com", "www.mcm.com", "MCM Properties"),
        ("dana.whitt@verizon.net", "www.verizen.net", "Verizen Roofing"),
        ("dana.whitt@yahoo.co.uk", "www.yahoe.co.uk", "Yahoe Grill"),
    ],
)
def test_public_mailbox_is_never_rewritten(scan, mail, web, company):
    f, _ = scan(f"{company}\nDana Whitt\nOperations Manager\n330-555-0151\n{mail}\n{web}")
    assert f["emails"] == [mail] and f["website"] == web


def test_similar_domains_are_marked_and_only_the_company_name_decides(scan):
    card = "{}\nDana Whitt\nOperations Manager\n330-555-0151\ndana.whitt@{}\nwww.{}"
    f, low = scan(card.format("Hillco Tools", "hillco.com", "hiltco.com"))  # the website is the misread one
    assert f["emails"] == ["dana.whitt@hillco.com"] and {"emails", "website"} <= low
    f, low = scan(card.format("Hillco Tools", "hiltco.com", "hillco.com"))
    assert f["emails"] == ["dana.whitt@hillco.com"] and {"emails", "website"} <= low
    f, low = scan(card.format("Marlow Printing Inc.", "hillco.com", "hiltco.com"))  # nothing decides: as printed
    assert f["emails"] == ["dana.whitt@hillco.com"] and {"emails", "website"} <= low


@pytest.mark.parametrize(
    "card",
    [
        "Kettle Grill\n330-555-0142\nwww.kettlegrill.com",
        "THE KETTLE\nCustom Built Pans\nDana Whitman\nOwner\nwww.thekettle.com",
        "Kettle Grill\nwww.kettlegril.com\nkettlegrill.com",
        "Kettle Grill\nwww.kettlegrill.com\nvww.kettlegrill.com",
        "Dana Whitman\nPotter\ndanawhitman.com",
        "Pam Reed\nPam's Cafe\npamscafe.com",
    ],
)
def test_no_email_is_made_up_from_the_website(card):
    f = parser.parse(card)
    assert f["emails"] == [] and f["website"]


def test_email_with_a_misread_at_sign_is_still_repaired():
    f = parser.parse("Maria Villa\nBenson Tools\nmvillaabenson.com")
    assert f["emails"] == ["mvilla@benson.com"] and "emails" in ui.low_fields(f)
    f = parser.parse("Marvin May\nwww.sonwin.com\nmarvin.maymardesowin.com")
    assert f["emails"][0].endswith("@sonwin.com") and "emails" in ui.low_fields(f)


def test_an_email_whose_at_sign_is_missing_is_the_whole_word():
    card = "Kettle Grill\nJohn Hale\nOwner\n{}\nwww.kettlegrill.com"
    for box in ("john.hale", "jhale", "john"):
        f = parser.parse(card.format(f"{box} kettlegrill.com"))
        assert f["emails"] == [f"{box}@kettlegrill.com"] and f["confidence"]["emails"] == 0.5
    for text in ("Visit kettlegrill.com", "Order at kettlegrill.com"):
        assert parser.parse(card.format(text))["emails"] == []


# ---------------------------------------------------------------- contact QR
CARD = (
    "Falls Roasters\nDana Whitt\nSales Manager\nOffice: 330-555-0101 ext. 22\nCell: 330-555-0103\nFax: 330-555-0104\n"
    "dana@fallsroasters.com\nwww.fallsroasters.com\n12 Main St\nAkron, OH 44308"
)


def _code(*lines):
    return "\n".join(("BEGIN:VCARD", "VERSION:3.0") + lines + ("END:VCARD",))


def _phones(f):
    return [(p["type"], p["number"]) for p in f["phones"]]


@pytest.mark.parametrize("tel", ["TEL;TYPE=CELL:330-555-0103", "TEL;TYPE=CELL:+13305550103", "TEL:3305550103"])
def test_qr_keeps_the_printed_phones(scan, tel):
    f, low = scan(CARD, _code("N:Whitt;Dana;;;", tel))
    assert _phones(f) == [("mobile", "330-555-0103"), ("work", "330-555-0101 ext. 22"), ("fax", "330-555-0104")]
    assert "phones" not in low and "phones" not in f["auto_fixed"]


def test_qr_that_differs_from_the_card_is_marked(scan):
    f, low = scan(CARD, _code("N:Whitt;Dana;;;", "EMAIL:dana.whitt@gmail.com", "TEL;TYPE=CELL:234-555-0177"))
    assert f["emails"] == ["dana.whitt@gmail.com", "dana@fallsroasters.com"]
    assert _phones(f)[0] == ("mobile", "234-555-0177") and len(f["phones"]) == 4
    assert {"emails", "phones"} <= low
    # the printed one is the same value misread: one entry, the code's
    f, _ = scan(
        CARD.replace("dana@fallsr", "dana@fa11sr").replace("0103", "0108"),
        _code("N:Whitt;Dana;;;", "EMAIL:dana@fallsroasters.com", "TEL;TYPE=CELL:330-555-0103"),
    )
    assert f["emails"] == ["dana@fallsroasters.com"] and [n for t, n in _phones(f) if t == "mobile"] == ["330-555-0103"]


@pytest.mark.parametrize(
    "who",
    [
        ("FN:Falls Roasters", "ORG:Falls Roasters"),
        ("N:Roasters;Falls;;;", "ORG:Falls Roasters"),
        ("ORG:Falls Roasters",),
    ],
)
def test_company_qr_does_not_replace_the_person(scan, who):
    f, _ = scan(CARD, _code(*who, "TEL;TYPE=WORK:330-555-0100", "EMAIL:info@fallsroasters.com"))
    assert (f["first_name"], f["last_name"], f["title"]) == ("Dana", "Whitt", "Sales Manager")
    assert f["company"] == "Falls Roasters"
    assert f["emails"] == ["dana@fallsroasters.com", "info@fallsroasters.com"]
    assert _phones(f)[0] == ("work", "330-555-0101 ext. 22") and _phones(f)[-1] == ("work", "330-555-0100")


def test_qr_of_a_person_with_a_surname_like_a_company_word(scan):
    card = CARD.replace("Dana Whitt", "Mark Churcb")
    for extra in ([], ["ORG:Falls Roasters", "TITLE:Head Roaster"]):
        f, _ = scan(card, _code("N:Church;Mark;;;", *extra))
        assert (f["first_name"], f["last_name"]) == ("Mark", "Church")
    assert f["title"] == "Head Roaster"
    f, _ = scan(CARD, _code("N:Church;Mark;;;", "ORG:Falls Roasters"))  # another person: the code's, as before
    assert (f["first_name"], f["last_name"]) == ("Mark", "Church")
    for company in (["FN:Taylor Realty"], ["FN:Roastery Office Group", "ORG:Falls Roasters"]):
        f, _ = scan(CARD, _code(*company))
        assert (f["first_name"], f["last_name"]) == ("Dana", "Whitt"), company


def test_qr_of_a_one_person_business(scan):
    # the code gives the person's own name as the company; the printed name was misread
    code = "BEGIN:VCARD\nVERSION:3.0\nN:{1};{0}\nFN:{0} {1}\nORG:{0} {1}\nTITLE:Broker\nEND:VCARD"
    for printed in ("Dana Whitrnan", "Dona Whitmon"):
        f, _ = scan(f"{printed}\nNorthfield Tools\n330-555-0142", code.format("Dana", "Whitman"))
        assert (f["first_name"], f["last_name"], f["title"]) == ("Dana", "Whitman", "Broker")
    # a company's own code still does not replace the person, also when the two look alike
    for printed, org in [("Dana Whitman", "Falls Roasters"), ("Taylor Hart", "Taylor Heating")]:
        f, _ = scan(f"{printed}\nNorthfield Tools\n330-555-0142", code.format(*org.split()))
        assert [f["first_name"], f["last_name"]] == printed.split()


def test_qr_name_without_parts_is_split_like_a_printed_one():
    v = lambda *x: [qr.parse_vcard(_code(*x))[k] for k in ("first_name", "last_name")]
    assert v("FN:Dr. Dana Whitt, CPA") == ["Dana", "Whitt"]
    assert v("FN:Mary Jo Keller") == ["Mary Jo", "Keller"]
    assert v("FN:Dana Whitt", "N:Dana Whitt;;;;") == ["Dana", "Whitt"]


# ---------------------------------------------------------------- address columns of the MC Trade file
@pytest.mark.parametrize(
    "text,want",
    [
        ("411 Wolf Ledges Pkwy Akron, OH 44311", ("411 Wolf Ledges Pkwy", "", "Akron", "OH", "44311")),
        (
            "411 Wolf Ledges Pkwy, Suite 105 Akron, OH 44311",
            ("411 Wolf Ledges Pkwy", "Suite 105", "Akron", "OH", "44311"),
        ),
        ("411 Wolf Ledges Pkwy • Akron, OH 44311", ("411 Wolf Ledges Pkwy", "", "Akron", "OH", "44311")),
        ("411 Wolf Ledges Pkwy - Akron, OH 44311", ("411 Wolf Ledges Pkwy", "", "Akron", "OH", "44311")),
        ("50 S Main St, Akron, Ohio 44308", ("50 S Main St", "", "Akron", "OH", "44308")),
        ("50 S Main St, Akron, Oh 44308 USA", ("50 S Main St", "", "Akron", "OH", "44308")),
        ("200 Virginia St, Charleston, West Virginia 25301", ("200 Virginia St", "", "Charleston", "WV", "25301")),
        (
            "1600 Pennsylvania Ave NW Washington, D.C. 20500",
            ("1600 Pennsylvania Ave NW", "", "Washington", "DC", "20500"),
        ),
        ("1 Cascade Plaza Akron, OH 44308", ("1 Cascade Plaza", "", "Akron", "OH", "44308")),
        ("1100 Broadway Akron, OH 44311", ("1100 Broadway", "", "Akron", "OH", "44311")),
        ("PO Box 1234 Akron, OH 44309", ("PO Box 1234", "", "Akron", "OH", "44309")),
        ("4567 State Route 18 Medina, OH 44256", ("4567 State Route 18", "", "Medina", "OH", "44256")),
        ("12 Main St St. Louis, MO 63101", ("12 Main St", "", "St. Louis", "MO", "63101")),
        ("100 Court St Akron, OH 44308", ("100 Court St", "", "Akron", "OH", "44308")),
        ("160 N Main St North Canton, OH 44720", ("160 N Main St", "", "North Canton", "OH", "44720")),
        ("12 Main St 4th Floor, Akron, OH 44308", ("12 Main St", "4th Floor", "Akron", "OH", "44308")),
        ("12 Main St Sterling Heights, MI 48310", ("12 Main St", "", "Sterling Heights", "MI", "48310")),
        ("12 Main St Ste400 Flat Rock, MI 48134", ("12 Main St", "Ste400", "Flat Rock", "MI", "48134")),
        ("12 Flower, Akron, OH 44308", ("12 Flower", "", "Akron", "OH", "44308")),
        ("Akron, OH 44308", ("", "", "Akron", "OH", "44308")),
    ],
)
def test_address_columns(text, want):
    assert tuple(mx.split_address(text).values()) == want and mx.address_split_ok(text)


def test_address_that_does_not_split_stays_whole_and_is_marked():
    # no known end of the street, or two readings: no guess in the City column
    for a in ("1100 Euclid Cleveland, OH 44115", "301 Elm St N Canton, OH 44720"):
        p = mx.split_address(a)
        assert p["address1"] == a.split(",")[0] and p["city"] == "" and not mx.address_split_ok(a)
    for a in ("Hauptstr. 12, 70173 Stuttgart, Germany", "88 Queen Street West, Toronto, ON M5H 2N2"):
        assert mx.split_address(a)["address1"] == a and not mx.address_split_ok(a)
    assert mx.address_split_ok("")


def test_unsplit_address_is_to_check_on_the_export_page(env):
    st, rev = env["store"], env["rev"]
    ids = [
        mk(ui, st, first_name="Ada", last_name=n, emails=[f"ada@{n.lower()}.io"], address=a)
        for n, a in (("Colsplit", "50 S Main St, Akron, Ohio 44308"), ("Nosplit", "1100 Euclid Cleveland, OH 44115"))
    ]
    for i in ids:
        ui.set_meta(i, batch="bADDR", batch_label="Addresses")
        r = rev.post(f"/api/cards/{i}", json={"status": "approved", "crm_action": "create_new"})
        assert r.status_code == 200, r.text
    d = rev.get("/api/export/check?status=approved_new&batch=bADDR").json()
    assert ids[1] in d["flagged"] and ids[0] not in d["flagged"], json.dumps(d)[:600]
