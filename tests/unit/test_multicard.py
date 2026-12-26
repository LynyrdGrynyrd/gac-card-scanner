"""Several cards on one photo or page: nobody is dropped without a word, and people read as ONE card are flagged and kept
out of bulk approve. Invented people only (tests/r18/gen_r18.py)."""

import io, os, sys
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "r18"))
import gen_r18 as G
from app import formats as F

WHITE = (252, 252, 250)


def _white(i, w=1050, h=600):
    """Print only, no outline and no colour: a white card on a white scanner bed."""
    name, title, company, mail, tel = G.PEOPLE[i]
    im = Image.new("RGB", (w, h), WHITE)
    d = ImageDraw.Draw(im)
    lines = ((60, company, 46), (190, name, 56), (270, title, 38), (400, "Tel " + tel, 38), (460, mail, 38))
    for y, t, size in lines:
        d.text((60, y), t, fill=(20, 20, 30), font=ImageFont.truetype(os.path.join(G.FONT, "OpenSans.ttf"), size))
    return im


def _page(cards, back=WHITE):
    pg = Image.new("RGB", (2550, 3300), back)
    for k, c in enumerate(cards):
        pg.paste(c, (150 + (k % 2) * 1200, 150 + (k // 2) * 760))
    return pg


def _jpg(im):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92)
    return b.getvalue()


def _names(data, fname):
    return [n for _, n in F.expand(data, fname)]


# ---------------------------------------------------------------- cutting a page up
def test_a_card_without_an_outline_is_kept_as_the_rest():
    pg = _page([G.card(0), G.card(1), _white(2), G.card(3)])
    assert _names(_jpg(pg), "sheet.jpg") == [
        "sheet (card 1 of 3).jpg",
        "sheet (card 2 of 3).jpg",
        "sheet (card 3 of 3).jpg",
        "sheet (rest of the photo).jpg",
    ]
    rest = F.split_sheet(pg)[1]
    assert rest.width < 1300 and rest.height < 900  # the lost card only, not the whole page
    b = io.BytesIO()
    pg.save(b, "PDF", resolution=300)
    names = _names(b.getvalue(), "s.pdf")
    assert names[0] == "s.pdf (page 1 of 1, card 1 of 3)" and names[-1] == "s.pdf (page 1 of 1, rest of the page)"


@pytest.mark.parametrize("back", [WHITE, (122, 88, 62), (38, 41, 54)])
def test_nothing_left_over_adds_nothing(back):
    parts, rest = F.split_sheet(_page([G.card(i) for i in range(4)], back))
    assert len(parts) == 4 and rest is None


def test_a_stray_mark_is_not_a_card():
    pg = _page([G.card(i) for i in range(4)])
    ImageDraw.Draw(pg).text((200, 2600), "Expo, page 3", fill=(20, 20, 20), font=G._font(40))
    assert F.split_sheet(pg)[1] is None


def test_one_card_with_picture_blocks_stays_one_card():
    """The two pictures were cut out as "2 cards", and the name, phone and email between them were lost."""
    im = Image.new("RGB", (1050, 600), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([40, 40, 480, 330], fill=(90, 120, 80))
    d.rectangle([570, 40, 1010, 330], fill=(150, 40, 40))
    d.text((40, 380), "Avery Testwell, Operations Manager", fill=(20, 20, 20), font=G._font(34))
    d.text((40, 450), "330-555-0101   avery@example.com", fill=(20, 20, 20), font=G._font(34))
    assert len(F.find_cards(im)[0]) == 2
    assert F.expand(_jpg(im), "c.jpg") is None
