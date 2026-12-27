"""Run python bench/qr_robustness.py. Offline, fictional contact codes only.

Each payload repeats under ten image conditions. Score exact decoded text and
exact contact values separately. This exercises the QR path, not OCR or capture.
"""

import io
import json
import sys
from collections import Counter
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import qr

VIEWS = (
    "clean",
    "quarter_turn",
    "small",
    "inverted",
    "tilted",
    "blurred",
    "low_contrast",
    "glare",
    "soft_small",
    "clipped",
)


def payloads():
    for i, (first, last, ext) in enumerate(
        [("Sage", "Birch", "8"), ("Nia", "Marsh", "024"), ("Leo", "Pike", "314159")]
    ):
        number = f"+1-202-555-01{i:02d}"
        mail = f"{first.lower()}@demo.example"
        contact = dict(first_name=first, last_name=last, emails=[mail], phones=[dict(type="work", number=number)])
        yield "mecard", f"MECARD:N:{last},{first};TEL:{number};EMAIL:{mail};;", contact
        for kind, version, tel, suffix in (
            ("v3", "3.0", "TEL;TYPE=WORK:", ""),
            ("v4", "4.0", 'TEL;VALUE=uri;TYPE="work,voice":tel:', ""),
            ("v4_ext", "4.0", 'TEL;VALUE=uri;TYPE="work,voice":tel:', f";ext={ext}"),
        ):
            text = "\r\n".join(
                [
                    "BEGIN:VCARD",
                    "VERSION:" + version,
                    f"N:{last};{first};;;",
                    f"FN:{first} {last}",
                    "EMAIL:" + mail,
                    tel + number + suffix,
                    "END:VCARD",
                ]
            )
            expected = contact
            if suffix:
                expected = contact | dict(phones=[dict(type="work", number=f"{number} x{ext}")])
            yield kind, text, expected


def render(code, contact, view):
    paper = Image.new("L", (900, 510), 255)
    draw = ImageDraw.Draw(paper)
    name = contact["first_name"] + " " + contact["last_name"]
    draw.text((60, 125), name, font=ImageFont.load_default(size=46), fill=20)
    draw.line((60, 211, 495, 211), fill=90, width=3)
    for i, label in enumerate([contact["emails"][0], contact["phones"][0]["number"]]):
        draw.text((60, 247 + 50 * i), label, font=ImageFont.load_default(size=25), fill=35)
    width = {"small": 106, "soft_small": 132}.get(view, 232)
    paper.paste(code.resize((width, width), Image.Resampling.LANCZOS), (705 - width // 2, 255 - width // 2))
    if view == "quarter_turn":
        paper = paper.transpose(Image.Transpose.ROTATE_90)
    elif view == "tilted":
        paper = paper.rotate(17, Image.Resampling.BICUBIC, expand=True, fillcolor=240)
    elif view == "inverted":
        paper = ImageOps.invert(paper)
    elif view == "blurred":
        paper = paper.filter(ImageFilter.GaussianBlur(1.45))
    elif view == "soft_small":
        paper = paper.filter(ImageFilter.GaussianBlur(1.0))
    elif view == "clipped":
        paper = paper.crop((0, 0, 795, 510))
    elif view == "low_contrast":
        paper = paper.point(lambda x: 140 + x * 0.22)
    elif view == "glare":
        draw.ellipse((677, 207, 725, 270), fill=255)
    out = io.BytesIO()
    paper.save(out, "JPEG", quality=83)
    return out.getvalue()


def exact(text, expected):
    got = qr.parse_vcard(text) or {}
    return {k: v for k, v in got.items() if v} == expected


def run():
    totals = {"payloads": Counter(), "all_views": Counter(), "by_view": {}, "by_payload": {}}
    for kind, text, contact in payloads():
        totals["payloads"]["n"] += 1
        totals["payloads"]["parsed_exact"] += int(exact(text, contact))
        code = qrcode.make(text, box_size=8, border=4).convert("L")
        for view in VIEWS:
            result = qr.decode(render(code, contact, view))
            counts = dict(
                n=1,
                decoded_exact=int(result == [text]),
                unexpected_decode=int(bool(result) and result != [text]),
                contact_exact=int(len(result) == 1 and exact(result[0], contact)),
            )
            totals["all_views"].update(counts)
            totals["by_view"].setdefault(view, Counter()).update(counts)
            totals["by_payload"].setdefault(kind, Counter()).update(counts)
    return totals


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
