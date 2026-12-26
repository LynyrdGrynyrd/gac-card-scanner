"""The front page and the documents it points to: no dead links or anchors, light pictures with a description, and the
statements a visitor relies on. When the developer part of README moved to docs/DEVELOPING.md (2026-12), three other
documents still sent people to the old sections."""

import glob, os, re, urllib.parse
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DOCS = sorted(
    os.path.relpath(p, ROOT).replace(os.sep, "/")
    for d in ("", "docs", "mctrade-dryrun", "tests/unit")
    for p in glob.glob(os.path.join(ROOT, d, "*.md"))
)
# help pictures the two printed guides still name but that are not in the repository; remove a line when its guide is fixed
MISSING = {
    "app/static/ui/help-img/05_queue.webp",
    "app/static/ui/help-img/07_validation_dialog.webp",
    "app/static/ui/help-img/21_export_done.webp",
    "app/static/ui/help-img/22_export_history.webp",
}


def read(p):
    with open(os.path.join(ROOT, p), encoding="utf-8") as f:
        return f.read()


def prose(p):
    """The page without code: a link inside a code sample is not a link."""
    t = re.sub(r"`[^`\n]*`", "", re.sub(r"^```.*?^```", "", read(p), flags=re.M | re.S))
    # what docs/SIGNING.md quotes is text to paste into README one day: its links start there
    return re.sub(r"^>.*$", "", t, flags=re.M) if p == "docs/SIGNING.md" else t


def anchors(p):
    """The #names GitHub gives the headings: lower case, punctuation dropped, spaces to hyphens."""
    out = set()
    for h in re.findall(r"^#{1,6} +(.+?)\s*$", re.sub(r"^```.*?^```", "", read(p), flags=re.M | re.S), re.M):
        out.add(re.sub(r"[^\w\- ]", "", re.sub(r"\]\([^)]*\)", "]", h).lower()).replace(" ", "-"))
    return out


def exists(rel):
    """os.path.exists with the exact upper and lower case: GitHub is case-sensitive, Windows and macOS are not."""
    d = ROOT
    for part in rel.split("/"):
        if part not in os.listdir(d):
            return False
        d = os.path.join(d, part)
    return True


@pytest.mark.parametrize("page", DOCS)
def test_links_and_anchors_work(page):
    dead = []
    for url in re.findall(r"\]\(\s*<?([^)\s>]+)", prose(page)):
        if re.match(r"[a-z]+:", url):
            continue  # another site
        path, _, anchor = urllib.parse.unquote(url).partition("#")
        rel = os.path.normpath(os.path.join(os.path.dirname(page), path)).replace(os.sep, "/") if path else page
        if rel in MISSING:
            continue
        if not exists(rel) or (anchor and rel.endswith(".md") and anchor not in anchors(rel)):
            dead.append(url)
    assert not dead, f"{page}: dead links {dead}"


@pytest.mark.parametrize("page", DOCS + ["docker-entrypoint.sh", "start.command", "start.bat"])
def test_no_pointer_to_a_readme_section_that_moved(page):
    """'see README "Building the installers"' is not a link, so the test above can't see it."""
    for doc, title in re.findall(r"\b(README|DEVELOPING)(?:\.md)?\]?(?:\([^)]*\))?,? \(?\"([^\"\n]+)\"", read(page)):
        if title == "Code signing policy":  # docs/SIGNING.md: a section still to be written
            continue
        target = "README.md" if doc == "README" else "docs/DEVELOPING.md"
        assert re.search(r"^#+ .*" + re.escape(title), read(target), re.M), f"{page} points to {target}, '{title}'"


def test_front_page_pictures_are_light_described_and_used():
    pics = re.findall(r"!\[([^\]]*)\]\((docs/screenshots/[^)]+)\)", read("README.md"))
    assert pics
    for alt, path in pics:
        assert len(alt) > 40, f"{path}: say in words what the picture shows"
        assert os.path.getsize(os.path.join(ROOT, path)) < 300_000, f"{path} is too heavy"
    kept = {os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "docs/screenshots/*")) if os.path.isfile(p)}
    assert kept == {os.path.basename(p) for _, p in pics}  # an old picture nobody links to only confuses


def test_front_page_says_what_goes_online():
    """The update check is on by default (app/auth.py), so 'never goes online' would be wrong. README links to the privacy
    note for the details, so the note must say the same."""
    t = " ".join(read("README.md").split())
    assert "asks GitHub whether there is a newer version" in t and "Hugging Face" in t
    assert not re.search(r"no cloud calls|never (goes|connects)|fully offline", t, re.I)
    note = read("PRIVACY-NOTE.md")
    assert "asks GitHub whether there is a newer version" in note and "Nothing goes to the internet:" not in note


def test_generated_card_score_is_never_quoted_alone():
    """97% holds for generated cards only; without the figures for photos of printed cards next to it, it misleads."""
    parts = [" ".join(b.split()) for b in re.split(r"\n(?=- |\n)", read("README.md"))]
    generated = [b for b in parts if "Generated test cards" in b]
    assert generated and all("73%" in b and "only 20%" in b for b in generated)
    assert not [b for b in parts if b not in generated and re.search(r"\b9[5-9](\.\d)?%", b)]


def test_accuracy_is_stated_in_one_place():
    """HANDOFF gave 85% and 93% (26 cards) next to README's 76% and 92% (36 cards). Now README has the figures and the
    others link to it, so there is one place to correct after the next measurement."""
    assert "## Results" in read("README.md")
    limits = read("HANDOFF.md").split("## Known limits", 1)[1].split("\n## ", 1)[0]
    line = next(ln for ln in limits.splitlines() if "**Accuracy:**" in ln)
    assert "README.md#results" in line and not re.search(r"\d ?%", line)


@pytest.mark.parametrize("page", ["CLAUDE.md", "OSS-SURVEY.md", "docs/DEVELOPING.md", "DECISIONS.md"])
def test_the_newer_text_reader_is_written_down_as_tried_and_rejected(page):
    """On 36 real cards it fixed 11 fields and broke 9. The documents still called it the next step."""
    t = " ".join(read(page).split())
    assert re.search(r"PP-OCRv6.{0,400}11 (fields )?fixed, 9 broken", t), page
    assert not re.search(r"adopt(ing)? after a real-card check|not yet adopted", t), page


def test_front_page_does_not_promise_a_verified_mc_trade_file():
    """MemberClicks does not publish the template's header row and most column names are inferred (mctrade-dryrun/
    DOCS-NOTES.md, section 3). README said the file has the layout 'that MC Trade publishes'."""
    t = " ".join(read("README.md").replace("*", "").split())
    export = t[t.index("3. Export. ") : t.index("Under the hood")]
    assert "gives only a few of the column names" in export and "has not been tried" in export
    assert not re.search(r"layout[^.]*publish|publish[^.]*layout|MC Trade-ready", t)


@pytest.mark.parametrize("page", ["README.md", "docs/DEVELOPING.md"])
def test_ai_helper_is_not_recommended_for_small_computers(page):
    """It used 6.4 GB: with 8 GB there is nothing left for the system and the scanner. README said '8 GB or more'."""
    t = " ".join(read(page).split())
    assert "6.4 GB of memory in a test" in t and "at least 12 GB" in t and not re.search(r"\b8 GB", t)


def test_developer_guide_names_the_parts_that_do_the_work():
    """The old list left out the two files most of the work happens in."""
    t = read("docs/DEVELOPING.md")
    listed = set(re.findall(r"`(?:app/)?(\w+\.py)`", t))
    code = {f for f in os.listdir(os.path.join(ROOT, "app")) if f.endswith(".py") and f != "__init__.py"}
    assert {"ui.py", "pipeline.py"} <= listed
    assert not [m for m in re.findall(r"`app/(\w+\.py)`", t) if m not in code]
