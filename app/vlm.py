"""Optional local vision-LLM extractor (default Qwen3-VL-4B-Instruct GGUF, Apache-2.0; fallback Qwen2.5-VL-3B, research license; via llama.cpp llama-server, OpenAI-compatible API).
Runs fully local. Enable with VLM_URL (default http://127.0.0.1:8090). Never sends data off-box, UNLESS an admin switched
"Where cards are read" to "Cloud service": then the photo of the card and the text read from it go to that service. The key
and the on/off rule live in app/cloud.py; this file only builds the request."""

import base64, io, json, os, re, urllib.parse, urllib.request
from PIL import Image, ImageOps
from . import cloud, textclean
from .cloud import CloudError  # a short calm message only: never the provider's text, never the key

URL = os.getenv("VLM_URL", "http://127.0.0.1:8090")
PROMPT = """You are reading a business card photo. OCR text (may contain errors) is given as a hint:
---
{ocr}
---
Return ONLY a JSON object with keys:
first_name, last_name, title, company, department, emails (list), phones (list of {{"type": "work|mobile|fax|home", "number": "..."}}), website, address.
Rules: company is the organization (often the logo text). Copy text exactly as printed on the card; use "" or [] when absent. Do not invent anything.
The OCR often glues or swaps letters (e.g. "Rnbber CityRobotics" for "Rubber City Robotics", "rn" for "m"): read each word from the IMAGE,
and check company and job title as carefully as names. Keep each address line separated by ", ".
title = job role only; department/division/section lines -> department. company = full printed org name, not just the logo word.
Phone type from its label, even in another column (Cell/M -> mobile, F/fx -> fax); a postal code is not a phone.{hints}"""

_S = {"type": "string"}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["first_name", "last_name", "title", "company", "department", "emails", "phones", "website", "address"],
    "properties": {
        "first_name": _S,
        "last_name": _S,
        "title": _S,
        "company": _S,
        "department": _S,
        "emails": {"type": "array", "items": _S, "maxItems": 4},
        "phones": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "number"],
                "properties": {"type": {"enum": ["work", "mobile", "fax", "home"]}, "number": _S},
            },
        },
        "website": _S,
        "address": _S,
    },
}
# Compact instruction (round 6 speed work): same keys/rules, ~45% fewer prompt tokens. VLM_PROMPT=long restores the old one.
PROMPT_SHORT = """Business card photo. Return JSON: first_name, last_name, title, company, department, emails, phones (type work|mobile|fax|home + number), website, address.
Copy text exactly as printed; company = organization (often the logo). Use "" or [] when absent; never invent.
OCR hint (may have errors):
{ocr}"""
STRICT = os.getenv("VLM_SCHEMA", "1") == "1"  # llama.cpp grammar-constrained decoding: output always matches SCHEMA


def _local():
    """Is the AI on this computer (and not on another one in the office)?"""
    return (urllib.parse.urlsplit(URL).hostname or "") in ("127.0.0.1", "localhost", "::1")


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _open(req, timeout):
    """urlopen follows the computer's proxy settings even to 127.0.0.1: behind an office proxy the AI looked switched off,
    and a proxy that passes such requests on would have seen the card photos."""
    return (_DIRECT.open if _local() else urllib.request.urlopen)(req, timeout=timeout)


def _api_key():
    """Key for llama-server's "Authorization: Bearer" check, or "" (then no header is sent).
    VLM_API_KEY if set; otherwise the per-start random key the desktop AI helper wrote (app/ai_helper.py KEY_FILE), but
    only for a server on this computer. A llama-server started by hand without --api-key needs no key."""
    k = os.getenv("VLM_API_KEY", "").strip()
    if k:
        return k
    if not _local():
        return ""
    from . import paths

    try:
        with open(paths.data("ai-helper", "api-key"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _headers():
    h = {"Content-Type": "application/json"}
    k = _api_key()
    if k:
        h["Authorization"] = "Bearer " + k
    return h


def available(timeout=1.5):
    try:
        if cloud.selected():
            return cloud.active()  # on and a key is set; no request to the provider per card
        return json.loads(_open(URL + "/health", timeout).read()).get("status") == "ok"
    except Exception:
        return False


def loading(timeout=1.0):
    """The model server is there but not ready: llama-server answers /health with 503 while it loads the model."""
    try:
        _open(URL + "/health", timeout).close()
    except Exception as e:
        return getattr(e, "code", None) == 503
    return False


MAX_SIDE = int(os.getenv("VLM_MAX_SIDE", "896"))  # longest image side sent; Qwen3-VL ~ (w/32)*(h/32) image tokens
MAX_TOKENS = int(os.getenv("VLM_MAX_TOKENS", "400"))
OCR_CHARS = int(os.getenv("VLM_OCR_CHARS", "1500"))
LAST = {}  # server timings of the last call (prompt_n, prompt_ms, predicted_n, predicted_ms) for benchmarks / ETA


def _prep(data: bytes, max_side: int, crop: bool):
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    if crop:  # send only the card (perspective crop already used by the OCR pass) instead of the whole photo
        try:
            from . import ocr

            c, found = ocr.crop_card(img)
            if found and 1.25 <= max(c.size) / min(c.size) <= 2.2:
                img = c  # audit 2026-10: only a card-shaped crop (not a logo box)
        except Exception:
            pass
    img.thumbnail((max_side, max_side))
    return img


ALL_KEYS = ["first_name", "last_name", "title", "company", "department", "emails", "phones", "website", "address"]
WHY_KEYS = {
    "name": ["first_name", "last_name"],
    "company": ["company"],
    "title": ["title"],
    "emails": ["emails"],
    "phones": ["phones"],
}


def keys_for(why, fields=None):
    """Only ask the model for what needs checking (fewer output tokens = the biggest time saving on CPU):
    the uncertain fields (ai_reason) + fields the fast pass left empty. None = everything."""
    if not why or any(w not in WHY_KEYS for w in why):
        return None
    ks = [k for w in why for k in WHY_KEYS[w]]
    for k in ALL_KEYS:
        if fields is not None and not fields.get(k) and k not in ks:
            ks.append(k)
    if "first_name" in ks and "last_name" not in ks:
        ks.append("last_name")
    return [k for k in ALL_KEYS if k in ks]


def _schema(keys):
    return dict(SCHEMA, required=keys, properties={k: SCHEMA["properties"][k] for k in keys})


def _hint_text(hints):
    return ("\nThe scanner's checks flagged (verify these against the image): " + hints[:600]) if hints else ""


def _prompt_for(keys, ocr_text, hints=""):
    if os.getenv("VLM_PROMPT", "long") == "long":
        return PROMPT.format(ocr=ocr_text[:OCR_CHARS], hints=_hint_text(hints))
    if keys is None:
        return PROMPT_SHORT.format(ocr=ocr_text[:OCR_CHARS]) + _hint_text(hints)
    want = ", ".join("phones (type work|mobile|fax|home + number)" if k == "phones" else k for k in keys)
    return PROMPT_SHORT.replace(
        "first_name, last_name, title, company, department, emails, phones (type work|mobile|fax|home + number), website, address",
        want,
    ).format(ocr=ocr_text[:OCR_CHARS]) + _hint_text(hints)


CLOUD_TIMEOUT = 60
CLOUD_MAX_TOKENS = 4000  # a model that thinks spends tokens before the answer
# only for the cloud service: what the local model is asked stays as it was measured
GIVEN_NAME = "\nfirst_name is the given name only: leave out a middle name or middle initial."


def _cloud_post(body):
    cfg = cloud.config()
    if not cfg:  # off, demo mode, no key, or an address that is not https
        raise CloudError("cloud reading is not set up", "off")
    base, model, key = cfg
    LAST["service"] = cloud.service()  # for the card's history, also when no answer comes back
    image, text = body["messages"][0]["content"]
    b = {k: v for k, v in body.items() if k != "cache_prompt"}  # llama.cpp-only field
    b.update(
        model=model,
        max_tokens=CLOUD_MAX_TOKENS,
        reasoning_effort="low",
        messages=[{"role": "user", "content": [image, text | {"text": text["text"] + GIVEN_NAME}]}],
    )
    return cloud.post(base, "/chat/completions", b, key, CLOUD_TIMEOUT)


def extract(
    data: bytes, ocr_text: str = "", max_side=None, timeout=int(os.getenv("VLM_TIMEOUT", "600")), keys=None, hints=""
):
    LAST.clear()
    # audit 2026-10: card crop by default (VLM_CROP=0: whole photo)
    img = _prep(data, max_side or MAX_SIDE, os.getenv("VLM_CROP", "1") == "1")
    to_cloud = cloud.selected()  # an admin chose the cloud service: the same request, to a different address
    if to_cloud:
        img.info = {}  # a comment hidden in the photo would be written into the copy that leaves this computer
    b = io.BytesIO()
    img.save(b, "JPEG", quality=90)
    prompt = _prompt_for(keys, ocr_text, hints)
    schema = SCHEMA if keys is None else _schema(keys)
    body = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "cache_prompt": True,
        "response_format": (
            {"type": "json_schema", "json_schema": {"name": "card", "strict": True, "schema": schema}}
            if STRICT
            else {"type": "json_object"}
        ),
    }
    if to_cloud and cloud.selected():  # asked again: it can be switched off while the photo is prepared
        resp = _cloud_post(body)
    else:
        req = urllib.request.Request(URL + "/v1/chat/completions", json.dumps(body).encode(), _headers())
        resp = json.loads(_open(req, timeout).read())
    LAST.update(resp.get("timings") or {})
    LAST["img"] = img.size
    out = resp["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", out, re.S)
    return textclean.clean(json.loads(m.group(0))) if m else {}
