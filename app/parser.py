"""Business-card field parser v2: normalization + candidate scoring (no hardcoded cards).
Signals: regex/phonenumbers, first-name lexicon (gender_guesser, ~40k names), email<->name and domain<->company
cross-checks, title lexicon, address grammar (US + common intl), layout meta (header band, font size, column)."""

import re, unicodedata, phonenumbers
from difflib import SequenceMatcher
from .consistency import SHARED, _own_login
from .mctrade_export import EXT

try:  # required (requirements.txt). Without it first/last-name ordering is weaker, so say so loudly instead of silently differing.
    import gender_guesser.detector as _gg

    _GD = _gg.Detector(case_sensitive=False)
    NAME_LEXICON_ERROR = None
except Exception as _e:
    _GD = None
    NAME_LEXICON_ERROR = f"{type(_e).__name__}: {_e}"
    import logging as _lg, warnings as _w

    _msg = (
        "gender_guesser (first-name lexicon) is not installed: name parsing will be LESS accurate and differ from tested "
        f"installs. Fix: .venv/bin/pip install -r requirements.txt ({NAME_LEXICON_ERROR})"
    )
    _lg.getLogger("gac").error(_msg)
    _w.warn(_msg, RuntimeWarning, stacklevel=1)

EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
# audit 2026-10: 'tom@hillco.com.tel' -> a label word glued after a complete domain ('.tel' alone is a real ending, kept)
EMAIL_LABEL_TAIL = re.compile(
    r"(\.(?:com|org|net|edu|gov|biz|info|us|io|co|uk|ca|de))\.(?:tel|fax|cell|phone|ph|mob|mobile|web|www|email|mail|office|direct|main)$",
    re.I,
)


def clean_email(e):
    return EMAIL_LABEL_TAIL.sub(r"\1", e)


TLD = r"(?:com|org|net|edu|gov|io|co|us|biz|info|ai|app|de|uk|au|es|fr|it|kr|jp|ca|nz|ie|nl|be|ch|at|se|no|dk|vn|cn|hk|tw|in|mx|br)"
# audit 2026-10: common newer gTLDs / more ccTLDs ('raybuilds.tech' became the company). Only taken when written in lower case or after www/http.
NEW_TLDS = (
    "tech legal law pro dev me tv cc xyz online site store shop club live life world today agency studio design media digital solutions "
    "services consulting company group global network systems works team center care health dental clinic realty properties homes "
    "house build builders construction energy finance financial capital fund insurance money tax accountant partners management "
    "marketing events education academy school university college church art photography photos gallery cafe restaurant coffee bar "
    "farm garden auto cars repair plumbing tools supply equipment industries engineering fitness salon spa beauty coach expert email "
    "news blog press name mobi city ventures holdings enterprises international inc llc ltd eu fi pl pt ru gr tr il ae za sg my ph "
    "cz hu ro lu cl ar pe"
).split()
KNOWN_TLDS = set(TLD[3:-1].split("|")) | set(NEW_TLDS)  # one list for ui.SITE_TLDS to share
NEW_TLD = r"(?:" + "|".join(sorted(NEW_TLDS, key=len, reverse=True)) + ")"
URL = re.compile(
    rf"\b(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:{TLD}|{NEW_TLD})(?:\.[a-z]{{2}})?(?:/[^\s]*)?(?![\w@])",
    re.I,
)
# 2026-12: any ending after a written www. or http ('www.hillco.jobs'). An ending that is not on the lists above can be a
# misread one, so the website is then marked for a check instead of being left out.
URL_ANY = re.compile(
    r"\b(?:https?://(?:www\.)?|www\.)[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,18}\b(?:/[^\s]*)?(?![\w@])", re.I
)
SOCIAL = re.compile(
    r"(?:linkedin\.com/(?:in|company)/[\w-]+|(?:twitter|x)\.com/\w+|instagram\.com/[\w.]+|facebook\.com/[\w.]+|myspace\.com/[\w.]+|(?:twitter|instagram|ig|x)\s*:\s*@\w+|(?<![\w.])@[A-Za-z_]\w{2,}(?![\w.]*\.[a-z]))",
    re.I,
)
WEBMAIL = {
    "gmail",
    "hotmail",
    "yahoo",
    "outlook",
    "aol",
    "icloud",
    "live",
    "msn",
    "comcast",
    "att",
    "sbcglobal",
    "verizon",
    "terra",
    "me",
    "protonmail",
}
STATES = {
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
    "DC",
}
STATE_NAMES = r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|calif\.?|tex\.?|fla\.?|penn\.?|mass\.?"
COUNTRIES = r"usa|u\.s\.a\.?|united states|canada|spain|france|germany|deutschland|italy|korea|japan|china|australia|sri lanka|cyprus|sweden|norway|denmark|uk|united kingdom|england|ireland|mexico|brazil|india|vietnam|netherlands|belgium|switzerland|austria"
CITY_ST_ZIP = re.compile(
    rf"\b[A-Za-z][A-Za-z .'-]+(?:\s+\d{{1,2}})?(?:,\s*(?:{'|'.join(STATES)}|{STATE_NAMES})\.?(?:\s+\d{{5}}(?:-\d{{4}})?)?|\s+(?:{STATE_NAMES})\.?)\b(?!\w)",
    re.I,
)
US_ZIP = re.compile(rf"\b(?:{'|'.join(STATES)}|{STATE_NAMES})\.?,?\s+\d{{5}}(?:-\d{{4}})?\b", re.I)
INTL_POST = re.compile(
    r"(?:^|[\s,])(?:[A-Z]-?)?\d{4,5}\s+[A-Z][\w\u00C0-\u017F-]+|\b[A-Z][a-z]+,?\s+\d{4,5}\b(?!\s*-?\d)"
)
COUNTRY = re.compile(rf"(?:^|,\s*|\s)(?:{COUNTRIES})\.?$", re.I)
STREET_WORDS = r"st|street|str|strasse|straße|ave|av|avenue|rd|road|blvd|boulevard|dr|drive|ln|lane|way|pkwy|parkway|ct|court|pl|place|hwy|highway|sq|square|plaza|circle|cir|terrace|ter|broadway|trail|tr|pike|row|mawatha|weg|gasse|platz|ring|allee|calle|via|rue|camino|campos"
STREET = re.compile(
    rf"^\s*(?:no\.?\s*)?\d{{1,6}}[a-z]?(?:-\d+)?,?\s+.*\b(?:{STREET_WORDS})\b\.?|^(?:c/|calle|rue|via|avenida)\b.*\d|^[A-Z][\w\u00C0-\u017F]*(?:{STREET_WORDS})\.?\s+\d+|\b(?:p\.?\s?o\.?\s*box|postfach|box)\s+\d+|^\s*\d{{1,6}}\s+[A-Z][\w.]*(?:\s+[A-Z][\w.]*){{0,3}}\s*(?:,|$)|\b(?:suite|ste\.?|#)\s*\d+",
    re.I,
)
# audit 2026-10: a floor/building/unit line between the street and the city stays in the address ("3rd Floor")
UNIT = re.compile(
    r"^(?:\d{1,3}(?:st|nd|rd|th)\s+(?:floor|fl)\.?|(?:floor|fl|level|unit|apt|room|rm|bldg|building|tower)\.?\s*#?\s*[\w-]{1,5})$",
    re.I,
)
LABEL = re.compile(
    r"^(tel\.?|mailing|mail|postal|visitors?( and deliveries)?|deliver(?:y|ies)|shipping|physical|street|location|headquarters|hq|address|postanschrift|hausanschrift|anschrift|telephones?|phones?|references)\b[\w &]*:?$",
    re.I,
)
OTHER_ADDR_LABEL = re.compile(r"visitor|deliver|physical|location|shipping|hausanschrift", re.I)
# OSS re-check 2026-10-15: the label and the address on ONE line ("Visitors and deliveries: 47 N Main St")
INLINE_ADDR_LABEL = re.compile(
    r"^((?:mailing|mail|postal|visitors?(?: and deliveries)?|deliver(?:y|ies)|shipping|physical|street|location|headquarters|hq|office|address|postanschrift|hausanschrift|anschrift)(?:\s+address)?)\s*:\s*(\S.*)$",
    re.I,
)
TITLE_WORDS = r"president|ceo|cfo|coo|cto|cio|cmo|owner|owners|founder|co-founder|director|directeur|directora?|manager|vp|svp|evp|vice|officer|partner|chair|chairman|chairwoman|coordinator|specialist|engineer|consultant|analyst|associate|executive|realtor|attorney|lawyer|counsel|agent|advisor|adviser|sales|marketing|lead|head|principal|supervisor|administrator|representative|secretary|journalist|author|writer|editor|photographer|designer|artist|coach|scout|technologist|developer|programmer|architect|accountant|cpa|broker|producer|professor|dean|instructor|teacher|nurse|physician|doctor|dentist|therapist|pastor|treasurer|member|candidate|senator|congressman|mayor|commissioner|trustee|recruiter|recruitment|admissions|strategist|planner|assistant|intern|clerk|technician|mechanic|chef|baker|stylist|trainer|organizer|ambassador|attaché|attache|manager,|gm|md|principal|superintendent|controller|comptroller|auditor|underwriter|banker|lender|officer|liaison|navigator|curator|librarian|registrar|counselor|notary|appraiser|inspector|electrician|plumber|paralegal"
TITLE = re.compile(rf"\b({TITLE_WORDS})\b", re.I)
COMPANY = re.compile(
    r"\b(inc|incorporated|llc|l\.l\.c|llp|ltd|limited|corp|corporation|co\.|company|group|bank|hospital|university|college|associates|partners|solutions|services|industries|chamber|foundation|clinic|law|consulting|systems|tire|rubber|realty|insurance|construction|labs?|gmbh|ag|s\.a\.|sa|plc|pty|enterprises|entertainment|designs?|studios?|media|trading|computer|computers|games|restaurant|cafe|center|centre|galeria|gallery|embassy|agency|institute|team|club|association|society|council|network|holdings|capital|financial|partners|technologies|technology|tech|electronics|motors|works|werke|aktiengesellschaft|foods|market|press|publishing|records|radio|realty|properties|homes|builders|dental|medical|health|healthcare|pharmacy|church|ministries|school|academy|museum|hotel|inn|resort|salon|spa|fitness|logistics|transport|manufacturing|supply|supplies|wikimedia|wikipedia)\b",
    re.I,
)
# 2026-12: what a shop is called and a person seldom is. For a name nothing else on the card backs ('Rose Garden' above a street
# address, see names_nobody in parse): too common in last names and slogans to be in COMPANY
SHOP = re.compile(
    r"\b(baker(?:y|ies)|bistro|books?|bookstore|boutique|brewery|bridal|burgers?|cafe|catering|chocolates|cleaners|coffee|"
    r"crafts|dairy|deli|diner|dining|fashions?|florists?|flowers|furniture|gardens?|gifts|grill|grocery|hardware|"
    r"jewel(?:er|ers|ry)|kitchen|laundry|liquors?|market|motors|nursery|orchards?|palace|photography|pizza|pizzeria|salon|"
    r"shoes|spa|steakhouse|sushi|tavern|toys|winery)\b",
    re.I,
)
DEPT = re.compile(
    r"\b(school of|department|dept\.?|college of|division of|office of|center for|institute (?:of|for)|faculty of)\b|\b\w+ division$|\b\w+ department$",
    re.I,
)
DEPT_HEAD = re.compile(r"\b(school|college|department|institute|center|centre|division|faculty)$", re.I)
# A role can name its unit ("Dean of the College of Nursing"). Other words
# in TITLE, such as "marketing" or "admissions", can be units in their own right.
_ROLE = re.compile(rf"\b(?!(?:sales|marketing|recruitment|admissions|vice|member)\b)(?:{TITLE_WORDS})\b", re.I)
# A profession is stronger evidence immediately after a full name than anywhere
# else on a card. Don't add these words to TITLE, which also rejects names.
_OCCUPATION = re.compile(
    r"\b(?:adjuster|apprentice|archivist|assembler|attendant|auctioneer|biologist|bookkeeper|buyer|"
    r"captain|carpenter|cashier|chemist|contractor|custodian|dispatcher|economist|educator|estimator|"
    r"examiner|fabricator|fellow|geologist|historian|investigator|lecturer|machinist|musician|operator|"
    r"optometrist|pharmacist|pilot|psychologist|receptionist|researcher|scientist|surgeon|surveyor|"
    r"teller|trader|translator|tutor|veterinarian|welder)$",
    re.I,
)
_WRAP = re.compile(r"(?:\bof|\bfor|[,&:-])$", re.I)
_UNIT = re.compile(
    r"^(?:bureau|unit|team|program|centre|school|division) (?:of|for) |\b(?:affairs|relations|resources|"
    r"communications|engagement|outreach|operations|management|services|support|development|programs?|"
    r"planning|technology|office|bureau|unit|team|success|research|administration|compliance|division|"
    r"partnerships|strategy|training|advancement|initiatives|marketing|analytics|education)$",
    re.I,
)
# 2026-12: letters printed after a name, written here without dots, hyphens and spaces. After a comma the shape alone decides
# (_is_cred), so the list only has to know the ones that follow a name without a comma ('Karen Walsh CCIM').
CREDS = set(
    "aams abr aca acsw aia aicp aif apr aprn arnp arm asid asla ba bcba bs bsn cae capm cbap ccc cce ccim ccna cdfa cdt cebs "
    "cecd cfa cfe cfm cfp cfre cgma chfc chst cia cic cima cisa cism cisr cissp cla clu cma cmp cne coa cpa cpcu cplp cpm cpp cpsm "
    "crc cre crm crna crnp crpc crs csm csp ctp dba dc dds dmd dmin dnp do dpm dpt dvm ea edd edfp eds eit epa esq faap facc "
    "facep fache facs faia fasla gphr gri ii iii iom iv jd jr lcsw ld ldn leedap leedga licsw lisw lisws llm lmft lmhc lmsw lpc "
    "lpcc lpccs lpn lsw lutcf ma march mba mcc md mdiv med mfa mha mpa mph mpp ms msed msn msw nccpa ncarb ncidq np od otr otrl "
    "pa pac pcc pe pg pharmd phd phr pls pmp psyd pt ra rcdd rd rdh rdn ricp rls rn rph rpa scp shrmcp shrmscp sior slp sphr sr "
    "sres thd vmd".split()
)
# also letters after a name when written like a word ('Phd', 'Esq'); the others need capitals or dots
CREDS_ANYCASE = set("cfa cfp cpa dds dmd dvm esq ii iii iv jr mba phd pmp rn sr".split())
# people are called this too ('Tony Do', 'Anna Ma'): without a comma the rest of the line has to say which it is
CREDS_OR_NAME = {"ba", "do", "ea", "ma", "march", "md", "ms", "pa", "pe", "ra"}


def _letters(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


def _cred_text(t):
    """One printed credential, with letters the reader mixes up put right ('AlA' -> 'AIA', 'Esg.' -> 'Esq.')."""
    t = t.strip(" ,;*()\u00ae")
    if re.fullmatch(r"(?i)es[g9]\.?", t):
        t = t[:2] + "q" + t[3:]
    if _letters(t) not in CREDS and _letters(t.replace("l", "I")) in CREDS:
        t = t.replace("l", "I")
    if (
        len(t) <= 4
        and "." not in t
        and not re.search("[A-Z]", t[1:])
        and _letters(t) in CREDS - {"edd", "eds", "esq", "jr", "med", "phd", "sr", "thd"}
    ):
        t = t.upper()
    return t


def _cred_shape(t):
    """Short, and capitals or dots like letters after a name have: 'IOM', 'CEcD', 'SHRM-SCP', 'M.Ed.', 'OTR/L'."""
    t = t.strip(",;*()\u00ae")
    return bool(re.fullmatch(r"[A-Z][A-Za-z.&/-]{1,8}", t)) and bool(
        re.search(r"[A-Z].*[A-Z]|[A-Za-z]\.[A-Za-z]", t) and not re.match(r"(Mc|Mac|O|D|De|La|Le|Van)[A-Z][a-z]{2}", t)
    )


# 2026-12: words that stand in front of a job title ('Dana Whitman General Manager'); TITLE itself starts at 'Manager'
TITLE_LEAD = set(
    "account area art assistant associate branch business certified chief client commercial community creative credit deputy "
    "development district estate event events executive field finance general global graphic insurance interim it junior lead "
    "leasing licensed life loan managing master membership mortgage music national office operations plant product production "
    "program project property public real regional registered relations research residential retail safety senior service shop "
    "software sr staff state store team territory training wealth web".split()
)
JOB_SURNAMES = {"baker", "clerk", "coach", "dean", "head", "mayor", "nurse"}  # 'Tom Baker' is a person


PTYPES = [
    ("fax", r"\b(f|fax|facsimile|telefax)\b"),
    ("mobile", r"\b(c|cel[li1]?|cellular|m|mob|mobil|mobile|hp|handy|portable)\b"),
    ("home", r"\b(h|home|resid|residence|res)\b"),
    ("work", r"\b(o|off|office|p|ph|phone|t|tel|telephone|w|work|direct|d|main|toll[- ]?free)\b"),
]
OLD_EXCH = re.compile(r"(?:\(\d{3}\)\s*)?\b[A-Z][A-Za-z]{1,9}\s?\d-\d{4}\b")
GENERIC_PHONE = re.compile(r"(?<![\w/])\+?\(?\d[\d ()./-]{4,}\d(?![\w])")


def phone_digits_ok(num):
    """2026-12: does the number have a possible length? With a '+' 10 to 15 digits; without one it is a US number: 10 digits,
    or 11 that start with 1 ('(4409555-0174' is a misread, not a phone). A number that starts with 0 is dialled abroad.
    An extension does not count."""
    num = re.sub(r"(?i)[\s,;]*\b(?:opt|option|press)\b\.?\s*\d+\s*$", "", EXT.sub("", str(num or "")))
    d = re.sub(r"\D", "", num)
    if num.strip().startswith("+"):
        return len(d) == 11 if d.startswith("1") else 10 <= len(d) <= 15
    return len(d) == 10 or len(d) == 11 and d[0] == "1" or 10 < len(d) <= 15 and d[0] == "0"


def _ptype(s):
    """The phone type whose label pattern appears in s, or None."""
    for k, p in PTYPES:
        if re.search(p, s):
            return k
    return None


PARTICLES = {"van", "de", "von", "der", "den", "da", "di", "la", "le", "du", "del", "della", "dos"}
SAINTS = {"st", "san", "santa", "los", "las", "el", "al"}  # 2026-12: 'St. John', 'San Miguel', 'El Amin'
PARTICLES |= SAINTS | {"ter", "ten"}


def _particle(w):
    return w.lower().strip(".") in PARTICLES


def surname(s):
    """audit 2026-10: the last word plus the particles before it ('van der Meer', 'de la Cruz'), not just 'Meer'."""
    p = (s or "").split()
    k = len(p) - 1
    while k > 0 and _particle(p[k - 1]):
        k -= 1
    return " ".join(p[k:]) if p else ""


def _first_name(tok):
    tok = (tok.split() or [""])[0]  # 'Mary Jo': the first half decides
    if not _GD or len(tok) < 2 or tok.lower() == "the":  # 2026-12: on the list, but 'THE KETTLE' is a shop
        return False
    return _GD.get_gender(tok.capitalize()) != "unknown"


# 2026-12: second halves of a double first name ('Mary Jo', 'Jo Ann', 'Billy Ray', 'John Paul', 'Juan Carlos')
DOUBLE_FIRST = set(
    "ann anna anne antonio beth bob carlos elena ellen grace jane jean jo joe jose kate kay lee lou louise luis lynn lynne mae maria "
    "marie may pat paul pierre rae ray rose ruth sue".split()
)


def split_person(words, locals_=()):
    """2026-12: name words -> (first name, last name, sure). The words in between used to be dropped without a mark.
    A double first name stays together ('Mary Jo Keller'), and both last names are kept when the email shows them ('Maria
    Garcia Lopez', mgarcialopez@ or mgarcia@). A full word that is still left over is dropped as before, but then the name
    is not sure, unless the email leaves it out too (john.smith@). locals_: the part before '@' of each email, letters only."""
    first, last = words[0], surname(" ".join(words[1:]))
    mid = [w for w in words[1 : len(words) - len(last.split())] if len(w.strip(".")) > 1]
    f_, l_ = _letters(first), _letters(last)
    joined = _letters("".join(mid))
    if not mid or not f_:
        return first, last, True
    if len(f_) == 1 and _first_name(mid[0]):
        return f"{first} {mid[0]}", last, len(mid) == 1  # 'J. David Smith'
    if _first_name(first.strip(".")) and _first_name(mid[0]):
        if mid[0].lower() in DOUBLE_FIRST or any(lp.startswith(f_ + _letters(mid[0])) for lp in locals_):
            return f"{first} {mid[0]}", last, len(mid) == 1
    two = {f_[0] + joined + l_, joined + l_, joined + l_ + f_[0], f_[0] + joined, joined + f_[0]}
    if not _first_name(mid[-1]):
        two |= {f_ + joined + l_, f_ + joined}
    # a job title is no second last name: dwhitman@ is Whitman's, not 'Whitman Owner'
    if any(lp in two for lp in locals_) and not TITLE.search(last):
        return first, f"{' '.join(mid)} {last}", True
    return first, last, any(lp in (f_ + l_, l_ + f_) for lp in locals_)


def _ascii(s):
    """Letters a-z only, accents taken off: 'Ordóñez' -> 'ordonez' (as an email spells it)."""
    s = unicodedata.normalize("NFKD", (s or "").replace("ß", "ss"))
    return re.sub(r"[^a-z]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def name_by_email(first, last, emails):
    """What the person's own email says about the printed name -> (last name to use instead or '', name needs a check).
    The last name is only replaced by a whole pattern (jdoe, john.doe, doej, doe) with a last name a letter or two away from
    the printed one: a misread. A shortened login (pschneid@), a middle initial (crallen@), an accent or a nickname
    (steve.miller@) never changes it. The first name is never changed. Both are marked when the email differs by a letter."""
    f_, l_, fix, check = _ascii(first), _ascii(last), "", False
    if len(l_) < 2 or not f_:
        return "", False
    near = lambda a, b, r=0.75: SequenceMatcher(None, a, b).ratio() >= r
    plain = re.fullmatch("[a-z]{4,}", last.lower())
    for e in emails:
        parts = [x for x in map(_letters, re.split(r"[._-]", e.split("@")[0])) if x]
        lp = "".join(parts)
        if not lp:
            continue
        # the mailbox without the first name or its initial, at either end
        xs = [lp[len(q) :] for q in (f_, f_[0]) if lp.startswith(q)]
        xs += [lp[: -len(q)] for q in (f_, f_[0]) if lp.endswith(q)]
        if l_ in [*xs, lp] or any(len(x) >= 4 and l_.startswith(x) for x in xs):  # as printed, or a shortened login
            fix, check = "", False
            break
        # the last name is right, so what is left over is the first name: 'Timothv' and timothy.burke@
        rest = lp[len(l_) :] if lp.startswith(l_) else lp[: -len(l_)] if lp.endswith(l_) else ""
        if rest and (len(parts) == 1 or l_ in parts):
            swap = (
                len(rest) == len(f_) and sum(map(str.__ne__, rest, f_)) == 1
            )  # 'Mare' and marc.schroeder@: both are names
            if swap or rest != f_ and near(rest, f_, 0.7) and _first_name(rest) and not _first_name(f_):
                check = True
            continue
        if len(parts) > 1:  # both halves misread: 'Robcrt Burk' and robert.burke@
            xs += [b for a, b in ((parts[0], parts[-1]), (parts[-1], parts[0])) if near(a, f_, 0.7)]
        for x in xs + ([lp] if lp[0] == l_[0] else []):
            if len(lp) == 8 and len(x) < len(l_) and x[-2:] != l_[-2:]:
                continue  # a login cut at 8 letters: see below. 'whitman' and 'Whitrnan' end the same: not cut
            off = abs(len(x) - len(l_))
            # 'giosue.veltroni@' and 'ETRONI': two letters gone is fine when the first name stands apart
            if (
                len(x) >= 4
                and plain
                and near(l_, x)
                and (off <= 1 or off == 2 and len(parts) > 1 and near(l_, x, 0.85))
            ):
                fix = fix or x.capitalize()
            elif off == 0 and x != lp:  # an accented or a very short last name with one other letter
                check = check or near(l_, x) or len(x) < 4 and sum(map(str.__ne__, x, l_)) == 1
        if lp[0] == f_[0] and len(lp) > 5:
            mid, cut = lp[2:], lp[1:]
            if len(mid) == len(l_) and near(l_, mid):  # a middle initial: 'Lvcas' and mrlucas@
                check = True
            if len(cut) < len(l_) and cut != l_[: len(cut)] and near(l_[: len(cut)], cut):  # 'Davcnport' and tdavenpo@
                check = True
    return fix, check or bool(fix)


def _boxes(words):
    """The usual mailboxes of a name, letters only: mbaker, mark.baker, bakerm, mrbaker, d.vanhorn."""
    a, *rest = map(_letters, words)
    ends = {"".join(rest), _letters(surname(" ".join(words[1:])))}
    return {x for b in ends if a and b for x in (a + b, a[0] + b, b + a[0])}


def split_name_line(l, locals_=(), least=2):
    """2026-12: a printed name line -> (name, letters after it, title, sure). 'Jane Doe, CPA, Partner' -> ('Jane Doe', ['CPA'],
    'Partner', True). Once `least` name words stand before the first comma the name ends there; without a comma, letters
    known as credentials are taken off the end. Before, every word that was not on a short list became the last name."""
    title, sure = [], True
    # 'Karen Walsh.IOM', 'Lucas.cpa': the comma read as a full stop; 'RussellCPA': not read at all
    l = re.sub(
        r"(?<=[A-Za-z]{3})[.;:]\s*(?=([A-Za-z][A-Za-z.-]*))",
        lambda m: ", " if _letters(m.group(1)) in CREDS or _cred_shape(m.group(1)) else m.group(0),
        l,
    )
    l = re.sub(r"(?<=[a-z]{2})(?=[A-Z]{2,5}$)", " ", l)
    segs = [x.strip() for x in re.split(r",|\s[|-]\s", l) if x.strip(" .")]
    if not segs:
        return l, [], "", True
    words, creds = segs[0].split(), []

    def in_mail(w):
        return len(_letters(w)) >= 3 and any(_letters(w) in lp for lp in locals_)

    def van(w):
        # a word that needs another one behind it; Le is often the whole last name ('Joy Le Owner', 'KIM LE PA')
        return _particle(w) and _letters(w) != "le"

    # 2026-12: a job title printed beside the name without a comma ('Dana Whitman Owner', 'Dana Whitman General Manager')
    if _first_name(words[0]) or any(
        lp in (words[0][:1].lower() + _letters(w), _letters(w) + words[0][:1].lower())
        for lp in locals_
        for w in words[1:2]
    ):
        k = next(
            (
                k
                for k in range(2, len(words))
                if TITLE.match(" ".join(words[k:]))
                and _letters(words[k]) not in CREDS
                and sum(len(w.strip(".")) > 1 for w in words[:k]) > 1  # 'Mark R. Baker': the last name, no baker
            ),
            0,
        )
        n = len(words)
        while n > 2 and _letters(_cred_text(words[n - 1])) in CREDS:
            n -= 1  # 'Mary Ann Baker CPA': the letters are taken off below
        if k and (van(words[k - 1]) or k == n - 1 and _boxes(words[:n]) & set(locals_)):
            k = 0  # 'Tamara Van Coach', or 'Juan Carlos Pastor' with jpastor@: the last name, not a job
        elif k and k == n - 1 and _letters(words[k]) in JOB_SURNAMES:
            # 'Mary Ann Baker' is her last name, 'Dana Whitman Coach' is a job. 'Laura Lee Nurse' can be both: llee@ says Lee,
            # but maryann@ says nothing about 'Mary Ann Baker'
            double = k == 2 and _letters(words[1]) in DOUBLE_FIRST and _letters(words[0] + words[1])
            ends = bool((_boxes(words[:k]) - {double}) & set(locals_))
            k = 0 if _first_name(words[k - 1]) and not ends else k
            sure = (
                in_mail(words[k - 1])
                if k
                else n == len(words) or _letters(words[1]) in DOUBLE_FIRST and double not in locals_
            )
        while k > 2 and _letters(words[k - 1]) in TITLE_LEAD:
            k -= 1
        # 'Austin Branch Manager' is a job alone, no Austin Branch
        if k and _letters(words[1]) not in TITLE_LEAD and not COMPANY.search(" ".join(words[:k])):
            title, words = [" ".join(words[k:])], words[:k]

    # letters without a comma, last word first
    while len(words) > least and sum(len(w.strip(".")) > 1 for w in words[:-1]) >= least:
        t, pair = words[-1], _letters("".join(words[-2:]))
        if (
            len(words) > least + 1
            and len(_letters(words[-2])) <= 4
            and pair in CREDS | {"phd"}
            and _cred_shape(words[-2][:1] + "." + t)
        ):
            creds.insert(0, " ".join(words[-2:]))  # 'M. Ed.', 'LEED AP'
            words = words[:-2]
            continue
        # capitals only tell letters from a name when the last name is not printed in capitals too ('Ana GARCIA LOPEZ')
        k, mixed = _letters(_cred_text(t)), not all(w.isupper() for w in words[least - 1 : -1])
        known = k in CREDS and (_cred_shape(t) or k in CREDS_ANYCASE)
        # the email decides first: jma@ is Anna Ma's, kwalsh@ is Karen Walsh's
        if any(lp in (_letters(words[0]) + k, words[0][0].lower() + k, k + words[0][0].lower()) for lp in locals_):
            break
        # kscott@ ends at 'Scott', so what follows is no last name; maryann@ says nothing about 'Mary Ann COLE'
        double = len(words) == 3 and _letters(words[1]) in DOUBLE_FIRST and _letters(words[0] + words[1])
        ends = not known and len(k) <= 4 and bool((_boxes(words[:-1]) - {double}) & set(locals_))
        if known and k not in CREDS_OR_NAME:
            pass
        elif van(words[-2]) and _boxes(words) & set(locals_):
            break  # 'MINH VAN DO' with mvando@
        elif ends and _cred_shape(t) and (mixed or len(k) > 2 and not re.search("[aeiouy]", k)):
            sure = sure and mixed  # 'KAREN SCOTT CMRP'
        elif not _cred_shape(t) or not (mixed or in_mail(words[-2]) or known and k in {"md", "pa", "pe"}):
            sure = sure and not known and not ends
            break
        elif not known and (
            in_mail(t)
            or _particle(words[-2])
            or (len(k) > 4 or len(k) == 4 and bool(re.search("[aeiou]", k)))
            + _first_name(words[-2])
            + (not mixed or not in_mail(words[-2]))
            >= 2
        ):
            # 'KAREN SCOTT CAMS' or a last name such as 'RUIZ': a person has to look
            sure = sure and not (ends or mixed and double in locals_)
            break  # 'MARY BETH KELLER', 'PETER VAN DYKE', 'Robert James KIM': a last name in capitals
        elif not in_mail(words[-2]) or not known and not mixed or double in locals_:
            sure = False
        creds.insert(0, _cred_text(t))
        words.pop()
    name = " ".join(words)
    if len([w for w in words if len(w.strip(".")) > 1]) < least:
        return l, [], "", True  # one word before the comma: 'Smith, John', or a list of names
    for seg in segs[1:]:
        w = seg.split()
        if re.search(r"\d", seg):
            continue  # 'Owner, License #4521'
        if _letters(seg) in CREDS:
            creds.append(_cred_text(seg))
            continue
        while w and not title and (_letters(_cred_text(w[0])) in CREDS or _cred_shape(w[0]) and not TITLE.search(seg)):
            creds.append(_cred_text(w.pop(0)))
        seg = " ".join(w)
        if not seg:
            continue
        if TITLE.search(seg) or title:
            title.append(seg)
        elif len(w) == 1 and len(_letters(seg)) <= 4:
            creds.append(_cred_text(seg))  # 'Esg.', 'Ph': misread or unknown letters
        else:
            sure = False  # a place, a company, a second name: not part of this name
    # 'Maio Thomas, Esg': one letter on this line was misread for certain, and the first name is not a known one either
    if any(re.fullmatch(r"(?i)es[g9]\.?", x.strip(" .")) for x in l.split()) and not _first_name(words[0]):
        sure = False
    return name, creds, ", ".join(title), sure


def _person_despite_title(name):
    """'Tom Baker', 'Mark R. Baker' and 'Mary Ann Baker' are people although 'baker' is a job."""
    w = name.split()
    return (
        len(w) > 1
        and w[-1].lower() in JOB_SURNAMES
        and all(_first_name(x) or k and len(_letters(x)) == 1 for k, x in enumerate(w[:-1]))
    )


def _name_reading(line, seconds, logins):
    """Prefer another reading of these pixels only if a complete personal login supports it.
    Do not expand initials, replace a known given name with a nickname, or drop accents."""
    head, comma, rest = line.partition(",")
    if not re.fullmatch(r"[A-Za-z0-9]{2,40}(?: [A-Za-z]{2,40}\.?)?", head):
        return line
    given, space, family = head.rstrip(".").lower().partition(" ")
    for second in seconds:
        name, _, letters = second.partition(",")
        pair = name.split()
        if len(pair) != 2 or not all(re.fullmatch("[A-Za-z]{2,40}", p) for p in pair):
            continue
        first, last = (p.lower() for p in pair)
        full = any(first + sep + last in logins for sep in ("", ".", "_", "-"))
        # A comma and a final letter can disappear ("LaneEs." vs "Lane, Esq.").
        # Keep the complete name and letters only if the login ends at this surname.
        if given == first and family.startswith(last) and not comma and (full or first[0] + last in logins):
            tail, cred = family[len(last) :], _letters(letters)
            if (
                len(tail) >= 2
                and cred in CREDS
                and tail in (cred, cred[:-1])
                and re.fullmatch(r"[A-Z][A-Za-z.-]{1,10}", letters.strip())
            ):
                return second
        if not full or not _first_name(first):
            continue
        if space:
            if (
                _first_name(given)
                or family != last
                or len(first) != len(given)
                or sum(map(str.__ne__, given, first)) != 1
            ):
                continue
        elif given != first + last:
            continue
        return " ".join(pair) + comma + rest
    return line


def _heading_spaces(line, seconds):
    """Restore a heading or role boundary when both readers agree on every character."""
    if "@" not in line and not re.search(r"\d", line):
        for second in seconds:
            if len(second.split()) > len(line.split()) and "".join(second.split()) == line.replace(" ", ""):
                checks = (COMPANY, _ROLE, DEPT) if line.isupper() else (_ROLE,)
                if any(rx.search(second) and not rx.search(line) for rx in checks):
                    return " ".join(second.split())
    return line


def _norm_line(l):
    l = unicodedata.normalize("NFKC", l)
    if sum(ord(c) < 0x250 for c in l) >= 0.6 * max(len(l), 1):
        l = "".join(c for c in l if ord(c) < 0x2000)
    l = re.sub(r"\s+", " ", l).strip(" |\u2022\u00b7\u2014*~")
    l = re.sub(r"\b([A-Z])\.(?=[A-Z][a-z])", r"\1. ", l)  # "A.Smith" -> "A. Smith"
    l = re.sub(r"(,\s*)0([A-Z])(?=\s*\d{5})", r"\1O\2", l)  # ",0H44106" -> ",OH44106"
    l = re.sub(r"\b([A-Z]{2})(\d{5})\b", r"\1 \2", l)  # "OH44106" -> "OH 44106"
    l = re.sub(r"^(\d{2,5})[lI](?=\s)", r"\g<1>1", l)  # "291l Cedar" -> "2911 Cedar"
    if not COMPANY.search(l) or re.search(rf"\b(?:{STREET_WORDS})\b", l, re.I):  # '5S Solutions LLC' is a firm
        l = re.sub(r"^(\d{1,6})(?=[NSEW](?:\b|[A-Z][a-z]))", r"\1 ", l)  # "410W Market St" -> "410 W Market St"
        l = re.sub(r"^(\d{1,6} [NSEW])(?=[A-Z][a-z])", r"\1 ", l)  # "410 WMarket St"
    l = re.sub(r"\b(P\.?\s?[O0]\.?\s?Box)(?=\d)", r"\1 ", l, flags=re.I)  # "PO Box8820"
    l = re.sub(r"(?<=[A-Za-z] )(\d+) [Il|] (?=[A-Z][A-Za-z]+,? (?!St))", r"\1, ", l)  # "PO Box 6950 I Stow, OH 44224"
    m = re.match(
        r"^(\d[\dOoIl|ig]{1,5})(?=\s|[A-Z][a-z])", l
    )  # OSS re-check 2026-10-15: "25o8 Jonathan Terrace Ave" lost the
    if m and not m.group(1).isdigit():  # whole street line; fixed only when the result reads as a street
        # 2026-12: also i / g ("4i0 W Market St", "401gFoster Mall Ave") and a number glued to the street
        fx = m.group(1).translate(str.maketrans("OoIl|ig", "0011119")) + " " + l[m.end() :].lstrip()
        if STREET.search(fx) and not STREET.search(l):
            l = fx
    l = re.sub(r"\bP\.?\s?0\.?\s*(?=Box\b)", "P.O. ", l, flags=re.I)  # "P.0. Box" (zero for O) -> "P.O. Box"
    if "@" not in l and not re.search(r"www|https?:|\.[a-z]{2,3}\b", l):
        l = re.sub(r"^(\d{1,6})(?=[A-Z][a-z])", r"\1 ", l)  # "5811Jones" -> "5811 Jones"
        l = re.sub(r"(?<=[a-z]{4})(?=[A-Z][a-z]{2,})", " ", l)  # "CourseAve" -> "Course Ave" (keeps McX/LaX/DeX)
        l = re.sub(
            r"\b(Division|School|Office|Department|College|Institute|Center|Centre|Faculty)(of|for)\b", r"\1 \2", l
        )
    l = re.sub(r"(https?)\s*:\s*/\s*/\s*", r"\1://", l, flags=re.I)
    l = re.sub(r"\s*@\s*", "@", l)
    l = re.sub(r"(?<![\w.@/])[1Il](?=www\.)", "", l, flags=re.I)  # 'lwww.acme.com': a '|' in front of the website
    if "@" in l or re.search(r"\bwww\s*\.|https?:|\.\s?(com|org|net|edu)\b", l, re.I):
        l = re.sub(r"(?<=\w)\s*\.\s+(?=\w)|(?<=\w)\s+\.\s*(?=\w)", ".", l)
        l = re.sub(r"\b(e-?mail|email|web|www)\s*:\s*", lambda m: m.group(0).strip() + " ", l, flags=re.I)
    return l


ACRONYMS = {
    "CEO",
    "CFO",
    "COO",
    "CTO",
    "CIO",
    "CMO",
    "CRO",
    "CPO",
    "CISO",
    "SVP",
    "EVP",
    "AVP",
    "VP",
    "HR",
    "IT",
    "PR",
    "LLC",
    "LLP",
    "PLLC",
    "PC",
    "USA",
    "CPA",
    "MBA",
    "CFP",
    "RN",
    "MD",
    "DDS",
    "ESQ",
    "PE",
    "AIA",
    "UPS",
    "IBM",
    "GAC",
    "NASA",
    "OSU",
    "UA",
}


def _tc_word(w):
    # round 22 (reviewer r21): job-title acronyms such as CFO stay in capitals ('Cfo' was a misread look)
    if re.sub(r"[^A-Z]", "", w) in ACRONYMS and w.isupper():
        return w
    if w.isupper() and len(w) > 2 and not re.search(r"\d", w):
        return w.capitalize()
    return w


def _tc(s):
    if not s.isupper():
        return s
    return " ".join(_tc_word(w) for w in s.split())


_LOOK = re.compile(r"(?<![A-Za-z])[\(\d][\dOoIl|()\-. ]{6,}\d(?![A-Za-z])")


def fix_phone_lookalikes(ln):
    """v0.4.1 #3 (datamanager H1): 'T (33O) 555-0178' / '555-O102': a letter O, l or I inside a phone number is a misread
    digit. It is turned into the digit so no digit is dropped (the field is then marked changed and flagged for a check)."""

    def f(m):
        t = m.group(0)
        if sum(c.isdigit() for c in t) < 5 or not re.search(r"[OoIl|]", t):
            return t
        return re.sub(
            r"(?<=[\d(\-])[OoIl|](?=[\d)\-]|[OoIl|]\d)|(?<=\d)[OoIl|]|[OoIl|](?=\d)",
            lambda x: x.group(0).translate(str.maketrans("OoIl|", "00111")),
            t,
        )

    return _LOOK.sub(f, ln)


PHONE_LABEL = re.compile(r"(?:tele)?phone|tel|fax|facsimile|cel(?:l(?:ular)?)?|mobile|office|direct|work|home", re.I)


def _phones(lines, used):
    out, seen = [], set()
    # 2026-12: 'Fax' on a line of its own names the number on the next line, when every such label has a number right below it
    alone = [i for i, l in enumerate(lines) if PHONE_LABEL.fullmatch(l.strip(" :.")) and i not in used]
    above = {}
    if all(re.match(r"\+?\(?\d[\d ()./-]{8,}", "".join(lines[i + 1 : i + 2])) for i in alone):
        above = {i + 1: _ptype(lines[i].lower()) for i in alone}
    lines = [ln if "@" in ln or re.search(r"www|https?:", ln, re.I) else fix_phone_lookalikes(ln) for ln in lines]

    def add(i, num, start, end, ln):
        d = re.sub(r"\D", "", num)
        # A switchboard number can precede the direct line with the same digits and an extension.
        # Prefer the complete printed number whichever one came first.
        if EXT.search(num) and phone_digits_ok(num):
            base = re.sub(r"\D", "", EXT.sub("", num))
            if base in seen:
                for p in out:
                    if re.sub(r"\D", "", p["number"]) == base:
                        p["number"] = num.strip()
                        seen.add(d)
                        used.add(i)
                        return
        if len(d) < 5 or d in seen or any(d in s or s in d for s in seen if len(s) >= 7 and len(d) >= 7):
            return
        if re.fullmatch(r"(19|20)\d{2}", d) or re.fullmatch(r"\d{5}-\d{4}", num.strip()):
            return
        seen.add(d)
        lab = ln[:start].lower()[-14:]
        cut = max(lab.rfind(c) for c in "0123456789") + 1
        lab = lab[cut:]
        # audit 2026-10: 'P 330… / F 330…' - after an earlier number the label is the text after the '/', not before it ('P/F' alone keeps the first)
        if "/" in lab:
            after = lab.rsplit("/", 1)[1]
            lab = after if cut and re.search(r"[a-z]", after) else lab.split("/")[0]
        # In "330-… / Fax: 216-…" the label belongs to the next number only.
        t = _ptype(lab)
        if not t and not re.search(r"\d", ln[end:]):
            t = _ptype(ln[end : end + 12].lower())
        out.append({"type": t or above.get(i) or "work", "number": num.strip(), "valid": phone_digits_ok(num)})
        used.add(i)

    for i, ln in enumerate(lines):
        # property tests 2026-10: 'jsmith@acme.com  T: 330-555-0101' on one line lost the phone (the whole line was skipped).
        # The email / @handle is blanked out instead (same length, so spans and labels still line up) and the rest is read.
        if "@" in ln:
            ln = re.sub(r"\S*@\S*", lambda m: " " * len(m.group(0)), ln)
        is_addr = bool(STREET.search(ln) or US_ZIP.search(ln)) and not re.search(
            r"\b(tel|phone|fax|mobil|cell)", ln, re.I
        )
        # Do not let the generic fallback glue ZIP or ZIP+4 digits to the next phone number.
        ln = US_ZIP.sub(lambda m: re.sub(r"\d", " ", m.group()), ln)
        spans = []
        for m in phonenumbers.PhoneNumberMatcher(ln, "US", leniency=phonenumbers.Leniency.POSSIBLE):
            g = next(
                (
                    x
                    for x in GENERIC_PHONE.finditer(ln)
                    if x.start() <= m.start
                    and x.end() >= m.end
                    and len(re.sub(r"\D", "", x.group(0))) - len(re.sub(r"\D", "", m.raw_string)) >= 3
                ),
                None,
            )
            if g:
                spans.append((g.start(), g.end()))
                add(i, g.group(0), g.start(), g.end(), ln)
                continue
            spans.append((m.start, m.end))
            add(i, m.raw_string, m.start, m.end, ln)
        for m in OLD_EXCH.finditer(ln):
            if not any(a <= m.start() < b for a, b in spans) and not STREET.search(ln[m.start() : m.end()]):
                if re.search(r"\b(?:ave|st|street|rd)\b", m.group(0), re.I):
                    continue
                spans.append((m.start(), m.end()))
                add(i, m.group(0), m.start(), m.end(), ln)
        labeled = re.search(r"\b(tel|phone|fax|mobil\w*|cell\w*|office|resid\w*|hp|t|f|m|p|o|c)\b\s*[:.]?", ln, re.I)
        for m in GENERIC_PHONE.finditer(ln):
            if any(a <= m.start() < b or a < m.end() <= b for a, b in spans):
                continue
            d = re.sub(r"\D", "", m.group(0))
            if is_addr and not labeled:
                continue
            if len(d) >= 8 or (labeled and len(d) >= 5):
                spans.append((m.start(), m.end()))
                add(i, m.group(0), m.start(), m.end(), ln)
    return out


_ITEM = r"(?:\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}|\S{1,80}@\S+|www\.\S+|https?:\S+)"
_AFTER = r"(?=(?:[A-Za-z]{1,9}[:.]?\s*)?(?:\+?1?[ .-]?\(?\d{3}\)?[ .-]\d{3}|\S{1,80}@|www\.))"
_NANP = r"(?<!\d)(?:\+?1[ .-]?)?(?:\([2-9]\d{2}\)|[2-9]\d{2})[ ./-]?[2-9]\d{2}[ .-]?\d{4}(?!\d)"
_TWO_NUMBERS = re.compile(rf"({_NANP})(?:\s*/\s*|\s+)(?={_NANP})")


def split_items(l):
    """2026-12: 'O 330.555.0101 | C 330.555.0102 | ann@acme.com' -> one piece per item. A line with a phone, email or website
    is cut at '|' and bullets, also when they are glued to the text, and at a lone 1 / I / l between two such items (that is
    how the '|' is often read). Any other line stays whole."""
    if not re.search(_ITEM, l) and not US_ZIP.search(l):
        return [l]
    # A slash or a space may be part of a single number. Only split two complete numbers.
    if "@" not in l and "://" not in l:
        l = _TWO_NUMBERS.sub(r"\1 | ", l)
    l = re.sub(rf"({_ITEM})\s+[1Il]\s+{_AFTER}", r"\1 | ", l)
    l = re.sub(r"(\d{3}[ .-]\d{3}[ .-]\d{4})[1Il]\s?(?=[A-Za-z]{1,9}[:.]?\s*\(?\d{3}\)?[ .-]\d{3})", r"\1 | ", l)
    parts = [x for x in re.split(r"\s*[|\u2022\u00b7]\s*", l) if x.strip()]
    return parts or [l]


def _wordlike(s):
    return all(len(t) >= 3 and re.search(r"[aeiouy]", t, re.I) for t in re.findall(r"[A-Za-z]+", s))


def parse(text: str, meta=None) -> dict:
    mtop = {_norm_line(p): m for m in (meta or []) for p in split_items(m["text"])}
    raw, guessed, guessed_phone = [], set(), False
    for t in text.splitlines():
        for p in split_items(t):
            raw.append(_norm_line(p))
            no = re.match(r"\d+", raw[-1])
            if no and not re.match(rf"\W*{no.group()}(?!\d)", p):
                guessed.add(raw[-1])  # a letter in the house number was turned into a digit
    # 2026-12: 'O330-555-0134' (office) read as '0330-555-0134'. Only next to a US address, and marked: 0917-555-0123 and
    # 0161-555-0134 are complete numbers in other countries
    for i, l in enumerate(raw):
        if re.match(r"0\d{3}([.-])\d{3}\1\d{4}\b", l) and any(US_ZIP.search(x) for x in raw):
            raw[i], guessed_phone = "O " + l[1:], True
    lines, block, info, b = [], [], [], 0
    for l in raw:
        if len(l) <= 1:
            b += 1
            continue
        # The detector sometimes gives the ZIP a separate box. A street and city/state
        # must precede it, so a company ending in Co or a person with MD is not a city.
        if (
            re.fullmatch(r"\d{5}(?:-\d{4})?", l)
            and len(lines) >= 2
            and block[-1] == b
            and STREET.search(lines[-2])
            and CITY_ST_ZIP.fullmatch(lines[-1])
            and not US_ZIP.search(lines[-1])
        ):
            lines[-1] += " " + l
            continue
        m = mtop.get(l, {})
        if m.get("top", 1) < 0.25 and not re.search(r"[\d@]", l) and l.isupper():
            # Keep the rest of an employer's name when the logo reader attached '&' to a word.
            if "&" in l:
                for alt in m.get("second") or []:
                    if " & " in alt and alt.replace(" ", "") == l.replace(" ", ""):
                        l = alt
                        break
            l = (
                " ".join(
                    t for t in l.split() if re.fullmatch(r"[A-Z][A-Z&.'-]*,?|&", t) and not re.fullmatch(r"EST\.?", t)
                )
                or l
            )
        # join wrapped emails ("JDoe@" / "ExampleFinancial.com", "name" / "@domain")
        if lines and (
            lines[-1].endswith("@")
            and re.match(r"[\w-]+\.", l)
            or (re.match(r"@[\w-]+\.[a-z]{2,}", l) and "@" not in lines[-1] and re.search(r"[\w.]$", lines[-1]))
        ):
            lines[-1] = re.sub(r"\s*(\S+)$", lambda mm: " " + mm.group(1) + l, lines[-1]).strip()
            continue
        lines.append(l)
        block.append(b)
        info.append(m)
    n = len(lines)
    used, conf = set(), {}
    f = {
        "first_name": "",
        "last_name": "",
        "credentials": "",
        "title": "",
        "company": "",
        "department": "",
        "emails": [],
        "phones": [],
        "website": "",
        "address": "",
        "other_address": "",
        "social": [],
    }
    hdr = lambda i: info[i].get("top", 1) < 0.25
    relh = lambda i: info[i].get("rel_h", 1.0)
    # emails / socials / website
    for i, l in enumerate(lines):
        for e in EMAIL.findall(l):
            f["emails"].append(clean_email(e.lower().strip(".")))
            used.add(i)
    for i, l in enumerate(lines):
        for s_ in SOCIAL.findall(l):
            if "@" in s_ and EMAIL.search(l) and not re.search(r":\s*@", l):
                continue
            f["social"].append(s_.strip())
            used.add(i)
    web_cut = web_odd = False
    for i, l in enumerate(lines):
        # A host missing its last dot must not become the company that confirms that same host.
        if re.fullmatch(r"(?i)www\.[a-z0-9-]{4,}", l) and not URL.fullmatch(l):
            used.add(i)
            continue
        lc = SOCIAL.sub("", EMAIL.sub("", l))
        m = URL.search(lc)
        host = re.sub(r"^https?://", "", m.group(0), flags=re.I).split("/")[0] if m else ""
        if (
            m
            and host.rsplit(".", 1)[-1].lower() in NEW_TLDS
            and not re.match(r"(https?://|www\.)", m.group(0), re.I)
            and not (host.rsplit(".", 1)[-1].islower() or host.isupper())
        ):
            continue  # audit 2026-10: 'No.Kidding'-style words are not sites
        if (
            m
            and not f["website"]
            and (
                re.match(r"(https?://|www\.)", m.group(0), re.I)
                or re.search(r"\.(com|org|net|edu|gov|io|co|us|biz|info)\b", m.group(0), re.I)
                or len(m.group(0).split(".")[0]) >= 4
            )
        ):
            f["website"] = re.sub(r"/$", "", m.group(0).lower())
            used.add(i)
            # v0.4.13 (real cards): 'http://North Field.edu' -> the address starts one word earlier than the match
            web_cut = bool(
                re.search(r"(?:https?:\s*//\s*|www\.\s*)[a-z0-9-]+\s+$", lc[: m.start()], re.I)
            ) and not re.match(r"(https?://|www\.)", m.group(0), re.I)
    if not f["website"]:
        for i, l in enumerate(lines):
            m = URL_ANY.search(SOCIAL.sub("", EMAIL.sub("", l)))
            if m:
                f["website"], web_odd = re.sub(r"/$", "", m.group(0).lower()), True
                used.add(i)
                break
    conf["emails"] = 0.95 if f["emails"] else 0
    if not f["website"]:
        conf["website"] = 0
    elif web_odd:
        conf["website"] = 0.5
    elif web_cut:
        conf["website"] = 0.45
    else:
        conf["website"] = 0.85
    from . import address_evidence

    repaired, phone_repair = address_evidence.repair(lines, info, used)
    guessed.update(repaired)
    f["phones"] = _phones(lines, used)
    if not f["phones"]:
        conf["phones"] = 0
    elif all(p["valid"] for p in f["phones"]):
        conf["phones"] = 0.9
    else:
        conf["phones"] = 0.5
    alone = {i for i, l in enumerate(lines) if f["phones"] and PHONE_LABEL.fullmatch(l.strip(" :."))}
    used |= alone  # 'Owner', 'Fax': the label is no part of the title
    fax = any(_ptype(lines[i].lower()) == "fax" for i in alone) and all(p["type"] != "fax" for p in f["phones"])
    if fax or guessed_phone or phone_repair:  # ambiguous fax label or OCR repair
        conf["phones"] = min(conf["phones"], 0.5)
    # labels. A label sharing its line with the address ("Mailing address: PO Box 12") counts like a label on its own line:
    # the label text is dropped, and an other-address label (visitors, deliveries …) starts the other address on that line
    inline_other = set()
    for i, l in enumerate(lines):
        m = INLINE_ADDR_LABEL.match(l)
        if m and i not in used and (STREET.search(m.group(2)) or US_ZIP.search(m.group(2))):
            lines[i] = m.group(2)
            if OTHER_ADDR_LABEL.search(m.group(1)):
                inline_other.add(i)
    other_after = set()
    for i, l in enumerate(lines):
        if LABEL.match(l) and not re.search(r"\d", l) and len(l.split()) <= 4:
            used.add(i)
            if OTHER_ADDR_LABEL.search(l):
                other_after.add(i)

    # address blocks
    def addr_kind(i):
        l = lines[i]
        if re.search(r"@", l):
            return 0
        # 2026-12: 'Jane Roe, MD' (MA, PA, DC) is a person, not a town, unless a street line stands above it
        m = re.fullmatch(r"([A-Z][\w'-]+(?: [A-Z][\w.'-]*)+), ?([A-Z]{2})", l)
        if m and _letters(m.group(2)) in CREDS and _first_name(m.group(1)) and not (i and STREET.search(lines[i - 1])):
            return 0
        if US_ZIP.search(l) or CITY_ST_ZIP.fullmatch(l.strip(" ,.")):
            return 2
        if INTL_POST.search(l) and not re.search(r"\b(tel|fax|phone)\b", l, re.I) and sum(c.isdigit() for c in l) <= 7:
            return 2
        if COUNTRY.search(l) and len(l.split()) <= 6:
            return 2
        if STREET.search(l):
            return 1
        return 0

    kinds = [addr_kind(i) if i not in used else 0 for i in range(n)]
    # lines used only for a phone may still hold an address ("100 Main St. Akron, OH 44308 330/555-0100")
    for i in range(n):
        if (
            kinds[i] == 0
            and i in used
            and "@" not in lines[i]
            and not re.match(r"(?i)^direct\b[:. ]*\+?\(?\d", lines[i])  # Direct ends in "ct", like Court.
            and (US_ZIP.search(lines[i]) or STREET.search(lines[i]))
            and not LABEL.match(lines[i])
        ):
            kinds[i] = addr_kind(i)

    def clean_addr(l):
        for p in f["phones"]:
            if p["number"] in l:
                l = l[: l.index(p["number"])]
        l = re.sub(r"\b(tel|phone|fax)\b.*$", "", l, flags=re.I)
        # audit 2026-10: '50 S Main St T' (label leak)
        l = re.sub(r"\b((?i:st|street|rd|road|blvd|dr|drive|ln|lane|way|pkwy|ct|pl|hwy)\.?)\s+[TFMPCO]\.?$", r"\1", l)
        z = US_ZIP.search(l)
        if z:
            l = l[: z.end()] + re.sub(
                r"^\s*(usa|u\.s\.a\.?)?.*$", lambda m: (" " + m.group(1)) if m.group(1) else "", l[z.end() :]
            )
        return l.strip(" ,;")

    for i in range(1, n - 1):
        if (
            not kinds[i]
            and kinds[i - 1]
            and kinds[i + 1]
            and i not in used
            and (not re.search(r"[\d@]", lines[i]) or UNIT.match(lines[i]))
            and len(lines[i].split()) <= 4
            and block[i - 1] == block[i] == block[i + 1]
        ):
            kinds[i] = 1
    blocks, cur = [], []
    for i in range(n):
        if kinds[i]:
            if cur and (block[i] != block[cur[-1]] and i - cur[-1] > 1 or i - cur[-1] > 2 or i in inline_other):
                blocks.append(cur)
                cur = []
            cur.append(i)
        elif cur and (not (i in used and LABEL.match(lines[i])) or i in other_after):
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    blocks = [
        bl
        for bl in blocks
        if any(kinds[i] == 2 for i in bl) or any(STREET.search(lines[i]) and re.search(r"\d", lines[i]) for i in bl)
    ]
    if other_after or inline_other:
        oa = min([*other_after, *(i - 0.5 for i in inline_other)])  # an inline label sits "just before" its own line
        later = [bl for bl in blocks if bl[0] > oa]
        if later:
            f["other_address"] = ", ".join(clean_addr(lines[i]) for i in later[0])
            used |= set(later[0])
            blocks = [bl for bl in blocks if bl is not later[0]]
        else:
            j = int(oa + 1)
            parts = []
            while j < n and j not in used and len(parts) < 2 and not LABEL.match(lines[j]):
                parts.append(lines[j])
                used.add(j)
                j += 1
            f["other_address"] = ", ".join(parts)
    if blocks:
        best = max(
            blocks,
            key=lambda bl: (sum(kinds[i] for i in bl) + (3 if any(US_ZIP.search(lines[i]) for i in bl) else 0), -bl[0]),
        )
        # a street line directly before the block in the same column joins it
        zips = [i for i in best if US_ZIP.search(lines[i])]
        streets = [i for i in best if STREET.search(lines[i]) and i not in zips]
        if len(zips) > 1:
            # 2026-12: two offices. Each street belongs to the city line after it; the second one is the other address
            if (
                len(streets) == len(zips) and streets[-1] < zips[0]
            ):  # read as two columns: both streets, then both cities
                pairs = [list(x) for x in zip(streets, zips, strict=True)]
            else:
                pairs = [[i for i in best if a < i <= b] for a, b in zip([-1, *zips], zips)]  # noqa: B905
            f["other_address"] = f["other_address"] or ", ".join(clean_addr(lines[i]) for i in pairs[1])
            used |= set(best)
            best = pairs[0]
        order = best
        if any(US_ZIP.search(lines[i]) or CITY_ST_ZIP.search(lines[i]) for i in best):
            order = sorted(
                best, key=lambda i: (0 if (STREET.search(lines[i]) and not US_ZIP.search(lines[i])) else 1, i)
            )
        f["address"] = ", ".join(dict.fromkeys(clean_addr(lines[i]) for i in order if clean_addr(lines[i])))
        used |= set(best)
    elif f["other_address"]:
        f["address"], f["other_address"] = f["other_address"], ""  # the only address on the card is the address
    if blocks and (len(zips) > 1 or guessed & {lines[i] for i in best}):
        conf["address"] = (
            0.4  # two offices, or a guessed house number: below the score that a tidy address clears by itself
        )
    elif US_ZIP.search(f["address"]):
        conf["address"] = 0.85
    elif f["address"]:
        conf["address"] = 0.5
    else:
        conf["address"] = 0
    for i, l in enumerate(lines):
        if i not in used and info[i].get("second"):
            lines[i] = _heading_spaces(l, info[i]["second"])
    # department
    repaired_department = False
    for i, l in enumerate(lines):
        if i in used:
            continue
        cand, span = l, [i]
        # Thin adjacent strokes can merge in "Office" or "College". Require an exact
        # second reading of the rest of the unit, including the name of the department.
        if re.match(r"(?i)^\w+ (?:of|for) ", l) and not DEPT.match(l):
            for alt in info[i].get("second") or []:
                head, _, rest = alt.partition(" ")
                if DEPT.match(alt) and re.sub(r"(\w)\1", r"\1", head, count=1) + " " + rest == l:
                    cand = alt
                    break
        if DEPT_HEAD.search(l) and i + 1 < n and lines[i + 1].lower().startswith(("of ", "for ")) and i + 1 not in used:
            cand, span = f"{l} {lines[i + 1]}", [i, i + 1]
        # "Office of the President" is a unit. "Director, Office of Grants"
        # and "Department Manager" describe the person's job.
        if (
            DEPT.search(cand)
            and (not _ROLE.search(cand) or re.match(r"(?i)^\w+ (?:of|for) ", cand) and DEPT.match(cand))
            and len(cand.split()) <= 8
            and not re.search(r"\d", cand)
        ):
            f["department"] = cand
            repaired_department = len(span) == 1 and cand != l
            used |= set(span)
            break
    conf["department"] = 0.5 if repaired_department else 0.7 if f["department"] else 0
    # ---- name
    locals_ = [re.sub(r"[^a-z]", "", e.split("@")[0]) for e in f["emails"]]
    logins = {e.split("@")[0] for e in f["emails"]} - SHARED

    def name_tokens(l):
        l = re.sub(r"^(mr|mrs|ms|dr|prof|brig\.? gen|gen|col|capt|hon|rev)\.?\s+", "", l, flags=re.I)
        l = re.split(r"\s*&\s*|\s+and\s+", l)[0]
        l = re.sub(r"[^\w.'\s-]+\S*$", "", l).strip()
        # 2026-12: De / Van / Von are words of the last name ('Van Buren'), they are no longer glued to the next one
        l = re.sub(r"(?<=\s)(Mc|Mac|O')\s+(?=[A-Z])", r"\1", l)
        return [w for w in l.replace(",", " ").split() if w]

    def name_parts(l):
        """audit 2026-10: 'John Smith, CEO' -> name + inline title; 'Smith, John' -> 'John Smith'; 'John & Jane Smith' -> two
        people. 2026-12: also the letters after the name, and whether all of the line was understood.
        -> (name, title, two people, credentials, sure)"""
        segs = [x.strip() for x in l.split(",") if x.strip(" .")]
        cr = [_cred_text(x) for x in segs[1:] if _letters(x) in CREDS]
        segs = segs[:1] + [x for x in segs[1:] if _letters(x) not in CREDS]
        s = ", ".join(segs)
        if len(segs) == 2 and not TITLE.search(s) and not COMPANY.search(s):
            a, b = segs
            if (
                re.fullmatch(r"[A-Z][\w'-]+(?:\s+[A-Z][\w.'-]*)?", b)
                and _first_name(b.split()[0])
                and re.fullmatch(r"(?:[\w.]+\s+)*[A-Z][\w'-]+", a)
                and (not _first_name(a) if len(a.split()) < 3 else surname(a) == a)
            ):
                return f"{b} {a}", "", False, cr, True
        pp = [x.split() for x in re.split(r"\s*&\s*|\s+and\s+", s)]
        if (
            len(pp) == 2
            and all(pp)
            and all(_first_name(x[0]) and x[0][:1].isupper() for x in pp)
            and not COMPANY.search(s)
            and not TITLE.search(s)
        ):
            return " ".join(pp[0] + (pp[1][1:] if len(pp[0]) == 1 else [])), "", True, cr, True
        name, cr, title, ok = split_name_line(l, locals_)
        # 2026-12: 'Dean Whitman, CPA' and 'Grace A. Church, Ph.D.' are people: the email is theirs, or 'Dean' is all that
        # looks like a job
        w = name.split()
        if len(w) > 1 and (title or cr and _letters(cr[0]) in CREDS):
            first = _first_name(w[0]) or len(_letters(w[0])) == 1 and _first_name(w[1])  # 'R. Dean Whitman'
            short = first and all(len(_letters(x)) < 2 or _particle(x) for x in w[1:-1])
            own = _boxes(w) | ({_letters(w[0])} if short else set())
            alone = short and not COMPANY.search(name) and not TITLE.search(w[-1])
            if alone or own & set(locals_) and (first or not COMPANY.search(name)):
                return name, title, False, cr, ok
        if COMPANY.search(name) or (TITLE.search(name) and not _person_despite_title(name)):
            # 'Vice President, Lending', 'Portage Dental Group, Akron'; letters found but not taken off would be in the name
            return l, "", False, [], ok and not cr
        return name, title, False, cr, ok

    cands, inline_t, multi, name_title = [], {}, set(), ""
    after_name = {}  # line -> (letters after the name, was the whole line understood)
    revised = set()
    for i, l in enumerate(lines):
        # 'OTR/L' is no reason to skip a name, nor is 'Owner/Broker' or the number in 'Dana Whitman, Owner, License #4521'
        if i in used or "@" in l:
            continue
        if len(logins) == 1 and info[i].get("second"):
            l = _name_reading(l, info[i]["second"], logins)
            if l != lines[i]:
                revised.add(i)
        head, _, rest = l.partition(",")
        if re.search(r"\d", head if TITLE.search(rest) else l):
            continue
        if re.search(r"/(?![A-Z]\b)", l) and not TITLE.search(l):
            continue
        m = re.fullmatch(r"([A-Z][\w'-]+), ([A-Z][\w'-]+),? (?:and|&) ([A-Z][\w'-]+)", l)
        if m and [_first_name(x) for x in m.groups()] != [False, True, True]:
            continue  # 2026-12: 'Ellis, Bray and Anderson' is a firm, not Ellis Bray ('Smith, John & Jane' stays a name)
        core, it_, mu, cr_, ok_ = name_parts(l)
        if re.match(r"(?i)^(?:(?:senior|executive|regional)\s+)?vice\s+president\b", core):
            continue  # A position and its area of responsibility can look like a person's name.
        w = name_tokens(core)
        # An extra space after a surname's first letter ("S later"). A real
        # middle initial with a full stop or a capital after it stays separate.
        if len(w) == 3 and re.fullmatch("[A-Z]", w[1]) and re.fullmatch("[a-z]{3,}", w[2]):
            last = (w[1] + w[2]).lower()
            first = _ascii(w[0])
            login = next(iter(logins)) if len(logins) == 1 else ""
            prefix = re.sub("[._-]", "", login.removesuffix(last))
            if login.endswith(last) and (
                prefix in {first, first[:1]}
                or len(prefix) == 1
                and not _first_name(first)
                and _first_name(prefix + first[1:])
            ):
                w = [w[0], w[1] + w[2]]
                revised.add(i)
        if it_:
            inline_t[i] = it_
        if mu:
            multi.add(i)
        if w and w[0].lower() == "the":
            continue
        single_join = False
        if len(w) == 1 and i + 1 < n and i + 1 not in used and _first_name(w[0]):
            next_, cr2, it2, _ = split_name_line(lines[i + 1], locals_, least=1)
            w2 = name_tokens(f"{w[0]} {next_}")[1:]  # behind the first name, so 'Mc Kay' is one word
            if (
                1 <= len(w2) <= 2
                and all(x[:1].isupper() for x in w2)
                and not re.fullmatch(r"(?i)office|phone|mobile|cell|fax|e-?mail|tel", next_)
                and not TITLE.search(next_)  # 'Whitman, CPA' on the second line: CPA is also a job
                and not COMPANY.search(lines[i + 1])
            ):
                if it2:
                    inline_t[i] = it2
                w = w + w2
                cr_ = cr_ + cr2
                single_join = True
        # round 22 (datamanager r21): 'Elena lbarra' is Elena Ibarra (l/I misread): fill it, with a low confidence so it is flagged
        if len(w) >= 2 and w[0][:1].isupper():
            w = [("I" + x[1:]) if k > 0 and re.fullmatch(r"l[a-z]{3,}", x) else x for k, x in enumerate(w)]
        # audit 2026-10: 'de la Cruz' no longer drops the name
        prt = [0 < k < len(w) - 1 and _particle(x) for k, x in enumerate(w)]
        if not (2 <= len(w) - sum(prt) <= 4) or not all(
            re.fullmatch(r"[A-Za-z\u00C0-\u017F][\w\u00C0-\u017F'.-]*", x) for x in w
        ):
            continue
        if any(len(x) == 1 for x in (w[0], w[-1])):
            continue
        if _letters(w[-1]) in CREDS - CREDS_OR_NAME and (_cred_shape(w[-1]) or _letters(w[-1]) in CREDS_ANYCASE):
            continue  # 2026-12: 'Sato CPA' below a first name that is not on the list: CPA is nobody's last name
        s_ = 0.0
        emailhit = any(len(x) >= 3 and x.lower().strip(".") in lc for lc in locals_ for x in (w[0], w[-1]))
        if not emailhit and not all(x[0].isupper() or p_ for x, p_ in zip(w, prt, strict=True)):
            continue
        if emailhit:
            s_ += 3
        if _first_name(w[0].strip(".")):
            s_ += 2.5
        elif _first_name(w[-1]):
            s_ += 0.5
        if COMPANY.search(core if it_ else l):
            s_ -= 4
        if TITLE.search(core) and not _person_despite_title(core):
            s_ -= 1 if cr_ else 3
        elif it_ and f"{core} {it_}" in l:
            s_ -= 1  # cut without a comma: 'Paris Fashion Designer' must not beat 'Dana Whitman' on the next line
        if DEPT.search(l) or LABEL.match(l):
            s_ -= 4
        if re.search(rf"\b({STATE_NAMES}|{COUNTRIES})\b", l, re.I):
            s_ -= 2
        if hdr(i) and not _first_name(w[0]):
            s_ -= 1
        if l.isupper() and not _first_name(w[0]):
            s_ -= 0.5 + 0.5 * (len(w) >= 4)
        s_ += min(max(relh(i) - 1, 0), 1.0)
        s_ -= 0.05 * i
        after_name[i] = (cr_, ok_)
        cands.append((s_ + (0.001 if emailhit or _first_name(w[0].strip(".")) else 0), i, w, single_join))
    name_i = None
    conf["name"] = 0
    # 2026-12: 'Tika Adhikari / Owner / Himal Grocery' with himalgrocery@ or himalgrocery.com: the best scoring line is the
    # shop. The capitalised line right above the job title is the person then (marked, because neither the list of first names
    # nor the email backs it).
    site = _letters(re.sub(r"^(https?://)?(www\.)?", "", f["website"].lower()).split("/")[0].rsplit(".", 1)[0])
    domains = {site}
    shop = {site}
    for e in f["emails"]:
        box, dom = e.split("@")[0], e.split("@")[1].rsplit(".", 1)[0]
        shop.add(_letters(box if dom in WEBMAIL else dom))
        if dom not in WEBMAIL:
            domains.add(_letters(dom))
    is_shop = lambda i: bool(shop - {""}) and _letters(lines[i]) in shop
    if cands and is_shop(max(cands)[1]):
        above = [
            c
            for c in cands
            if not is_shop(c[1])
            and len(c[2]) <= 3
            and (c[1] in inline_t or c[1] + 1 < n and TITLE.search(lines[c[1] + 1]))
            and not COMPANY.search(lines[c[1]])
            and not SHOP.search(lines[c[1]])  # 'Fine Chinese Dining' above 'Maria Lopez, Manager'
            and not TITLE.search(" ".join(c[2]))
            and not DEPT.search(lines[c[1]])
        ]
        # but 'Susan Miller / Keller Williams / Realtor' with susan.miller@aol.com is Susan Miller
        own, a, b = max(cands)[1], *(_letters(max(cands)[2][k]) for k in (0, -1))
        boxes = {e.split("@")[0] for e in f["emails"]} if _first_name(a) else set()
        proof = bool(boxes & {a, a[:1] + b, b + a[:1], *(x + sep + b for x in (a, a[:1]) for sep in "._-")})
        if above and not proof:
            if a + b not in boxes:
                own = max(above)[1]
                cands = [(1.0, *max(above)[1:])]
            multi.add(own)
    if cands:
        s_, bi, best, sj = max(cands)
        if s_ > -1:

            def fix(x):  # 'WHITMAN' -> 'Whitman', "O'HARA" -> "O'Hara", 'SMITH-ROWE' -> 'Smith-Rowe'
                if not x.isupper() and not x[:1].islower():
                    return x
                return re.sub(r"(?<=[-'\u2019])[a-z]", lambda m: m.group().upper(), _tc(x[:1].upper() + x[1:]))

            first, last, sure = split_person(best, locals_)
            sur = last.split()
            # 'MARY JO' -> 'Mary Jo', 'JO ANN' -> 'Jo Ann', but 'TJ' alone stays
            f["first_name"] = " ".join(
                x.capitalize() if len(x) == 2 and " " in first else fix(x) for x in first.split()
            )
            f["last_name"] = " ".join(
                [
                    # 'VAN DYKE' -> 'van Dyke', 'DE LOS SANTOS' -> 'de los Santos', but 'ST. JOHN' -> 'St. John'
                    (x.capitalize() if not k and _letters(x) in SAINTS else x.lower() if x.isupper() else x)
                    if _particle(x)
                    else fix(x)
                    for k, x in enumerate(sur[:-1])
                ]
                + [sur[-1].capitalize() if len(sur[-1]) == 2 else fix(sur[-1].strip("."))]  # 'SAM LE' -> 'Le'
            )
            cr, ok_ = after_name[bi]
            f["credentials"] = ", ".join(dict.fromkeys(cr))
            name_line = lines[bi]
            used.add(bi)
            if sj:
                used.add(bi + 1)
            strong = s_ >= 2 and (
                _first_name(best[0].strip("."))
                or any(len(x) >= 3 and x.lower().strip(".") in lc for lc in locals_ for x in (best[0], best[-1]))
            )
            conf["name"] = 0.9 if strong else 0.6
            if bi in revised:
                conf["name"] = 0.4
            if f["last_name"][:1] == "I" and re.search(r"\bl" + re.escape(f["last_name"][1:]), name_line):
                conf["name"] = 0.5  # l/I fixed: flag it
            small = [x[:1].islower() and not _particle(x) for x in best]
            if any(small) and not all(small):  # 'Maio homas': the first letter was not read
                ok_ = False
            if not (sure and ok_):
                conf["name"] = min(conf["name"], 0.5)  # a printed word was left out of the name: a person has to look
            if bi in multi:
                # audit 2026-10: two people on one card ('John & Jane Smith'): flag it
                conf["name"] = min(conf["name"], 0.5)
            name_i = bi + (1 if sj else 0)
            name_title = inline_t.get(bi, "")

    # An unlabelled line below a name can be the employer or advertising copy.
    # A personal mailbox at a public provider does not identify an employer.
    def domain_label(j):
        key = _letters(lines[j])
        return len(key) >= 4 and key in domains and not _ROLE.search(lines[j])

    def promotional(j):
        s = lines[j]
        return (
            len(s.split()) >= 3
            and re.search(r"\b(?:we|our|you|your|yours)\b", s, re.I)
            and not (TITLE.search(s) or COMPANY.search(s) or is_shop(j))
        )

    # ---- title: lexicon line near the name, else the line right after the name
    def title_ok(j, strict):
        if j < 0 or j >= n or j in used:
            return False
        l = lines[j]
        if re.search(r"[\d@]", l) or len(l.split()) > 9 or LABEL.match(l):
            return False
        if domain_label(j) or promotional(j) or (COMPANY.search(l) and not TITLE.search(l)):
            return False
        return bool(TITLE.search(l)) or not strict

    ti = None
    if name_i is not None and name_title:
        f["title"] = _tc(name_title)  # audit 2026-10: 'John Smith, CEO'
    elif name_i is not None:
        for j in (name_i + 1, name_i - 1, name_i + 2):
            if title_ok(j, True) and (j == name_i + 1 or block[j] == block[name_i]):
                ti = j
                break
        if (
            ti is None
            and title_ok(name_i + 1, False)
            and block[name_i + 1] == block[name_i]
            and not hdr(name_i + 1)
            and not COMPANY.search(lines[name_i + 1])
            and not (relh(name_i + 1) > 1.3)
        ):
            ti = name_i + 1
    if ti is None and not f["title"]:
        for j in range(n):
            if title_ok(j, True) and not hdr(j) and len(lines[j].split()) <= 7:
                ti = j
                break
    # A band can separate a role from the name. Check only the same
    # column, excluding oversized headings and domain-backed employers.
    separated_role = False
    if ti is None and not f["title"] and name_i is not None and f["last_name"]:
        for j, anchor in ((name_i + 1, name_i), (bi - 1, bi)):
            if not title_ok(j, False) or is_shop(j) or COMPANY.search(lines[j]):
                continue
            if relh(j) > relh(anchor) or info[j].get("col") != info[anchor].get("col"):
                continue
            label = lines[j]
            if j > anchor:
                if not _OCCUPATION.search(label) or len(label.split()) > 4:
                    continue
                if re.search(r"(?i)[!?&]|\b(?:the|for|every|with|and|of)\b", label):
                    continue
            elif not (hdr(j) and _ROLE.search(label) and not _WRAP.search(label) and 2 <= len(label.split()) <= 5):
                continue
            ti, separated_role = j, True
            break
    if ti is not None:
        f["title"] = lines[ti]
        used.add(ti)
        j = ti + 1
        # "Senior Analyst / Member Services" can name a unit even without a
        # "Department of" label. Require a separate employer and leave a Check.
        if (
            not f["department"]
            and name_i is not None
            and ti == name_i + 1
            and j < n
            and j not in used
            and block[j] == block[ti]
            and info[j].get("col") == info[ti].get("col")
            and relh(j) <= 1.3 * relh(ti)
            and _ROLE.search(lines[ti])
            and not _WRAP.search(lines[ti])
            and 2 <= len(lines[j].split()) <= 6
            and _UNIT.search(lines[j])
            and not _ROLE.search(lines[j])
            and not re.search(r"[\d@!?.,:]|\b(?:the|our|your)\b", lines[j], re.I)
            and not is_shop(j)
            and any(k not in used and k != j and (is_shop(k) or COMPANY.search(lines[k])) for k in range(n))
        ):
            f["department"], conf["department"] = lines[j], 0.5
            used.add(j)
        while (
            j < n
            and j not in used
            and not is_shop(j)
            and not promotional(j)
            and block[j] == block[ti]
            and len(lines[j].split()) <= 6
            and not re.search(r"[\d@]", lines[j])
            and (
                not COMPANY.search(lines[j])
                or lines[j].startswith("(")
                or _WRAP.search(f["title"])
                and _UNIT.search(lines[j])
            )
            and not DEPT.search(lines[j])
            and not LABEL.match(lines[j])
            and (lines[j][:1].isupper() or lines[j].startswith("("))
            and j - ti <= 2
            and ":" not in lines[j]
            and "!" not in lines[j]
            and relh(j) <= 1.3 * relh(ti)
            and (TITLE.search(lines[j]) or lines[j].istitle() or lines[j].isupper() or lines[j].startswith("("))
        ):
            wrap = _WRAP.search(f["title"])
            f["title"] += ("" if wrap or lines[j].startswith("(") else ",") + " " + lines[j]
            used.add(j)
            j += 1
        f["title"] = _tc(f["title"]).replace(" ,", ",")
        f["title"] = re.sub(r"\s*\((.*)\)", r" (\1)", f["title"]).strip()
    if not f["title"]:
        conf["title"] = 0
    elif not separated_role and TITLE.search(f["title"]):
        conf["title"] = 0.75
    else:
        conf["title"] = 0.5
    # Skipped copy in the identity block is not an employer either.
    for anchor in (name_i, ti):
        if anchor is not None and anchor + 1 < n and promotional(anchor + 1):
            used.add(anchor + 1)
    # ---- company: score candidates
    doms = []
    for src in ([f["website"]] if f["website"] else []) + f["emails"]:
        d = re.sub(r"^(https?://)?(www\.)?", "", src.split("@")[-1]).split("/")[0].split(".")[0].lower()
        if d and d not in WEBMAIL:
            doms.append(d)
    best, bs, web = None, 0.5, None
    for i in range(n):
        if i in used:
            continue
        l = lines[i]
        if re.search(r"@|^\+?\d|^\(", l) or len(l.split()) > 8:
            continue
        s_ = 0.0
        key = re.sub(r"[^a-z]", "", l.lower())
        for d in doms:
            r = SequenceMatcher(None, key, d).ratio()
            if d in key or key in d and len(key) >= 3:
                r = max(r, 0.9)
            s_ = max(s_, 4 * r if r > 0.5 else 0)
        if COMPANY.search(l):
            s_ += 2.5
        if hdr(i):
            s_ += 1.2
        s_ += min(relh(i), 3) - 1
        if TITLE.search(l) and not COMPANY.search(l):
            s_ -= 2
        if len(l.split()) > 5:
            s_ -= 1
        if re.search(r"^(your|the world|where|open|specializing|just|with|make)\b", l, re.I):
            s_ -= 2
        # A domain with a missing dot can score a near-perfect email match.
        # Prefer even a weaker printed employer over that fragment.
        if re.match(r"(?i)^(?:www\.|https?://)", l):
            if s_ > bs and (not web or s_ > web[1]):
                web = (i, s_)
            continue
        if s_ > bs:
            best, bs = i, s_
    if best is None and web:
        best, bs = web
    if best is not None:
        grp = [best]

        def joinable(j):
            return (
                0 <= j < n
                and j not in used
                and not re.search(r"[\d@]", lines[j])
                and len(lines[j].split()) <= 3
                and abs(relh(j) - relh(best)) < 0.35 * max(relh(best), 1)
                and (block[j] == block[best] or hdr(j) == hdr(best))
                and not TITLE.search(lines[j])
                and lines[j].isupper() == lines[best].isupper()
            )

        def kwjoin(j):
            return (
                0 <= j < n
                and j not in used
                and not re.search(r"[\d@]", lines[j])
                and len(lines[j].split()) <= 2
                and len(lines[best].split()) <= 3
                and abs(j - best) == 1
                and (COMPANY.search(lines[j]) or lines[j].isupper() and lines[best].isupper() and (hdr(j) or hdr(best)))
                and not TITLE.search(lines[j])
            )

        if kwjoin(best + 1) and not COMPANY.search(lines[best]):
            grp.append(best + 1)
        elif kwjoin(best - 1) and COMPANY.search(lines[best]) and len(lines[best].split()) <= 2:
            grp.insert(0, best - 1)
        while joinable(grp[0] - 1) and len(grp) < 3 and (COMPANY.search(lines[best]) or lines[best].isupper()):
            grp.insert(0, grp[0] - 1)
        while (
            joinable(grp[-1] + 1)
            and len(grp) < 3
            and (COMPANY.search(lines[grp[-1] + 1]) or (lines[best].isupper() and len(lines[best].split()) == 1))
        ):
            grp.append(grp[-1] + 1)
        f["company"] = _tc(" ".join(lines[i] for i in grp))
        used |= set(grp)
    conf["company"] = min(0.9, round(0.3 + bs / 8, 2)) if f["company"] else 0
    # repair emails whose '@' was misread, using the website's domain as evidence ("marvin.maymardesowin.co" + www.sonwin.com)
    wdom = re.sub(r"^(https?://)?(www\.)?", "", f["website"].lower()).split("/")[0]
    if not f["emails"] and wdom and "." in wdom:
        for i, l in enumerate(lines):
            t = re.sub(r"\s+", "", l.lower())
            if (
                "@" in t
                or t.replace("www.", "") == wdom
                or not re.fullmatch(r"[a-z0-9._+-]{6,}", t)
                or t.startswith("www")
            ):
                continue
            if " " in l and t == re.sub(r"[^a-z]", "", (f["first_name"] + f["last_name"]).lower()):
                continue  # audit 2026-10: the name line ('Ray Builds' + raybuilds.tech) is not an email
            # 2026-12: 'Kettle Grill' with www.kettlegrill.com gave ke@kettlegrill.com. A misread email still ends like a domain
            # and is longer than the domain alone
            if t.rsplit(".", 1)[-1] not in KNOWN_TLDS or "." not in t or len(t) < len(wdom) + 2:
                continue
            if " " in l and t.endswith(wdom):
                # 'john.hale kettlegrill.com': the '@' was not read at all. 'Visit kettlegrill.com' is no address
                local, who = l.lower().split()[0].strip("."), _letters(f["first_name"] + f["last_name"])
                if len(l.split()) == 2 and SequenceMatcher(None, _letters(local), who).ratio() >= 0.6:
                    f["emails"] = [local + "@" + wdom]
                    conf["emails"] = 0.5
                    used.add(i)
                    break
                continue
            base = wdom.split(".")[0]
            for k in range(2, len(t) - 3):
                tail = t[k + 1 :]
                if (
                    SequenceMatcher(None, tail, wdom).ratio() >= 0.72
                    or SequenceMatcher(None, tail.split(".")[0], base).ratio() >= 0.8
                    and len(tail.split(".")[0]) >= 3
                ):
                    local = t[:k].strip(".")
                    if len(local) >= 2 and not re.fullmatch("[wv.]+", local):  # 'vww.kettlegrill.com'
                        f["emails"] = [local + "@" + wdom]
                        conf["emails"] = 0.5
                        used.add(i)
                    break
            if f["emails"]:
                break
    # 2026-12: two people side by side ('Tom Hartley', 'Susan Hartley', tom@, susan@): one card is saved, so all of it needs a look
    if name_i is not None and len(set(locals_)) > 1:
        own = lambda w: {
            lp
            for lp in locals_
            if lp
            in (
                w[0].lower(),
                w[0].lower() + w[-1].lower(),
                w[0][0].lower() + w[-1].lower(),
                w[0].lower() + w[-1][0].lower(),
            )
        }
        mine = (
            own([f["first_name"].split()[0], f["last_name"].split()[-1]])
            if f["first_name"] and f["last_name"]
            else set()
        )
        if mine and any(i != bi and own(w) - mine and not own(w) & mine for _, i, w, _ in cands):
            for k in ("name", "emails", "phones"):
                conf[k] = min(conf[k], 0.5)
    # 2026-12: a misread last name spelled out by the person's own email ("Penbeiton" + fpemberton@ -> "Pemberton"). Never the
    # first name (Steven is not a misread steve@), never a part of the mailbox name, and always marked for a check.
    if f["emails"] and f["last_name"]:
        better, check = name_by_email(f["first_name"], f["last_name"], f["emails"])
        if better:
            # A misread login must not overrule a surname both readers
            # saw on its own printed line. Ask for a check on both fields.
            surname_word = re.compile(r"\b" + re.escape(f["last_name"]) + r"\b", re.I)
            if surname_word.search(lines[name_i]) and any(
                surname_word.search(t) for t in info[name_i].get("second", [])
            ):
                conf["emails"] = min(conf["emails"], 0.4)
            else:
                f["last_name"] = better
        if check:
            conf["name"] = min(conf["name"], 0.5)
    # repair OCR'd emails whose '@' was read as a letter ("mvillaabenson.com"), using known name/domain evidence
    if not f["emails"]:
        known = [x.lower() for x in (f["first_name"], f["last_name"]) if len(x) >= 3]
        for l in lines:
            for tok in re.findall(r"[\w.+-]{4,}\.(?:com|net|org|co|edu|gov|io|us|biz|info)\b", l, re.I):
                t = tok.lower()
                if t.startswith("www.") or _letters(t.rsplit(".", 1)[0]) in (
                    _letters(f["first_name"] + f["last_name"]),
                    _letters(f["company"]),
                ):
                    continue  # 2026-12: 'danawhitman.com' is her website, not danawhitm@n.com
                for k in range(1, len(t) - 4):
                    if (
                        t[k] in "a@©®&"
                        and any(nm in t[:k] or t[:k] in (nm[0] + f["last_name"].lower(),) for nm in known)
                        and "." in t[k + 1 :]
                    ):
                        f["emails"] = [t[:k] + "@" + t[k + 1 :]]
                        conf["emails"] = 0.5
                        if f["website"].lower().replace("www.", "") == t:
                            f["website"] = ""
                        break
                if f["emails"]:
                    break
            if f["emails"]:
                break

    # ---- confidence calibration (QA P1/P2/P5): absent fields -> None; penalize suspicious values
    def junk_tokens(s):
        return [
            t
            for t in re.findall(r"[A-Za-z]+", s)
            if (
                len(t) <= 2
                and t.lower()
                not in (
                    "of",
                    "&",
                    "co",
                    "at",
                    "de",
                    "la",
                    "le",
                    "y",
                    "e",
                    "and",
                    "in",
                    "on",
                    "ag",
                    "sa",
                    "st",
                    "us",
                    "uk",
                    "ny",
                    "nj",
                    "oh",
                )
                and not t.isupper()
            )
            or (t.islower() and len(t) <= 4 and t not in ("and", "the", "for", "of", "at"))
        ]

    if f["first_name"]:
        nm = f"{f['first_name']} {f['last_name']}".lower()
        if (
            f["company"]
            and (f["first_name"].lower() in f["company"].lower() or f["last_name"].lower() in f["company"].lower())
            and not conf.get("name", 0) >= 0.9
        ):
            conf["name"] = min(conf.get("name", 0.6), 0.4)
        if not _first_name(f["first_name"]) and not any(len(x) >= 3 and x in lp for lp in locals_ for x in nm.split()):
            conf["name"] = min(conf.get("name", 0.6), 0.45)
    if f["company"]:
        if junk_tokens(f["company"]):
            conf["company"] = min(conf["company"], 0.35)
        if not COMPANY.search(f["company"]) and not any(
            SequenceMatcher(None, re.sub(r"[^a-z]", "", f["company"].lower()), d).ratio() > 0.6 for d in doms
        ):
            conf["company"] = min(conf["company"], 0.55)
        # a logo line next to an unused all-caps fragment suggests a truncated multi-line logo
        if any(
            i not in used
            and lines[i].isupper()
            and len(lines[i].split()) <= 2
            and hdr(i)
            and not re.search(r"\d", lines[i])
            and not all(w.lower() in f["company"].lower() for w in lines[i].split())
            and _wordlike(lines[i])
            for i in range(n)
        ):
            conf["company"] = min(conf["company"], 0.5)
    if f["title"] and junk_tokens(f["title"]):
        conf["title"] = min(conf.get("title", 0.5), 0.4)
    if f["address"] and junk_tokens(f["address"].split(",")[0]):
        conf["address"] = min(conf["address"], 0.5)
    # 2026-12: a city and ZIP without a street, while a line that starts with a number was not used for anything
    if US_ZIP.search(f["address"]) and not STREET.search(f["address"]):
        if any(
            i not in used and re.match(r"\d.*[A-Za-z]{3}|\w*\d\w* .*[A-Za-z]{3}|\w{2,5} [NSEW] [A-Z]", l)
            for i, l in enumerate(lines)
        ):
            conf["address"] = min(conf["address"], 0.5)
    # 2026-12: a card that names nobody ('Rose Garden / Fine Chinese Dining / 12 Main Street') gave a person called Rose Garden.
    # Without a job title (a slogan below the name is none), letters after the name or a mailbox of its own, a name is a guess
    names_nobody = (
        f["first_name"]
        and not TITLE.search(f["title"])
        and not f["credentials"]
        and not any(
            _own_login(lp, _letters(f["first_name"]), _letters(f["last_name"])) and not SHOP.fullmatch(lp)
            for lp in locals_
        )
    )
    # unless another line is a firm, by its words ('Rose Garden / Whitman Homes') or by the card's own website or email
    # ('Goodyear / Tom Kitchen' with goodyear.com): that may be a person with a shop's word for a last name
    if names_nobody and SHOP.search(f"{f['first_name']} {f['last_name']}"):
        near = lambda s: max((SequenceMatcher(None, _letters(s), d).ratio() for d in shop - {""}), default=0)
        whole = " ".join(lines[bi : name_i + 1])  # a name can be set on two lines, 'VIRGINIA / BAKERY'
        if not f["company"] and near(f["title"]) >= 0.8:  # the firm below the name was read as the job title
            f["company"], f["title"] = f["title"], ""
            conf["company"] = 0.5
        elif best == name_i + 1 and domain_label(best):
            # The domain found the employer directly, but the apparent person's
            # name could itself be a shop. Have the reviewer confirm both lines.
            conf["company"] = min(conf["company"], 0.5)
        firm = COMPANY.search(f["company"]) or near(f["company"]) >= 0.8
        names_shop = near(whole) == 1 or not firm
    else:
        names_shop = False
    if names_shop:
        f["company"] = _tc(whole)
        f["first_name"] = f["last_name"] = f["title"] = ""
        conf["company"] = 0.5
    elif names_nobody:
        conf["name"] = min(conf["name"], 0.5)
    present = {
        "name": bool(f["first_name"]),
        "title": bool(f["title"]),
        "company": bool(f["company"]),
        "department": bool(f["department"]),
        "emails": bool(f["emails"]),
        "phones": bool(f["phones"]),
        "website": bool(f["website"]),
        "address": bool(f["address"]),
    }
    for k, v in present.items():
        if not v:
            conf[k] = None
    vals = [v for v in conf.values() if v is not None]
    f["confidence"] = conf
    f["overall_confidence"] = round(min(sum(vals) / len(vals), min(vals) + 0.25), 2) if vals else 0.0
    if not f["first_name"]:
        f["overall_confidence"] = min(f["overall_confidence"], 0.5)  # part-timer r1: 90 % with no name
    f["needs_review"] = [k for k, v in conf.items() if v is not None and v < 0.6] + (
        [] if f["first_name"] else ["name"]
    )
    _postprocess(f)
    return f


def _postprocess(f):
    """Spacing around '&' glued by OCR ('Hughes& Partners Law' -> 'Hughes & Partners Law'); 'AT&T', 'R&D' stay as they are."""
    for k in ("company", "title", "department", "address"):
        v = f.get(k)
        if isinstance(v, str) and "&" in v:
            v = re.sub(r"(?<=[a-z])&(?=\s)", " &", v)  # 'Hughes& Partners'
            v = re.sub(r"(?<=\s)&(?=[A-Za-z]{2})", "& ", v)  # 'Hughes &Partners'
            f[k] = re.sub(r"\s{2,}", " ", v)


def from_vlm(d: dict) -> dict:
    f = {
        k: d.get(k) or ("" if k not in ("emails", "phones", "social") else [])
        for k in [
            "first_name",
            "last_name",
            "title",
            "company",
            "department",
            "emails",
            "phones",
            "website",
            "address",
            "other_address",
            "social",
        ]
    }
    if isinstance(f["emails"], str):
        f["emails"] = [f["emails"]]
    f["phones"] = [p if isinstance(p, dict) else {"type": "work", "number": str(p)} for p in f["phones"]]
    f["confidence"] = {k: 0.7 for k in ["name", "title", "company", "emails", "phones", "website", "address"]}
    f["overall_confidence"] = 0.7
    return f
