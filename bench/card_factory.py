"""Generate fictional OCR transcripts, printable cards and paired camera views.

See bench/card_factory.md. iter_cards uses the standard library only. Rendering
uses the scanner's local Pillow, NumPy and OpenCV dependencies.
"""

import argparse
import hashlib
import json
import random
from functools import lru_cache
from pathlib import Path
from statistics import median

# Each block occupies its own box in a 100 x 100 grid. The order is the
# transcript reading order. P = person, B = business, C = contact channels.
LAYOUTS = {
    "header": ((1120, 640), [("B", 7, 5, 86, 26), ("P", 7, 34, 86, 27), ("C", 7, 65, 86, 31)]),
    "split": ((1152, 648), [("P", 5, 9, 39, 35), ("B", 5, 49, 39, 37), ("C", 49, 14, 47, 72)]),
    "portrait": ((720, 1080), [("P", 7, 8, 86, 25), ("B", 7, 38, 86, 20), ("C", 7, 64, 86, 30)]),
    "staircase": ((1120, 640), [("P", 4, 6, 70, 28), ("C", 18, 35, 74, 34), ("B", 29, 71, 65, 26)]),
    "byline": ((1120, 640), [("B", 5, 8, 90, 28), ("P", 5, 44, 39, 48), ("C", 48, 42, 48, 50)]),
    "bookend": ((1000, 700), [("B", 5, 8, 40, 43), ("P", 51, 8, 44, 43), ("C", 9, 55, 86, 40)]),
    "footer": ((1160, 640), [("P", 6, 10, 37, 47), ("C", 48, 5, 48, 55), ("B", 6, 65, 88, 30)]),
    "magazine": ((1000, 750), [("C", 5, 5, 90, 38), ("B", 5, 50, 42, 44), ("P", 52, 50, 43, 44)]),
    "narrow": ((620, 1120), [("B", 6, 6, 88, 21), ("C", 6, 31, 88, 36), ("P", 6, 72, 88, 23)]),
    "badge": ((740, 980), [("B", 6, 8, 88, 20), ("P", 6, 33, 88, 27), ("C", 6, 66, 88, 28)]),
    "sidebar": ((1200, 640), [("C", 5, 13, 46, 74), ("B", 57, 6, 38, 37), ("P", 57, 50, 38, 39)]),
    "square": ((840, 840), [("P", 8, 6, 84, 29), ("C", 8, 38, 84, 32), ("B", 8, 72, 84, 22)]),
}
# Family, corporate root, surname and telephone area code never cross splits.
SPLITS = {
    "train": (
        ("header", "split", "portrait", "staircase", "byline", "bookend"),
        "Briar Ember Harbor Moss Aspen Amber Finch Zephyr Maple River Ash Harborview",
        "Bennett Novak Winters Silva O'Neil Marsh Reed Salim Liu King Owen Park Ellis Wright Wu Almon Patel Hill Diaz Kato Romero Hill-Wong Miles Klein",
        "415 202 503 312 917 207 614 719",
    ),
    "validation": (
        ("footer", "magazine", "narrow"),
        "Lantern Laurel Marigold Otter",
        "Reyes Perry Wells Shah Quill Wells-Moore Watts Kim Flynn Ito Garcia Ng",
        "302 603 303 602",
    ),
    "test": (
        ("badge", "sidebar", "square"),
        "Hazel Juniper Spruce Birch",
        "Rose Carter Ling Ali MacKay Blake O'Dell Rossi Murphy Chen-Cruz Vega Keller",
        "212 404 509 804",
    ),
}
GIVEN = [
    "Lena",
    "Noah",
    "Luis",
    "Lina",
    "Vera",
    "Sophie",
    "Daniel",
    "Emily",
    "Olivia",
    "Mina",
    "Miles",
    "Avery",
    "Elise",
    "Aria",
    "Robin",
    "Tariq",
    "Eva",
    "Claire",
    "Anna",
    "Leila",
    "Henry",
    "Oscar",
    "Ari",
    "Mika",
    "Joel",
    "Simone",
    "Sonia",
    "Mei",
    "Omar",
    "Riley",
    "Malik",
    "Imani",
    "Nell",
    "Mira",
    "Elena",
    "Luca",
    "Isa",
    "Ada",
    "Mateo",
    "Bella",
]
STEMS = [
    "gate",
    "view",
    "craft",
    "loft",
    "lake",
    "stone",
    "ridge",
    "peak",
    "fall",
    "field",
    "grove",
    "vale",
    "point",
    "rise",
    "well",
    "shade",
    "wick",
    "bend",
    "port",
    "wave",
]
INDUSTRIES = (
    "Systems",
    "Design Studio",
    "Community Bank",
    "Supply",
    "Media Group",
    "Foods",
    "Research Labs",
    "Cooperative",
    "Health Partners",
    "Consulting",
    "Capital",
    "Training Center",
    "Machining",
)
LANGUAGES = {
    "en": (
        (
            "Director",
            "Field Scientist",
            "Operations Manager",
            "Surveyor",
            "Chief Financial Officer",
            "Senior Analyst",
            "Sales Lead",
            "Arts Educator",
        ),
        ("Member Services", "Customer Success", "Research and Development"),
        "Built for your future",
    ),
    "es": (("Analista", "Gerente de ventas", "Director general"), ("Operaciones", "Formación"), "Crecemos contigo"),
    "fr": (("Conseiller", "Responsable des ventes", "Ingénieur"), ("Recherche", "Développement"), "Ensemble avec vous"),
    "ja": (("代表取締役", "営業部長", "研究員"), ("企画部", "総務部"), "明日をつくる"),
    "ko": (("대표이사", "영업부장", "연구원"), ("기획팀", "인사팀"), "내일을 함께"),
}
SURNAMES = {"ja": ("青木", "山田", "小川"), "ko": ("정", "한", "송")}
NATIVE = {"ja": ("光", "真琴", "遥", "葵", "健"), "ko": ("서연", "지민", "도윤", "하준", "유진")}


def _seed(*parts):
    return int.from_bytes(hashlib.sha256(repr(parts).encode()).digest()[:8], "big")


def _misread(address, rng):
    login, host = address.split("@")
    # Very similar complete alternatives, plus an occasional lost separator.
    alternatives = [
        address.replace("@", "a"),
        login + "@" + host[:-3] + "corn",
        login + "@" + host.replace("m", "rn", 1),
    ]
    if "." in login:
        alternatives.append(login.replace(".", "") + "@" + host)
    for a, b in (("l", "1"), ("i", "l"), ("o", "0"), ("m", "rn"), ("rn", "m"), ("s", "5")):
        if a in login:
            alternatives.append(login.replace(a, b, 1) + "@" + host)
    return rng.choice([s for s in alternatives if s != address])


def _contact(rng, split, language, index):
    _, roots, names, codes = SPLITS[split]
    first = rng.choice(GIVEN)
    last = rng.choice(names.split())
    name = first + " " + last
    brand = rng.choice(roots.split()) + rng.choice(STEMS)
    sector = rng.choice(INDUSTRIES)
    if language in NATIVE:
        name = SURNAMES[language][list(SPLITS).index(split)] + " " + rng.choice(NATIVE[language])
        sector = "株式会社" if language == "ja" else "주식회사"
    roles, units, tagline = LANGUAGES[language]
    role = rng.choice(roles) if rng.random() < 0.78 else ""
    department = rng.choice(units) if rng.random() < 0.36 else ""
    company = [brand, sector] if rng.random() < 0.47 else [brand + " " + sector]
    if rng.random() < 0.07:
        company = []
    # Never generate an address at a real webmail provider. Omit the
    # corporate website on cards with an unrelated fictional mailbox.
    host = brand.lower()
    unrelated = False
    if language not in NATIVE:
        if company and rng.random() < 0.15:
            company = [brand]
        if rng.random() < 0.14:
            company = [s.upper() for s in company]
        if rng.random() < 0.28:
            initials = "".join(w[0].lower() for w in sector.split())
            host += rng.choice(("-" + initials, sector.lower().replace(" ", ""), "-group"))
        if rng.random() < 0.09:
            unrelated = True
            host = {"train": "inbox", "validation": "mailbox", "test": "myletters"}[split]
    site = host + ".example.com"
    # Repeated identities stay within a split. Include generic, surname,
    # initial, punctuated and numbered local parts.
    user = rng.choice(
        (
            first + "." + last,
            first[0] + last,
            first + "_" + last,
            first + last[0],
            last,
            "hello",
            "office",
            first + "-" + last,
        )
    )
    user = user.lower().replace("'", "")
    if rng.random() < 0.21:
        user += str(index % 100)
    email = user + "@" + site
    emails = [] if rng.random() < 0.07 else [email]
    if emails and rng.random() < 0.08:
        emails.append("support@" + site)
    web = ["www." + site] if not unrelated and rng.random() < 0.73 else []
    phone = f"({rng.choice(codes.split())}) 555-01{rng.randrange(100):02d}"
    if rng.random() < 0.23:
        phone += f" ext {rng.randrange(500):03d}"
    fields = {
        "name": [name],
        "company": [" ".join(company)] if company else [],
        "title": [role] if role else [],
        "department": [department] if department else [],
        "emails": emails,
        "website": web,
        "phones": [phone],
        "address": [],
    }
    business = [("company", s) for s in company]
    if rng.random() < 0.33:
        business.append(("slogan", tagline))
    person = [("name", name)]
    if role:
        person.insert(0 if rng.random() < 0.2 else 1, ("title", role))
    if department:
        person.append(("department", department))
    contacts = [(k, s) for k in ("emails", "phones", "website") for s in fields[k]]
    if rng.random() < 0.5:
        contacts.reverse()
    return fields, {"P": person, "B": business, "C": contacts}


def _layout(family, blocks):
    # Coordinates are normalized line slots, also used as hard clipping limits
    # for rendering. Preserve printed lines separately from simulated readings.
    _, grid = LAYOUTS[family]
    slots = []
    for code, x, y, w, h in grid:
        entries = blocks[code]
        if not entries:
            continue
        step = h / len(entries)
        for j, (field, value) in enumerate(entries):
            height = min(step * 0.8, {"name": 10, "company": 8}.get(field, 6))
            top = y + (j + 0.5) * step - height / 2
            box = [round(z / 100, 5) for z in (x, top, w, height)]
            slots.append((field, value, box))
    typical = median(b[3] for _, _, b in slots)
    return [
        {"field": k, "text": s, "box": b, "col": int(b[0] >= 0.48), "top": b[1], "rel_h": round(b[3] / typical, 2)}
        for k, s, b in slots
    ]


def iter_cards(count=1000, seed=2027, split="train", language="en"):
    """Yield exactly count records within one split, independent of prior calls."""
    if count < 1 or split not in SPLITS or language not in LANGUAGES:
        raise ValueError("Check count, split and language")
    families = SPLITS[split][0]
    for i in range(count):
        family = families[i % len(families)]
        key = _seed(seed, split, language, i)
        rng = random.Random(key)
        fields, blocks = _contact(rng, split, language, i)
        printed = _layout(family, blocks)
        lines = []
        for p in printed:
            line = {k: v for k, v in p.items() if k != "field"}
            if p["field"] == "emails":
                email = p["text"]
                options = [email if rng.random() < 0.56 else _misread(email, rng) for _ in range(3)]
                line.update(text=options[0], readings=options, second=options[1:])
            lines.append(line)
        yield {
            "id": f"{split}-{language}-{key:016x}",
            "family": family,
            "split": split,
            "language": language,
            "expected": fields,
            "printed": printed,
            "lines": lines,
        }


@lru_cache(maxsize=48)
def _font(language, bold, serif, size):
    from PIL import ImageFont

    if language in NATIVE:
        # Noto CJK collections contain region-specific faces at fixed indices.
        fallback = "meiryo.ttc" if language == "ja" else "malgun.ttf"
        faces = [
            ("NotoSansCJK-" + ("Bold" if bold else "Regular") + ".ttc", int(language == "ko")),
            (fallback, 0),
            ("ヒラギノ角ゴシック W3.ttc" if language == "ja" else "AppleSDGothicNeo.ttc", 0),
        ]
    else:
        base = "DejaVuSerif" if serif else "DejaVuSans"
        faces = [(base + ("-Bold" if bold else "") + ".ttf", 0), ("arialbd.ttf" if bold else "arial.ttf", 0)]
    for path, index in faces:
        try:
            return ImageFont.truetype(path, size, index=index)
        except OSError:
            continue
    if language in NATIVE:
        raise ValueError("Install Noto Sans CJK to render this script, or use --transcripts-only")
    return ImageFont.load_default(size)


def _draw_line(draw, dimensions, line, language, serif, align, ink):
    text = line["text"]
    width, height = dimensions
    x, y, w, h = [round(a * b) for a, b in zip(line["box"], (width, height, width, height), strict=True)]
    bold = line["field"] in {"name", "company"}
    # Font metrics include the ink of descenders, accents and italic overhangs.
    size = min(h, 72 if bold else 42)
    while size >= 8:
        font = _font(language, bold, serif and bold, size)
        left, top, right, bottom = font.getbbox(text)
        tw, th = right - left, bottom - top
        if tw <= w and th <= h:
            draw.text((x + round((w - tw) * align) - left, y + (h - th) // 2 - top), text, font=font, fill=ink)
            return
        size = min(size - 1, int(size * min(w / tw, h / th)))
    raise ValueError("Printed line exceeds its allotted space")


def render(card):
    """Render only the annotated print lines. Decorations occupy the page margins."""
    from PIL import Image, ImageDraw

    family = card["family"]
    size, _ = LAYOUTS[family]
    w, h = size
    rng = random.Random(_seed(card["id"], "print"))
    paper, ink, accent = rng.choice(
        [
            ("#fffaf1", "#293041", "#963b11"),
            ("#f6fcff", "#152735", "#015766"),
            ("#193344", "#ffffff", "#a1eacf"),
            ("#fffefe", "#2a253e", "#694698"),
            ("#f9f6f0", "#263b32", "#265844"),
            ("#241e32", "#fbfbff", "#f9c691"),
        ]
    )
    img = Image.new("RGB", size, paper)
    draw = ImageDraw.Draw(img)
    align = {"badge": 0.5, "header": 0.5, "bookend": 0.5, "staircase": 1, "footer": 1, "square": 0.5}.get(family, 0)
    if family in ("split", "sidebar", "magazine", "byline"):
        x, y0, y1 = {
            "split": (0.465, 0.06, 0.94),
            "sidebar": (0.54, 0.07, 0.93),
            "magazine": (0.49, 0.5, 0.94),
            "byline": (0.46, 0.42, 0.92),
        }[family]
        draw.line((w * x, h * y0, w * x, h * y1), fill=accent, width=3)
    else:
        draw.rectangle((0, 0, int(w * 0.018), h), fill=accent)
    draw.rectangle((0, 0, w, int(h * 0.018)), fill=accent)
    serif = rng.random() < 0.45
    for line in card["printed"]:
        color = accent if line["field"] in {"company", "title", "slogan"} else ink
        _draw_line(draw, size, line, card["language"], serif, align, color)
    return img


def capture(image, card_id, number):
    """Place the full card on a desk at an angle and return a simulated camera JPEG."""
    import cv2
    import numpy as np

    rng = np.random.default_rng(_seed(card_id, number))
    # Reframe each photograph independently. The first shot is not always the easiest.
    profile = (_seed(card_id, "conditions") + number) % 3
    yaw, pitch, roll = np.deg2rad(rng.uniform([3, 4, 1], [16, 11, 6]) * rng.choice([-1, 1], 3))
    w, h = image.size
    corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    x, y = (corners - [w / 2, h / 2]).T
    x, z = x * np.cos(yaw), -x * np.sin(yaw)
    y, z = y * np.cos(pitch) - z * np.sin(pitch), y * np.sin(pitch) + z * np.cos(pitch)
    x, y = x * np.cos(roll) - y * np.sin(roll), x * np.sin(roll) + y * np.cos(roll)
    focal = max(w, h) * rng.uniform(1.3, 1.9)
    scale = rng.uniform(0.68, 0.96)
    points = np.column_stack((x, y)) * (scale * focal / (focal + z))[:, None]
    padding = rng.uniform(30, 80, (2, 2))
    points += padding[0] - points.min(axis=0)
    width, height = np.ceil(points.max(axis=0) + padding[1]).astype(int).tolist()
    transform = cv2.getPerspectiveTransform(corners, points.astype("float32"))

    grain = rng.normal(0, 5, (height // 3, width // 30)).astype("float32")
    desk = cv2.resize(grain, (width, height))[:, :, None] + rng.uniform(85, 160, 3).astype("float32")
    shadow = np.zeros((height, width), dtype="uint8")
    cv2.fillConvexPoly(shadow, np.int32(points + 6), 90)
    desk *= 1 - cv2.GaussianBlur(shadow, (25, 25), 5)[:, :, None].astype("float32") / 255
    frame = np.clip(desk, 0, 255).astype("uint8")
    cv2.warpPerspective(np.asarray(image), transform, (width, height), dst=frame, borderMode=cv2.BORDER_TRANSPARENT)
    # Soft illumination changes and exposure loss. Keep the labels visible.
    axis = np.linspace(-1, 1, width, dtype="float32")[None, :]
    slope = rng.uniform(-0.7, 0.7) * np.linspace(-1, 1, height, dtype="float32")[:, None]
    across = (axis + slope) * float(rng.choice([-1.0, 1.0]))
    light = 1 - 0.06 * across
    if profile == 1:
        light -= 0.12 * (1 + np.tanh((across - 0.08) / 0.17))
    pixels = frame.astype("float32") * light[:, :, None]
    if profile == 2:
        glare = 0.32 * np.exp(-(((across - rng.uniform(-0.55, 0.55)) / 0.22) ** 2))
        pixels += (255 - pixels) * glare[:, :, None]
    pixels = cv2.GaussianBlur(pixels, (5, 5), float(rng.uniform(0.4, 0.9)))
    pixels += rng.normal(0, 2, (height, width, 1))
    bgr = np.clip(pixels, 0, 255).astype("uint8")[:, :, ::-1]
    quality = int(rng.integers(76, 95))
    ok, data = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("Could not encode camera photo")
    return data.tobytes(), {
        "profile": ("ambient", "shadow", "glare")[profile],
        "quality": quality,
        "corners": points.round(2).tolist(),
        "width": width,
        "height": height,
    }


def generate(out, count, seed, split, language, views=3, transcripts_only=False):
    """Write to a fresh directory. A paired manifest appears only on success."""
    if count < 1 or views < 1 or split not in SPLITS or language not in LANGUAGES:
        raise ValueError("Choose a positive card count and camera count and a supported split and language")
    if not transcripts_only:
        _font(language, False, False, 24)
    out = Path(out)
    out.mkdir(parents=True)
    manifest = []
    with (out / "records.jsonl").open("w", encoding="utf-8") as stream:
        for card in iter_cards(count, seed, split, language):
            if not transcripts_only:
                stem = card["id"]
                paired = {"reference": stem + ".png", "expected": card["expected"], "views": []}
                card["photos"] = []
                with render(card) as image:
                    image.save(out / paired["reference"])
                    for k in range(views):
                        filename = f"{stem}-{k + 1}.jpg"
                        data, info = capture(image, stem, k)
                        (out / filename).write_bytes(data)
                        paired["views"].append(filename)
                        card["photos"].append(dict(file=filename, **info))
                manifest.append(paired)
            stream.write(json.dumps(card, ensure_ascii=False) + "\n")
    if manifest:
        (out / "views.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    summary = {"count": count, "seed": seed, "split": split, "language": language, "photos": len(manifest) * views}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path, help="New directory for generated examples")
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--seed", type=int, default=2027)
    p.add_argument("--split", choices=SPLITS, default="train")
    p.add_argument("--language", choices=LANGUAGES, default="en")
    p.add_argument("--views", type=int, default=3)
    p.add_argument(
        "--transcripts-only", action="store_true", help="Generate labels and simulated OCR without rendering"
    )
    try:
        result = generate(**vars(p.parse_args()))
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
