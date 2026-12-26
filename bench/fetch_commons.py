"""Download the photos in the Wikimedia Commons category "Business cards" (freely licensed) into bench/real/, with the
license and source of each one in SOURCES.json. Run it again for photos added since: what is there stays as it is.

    python bench/fetch_commons.py

The cards belong to real people, so bench/real/ is git-ignored. That goes for a list of the titles too: many are names."""

import json, os, re, sys, urllib.parse, urllib.request

API = "https://commons.wikimedia.org/w/api.php?"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real")


def get(url):
    r = urllib.request.Request(url, headers={"User-Agent": "GACpilot/0.1 research"})
    with urllib.request.urlopen(r, timeout=60) as f:
        return f.read()


def photos():
    """(title, image info) of every file in the category; the API answers in parts and says how to ask for the next one."""
    q = {
        "action": "query",
        "generator": "categorymembers",
        "gcmtitle": "Category:Business cards",
        "gcmtype": "file",
        "gcmlimit": 50,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata",
        "iiurlwidth": 1600,
        "format": "json",
    }
    more = {}
    while more is not None:
        a = json.loads(get(API + urllib.parse.urlencode({**q, **more})))
        for p in a.get("query", {}).get("pages", {}).values():
            if p.get("imageinfo"):
                yield p["title"], p["imageinfo"][0]
        more = a.get("continue")


def main(out=OUT):
    os.makedirs(out, exist_ok=True)
    src = os.path.join(out, "SOURCES.json")
    meta = {}
    if os.path.exists(src):
        with open(src, encoding="utf-8") as f:
            meta = json.load(f)
    have = {m["title"] for m in meta.values()}
    # new photos get new numbers: bench/real_gt.json has the right answers by file name
    n = 1 + max([int(m[1]) for m in (re.match(r"wc_(\d+)\.", x) for x in os.listdir(out)) if m], default=-1)
    try:
        for t, p in photos():
            if t in have:
                continue
            try:
                data = get(p.get("thumburl") or p["url"])
            except OSError as e:  # one photo that fails doesn't stop the rest
                print("FAIL", t, e, file=sys.stderr)
                continue
            name = f"wc_{n:02d}.jpg"
            n += 1
            with open(os.path.join(out, name), "wb") as f:
                f.write(data)
            em = p.get("extmetadata", {})
            meta[name] = {
                "title": t,
                "source": p.get("descriptionurl"),
                "license": em.get("LicenseShortName", {}).get("value"),
            }
            print(name, t, meta[name]["license"])
    except (OSError, ValueError) as e:
        print("Wikimedia Commons didn't answer as expected. Try again later.", e, file=sys.stderr)
        return 1
    finally:
        with open(src, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
    print(len(meta), "photos in", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
