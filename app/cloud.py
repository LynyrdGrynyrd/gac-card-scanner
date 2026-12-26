"""Optional cloud reading source (AICLOUD, 2026-11-20). OFF by default: nothing leaves this computer unless an admin
switches "Where cards are read" to "Cloud service", ticks the consent box and enters an API key (Admin -> Settings -> AI check).

Everything about the key and the on/off rule is in this file, so it can be reviewed in one place:
- the key lives ONLY in <data>/cloud/api-key (owner read/write only), never in the settings table, an API answer, a log line,
  the audit log or an error text; the only thing that ever leaves this module about it is whether there is one (key_state());
- active() is the one question "may a card go to the cloud?": setting says cloud AND not demo mode AND a key is set AND the
  address is https (http only for 127.0.0.1, so tests can use a stand-in server);
- post() is the ONLY function that sends anything to the cloud (the card request and the save-time check both use it): it never
  follows a redirect (urllib would copy the Authorization header to the other host) and sends a 127.0.0.1 address past any proxy.
app/vlm.py asks active() before every request and builds the request; this module never builds a card request."""

import email.utils, json, os, re, socket, ssl, time, urllib.error, urllib.request
from urllib.parse import urlsplit
from . import demo, paths

DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.8-flash"
KEY_FILE = paths.data("cloud", "api-key")
ANSWER_MAX, ERROR_MAX = 1_000_000, 64_000  # bytes read of an answer (a card is about 1 KB), and of an error
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}")
BASE_RE = re.compile(r"(?i:https?)://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~:-]+)*/?")


def _settings():
    """read_source, cloud_base_url and cloud_model in ONE read, so a save in between can never give a mix of old and new."""
    from . import auth, store

    keys = ("read_source", "cloud_base_url", "cloud_model")
    if not os.path.exists(store.DB):  # a test run of the reader alone: nothing is switched on, and no database is made
        return {k: auth.DEFAULTS[k] for k in keys}
    got = dict(auth.db().execute("SELECT key, value FROM settings WHERE key IN (?,?,?)", keys).fetchall())
    return {k: got.get(k, auth.DEFAULTS[k]) for k in keys}


class CloudError(Exception):
    """A short calm message only: never the provider's text, never the key. kind: refused | redirect | limited | http |
    unreachable | format | off. wait: only for limited, the seconds the service asked for (None: it didn't say)."""

    def __init__(self, msg, kind="http", code=None, sent=True, wait=None):
        super().__init__(msg)
        self.kind, self.code, self.wait = kind, code, wait
        self.sent = sent  # False when the service can't have got the card


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None  # a 3xx becomes an HTTPError: the key is never handed to another address


# no such name, nobody there, not who it says it is: the connection ended before the card was sent
NOT_SENT = (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError)
LIMITED = (429, 503)  # "too many requests" and "busy": the service's documentation says to wait and ask again for both


def _waiting_time(header, body):
    """The seconds a service asks to wait: the Retry-After header (seconds or a date), or the "retryDelay": "34s" that
    Google's services write into the answer. None when it doesn't say."""
    try:
        h = (header or "").strip()
        if re.fullmatch(r"\d{1,9}", h):
            return float(h)
        if h:
            return max(0.0, email.utils.mktime_tz(email.utils.parsedate_tz(h)) - time.time())
    except Exception:
        pass  # not a date either
    m = re.search(rb'"retryDelay"\s*:\s*"(\d{1,9}(?:\.\d{1,9})?)s"', body)
    return float(m.group(1)) if m else None


def _error_text(e):
    try:
        return e.read(ERROR_MAX)
    except Exception:
        return b""


def post(base, path, body, key, timeout):
    """POST JSON to {base}{path} with the key; returns the parsed JSON object. Raises CloudError (calm text only)."""
    loopback = urlsplit(base).hostname == "127.0.0.1"
    opener = urllib.request.build_opener(
        _NoRedirect, *([urllib.request.ProxyHandler({})] if loopback else [])
    )  # loopback (tests) never goes to a proxy
    req = urllib.request.Request(
        base + path, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(ANSWER_MAX + 1)
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise CloudError("cloud service answered with a redirect", "redirect", e.code) from None
        if e.code in LIMITED:
            wait = _waiting_time(e.headers.get("Retry-After"), _error_text(e))
            raise CloudError("cloud service is limiting requests", "limited", e.code, wait=wait) from None
        raise CloudError(
            f"cloud service answered HTTP {e.code}", "refused" if e.code in (401, 403) else "http", e.code
        ) from None
    except TimeoutError:
        raise CloudError("cloud service timed out", "unreachable") from None
    except Exception as e:
        raise CloudError(
            "cloud service connection failed" if isinstance(e, OSError) else "cloud service answer unusable",
            "unreachable",
            sent=not isinstance(getattr(e, "reason", None), NOT_SENT),
        ) from None
    try:
        out = json.loads(raw) if len(raw) <= ANSWER_MAX else None
    except (ValueError, RecursionError):  # not JSON, or brackets in brackets without end
        raise CloudError("cloud service answer unusable", "format") from None
    if not isinstance(out, dict):
        raise CloudError("cloud service answer unusable", "format")
    return out


def safe_base(url):
    """The base URL without a trailing slash, or None when it must not be used: https only (http only for 127.0.0.1), and
    only an address that everyone reads the same way (BASE_RE): no user:password, query, fragment, // or .. in it."""
    url = (url or "").strip()
    if not BASE_RE.fullmatch(url) or ".." in url:
        return None
    try:
        u = urlsplit(url)
        if u.port == 0:  # (one above 65535 raises)
            return None
    except ValueError:
        return None
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname == "127.0.0.1"):
        return None
    return url.rstrip("/")


# ---- the key: one owner-only file
def _read_key():
    """-> (the key or "", "set" | "none" | "unreadable")"""
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            key = f.read().strip()
    except FileNotFoundError:
        return "", "none"
    except (OSError, ValueError):  # no permission, a damaged file: there IS one, and saying "no key" would hide it
        return "", "unreadable"
    return key, "set" if key else "none"


def get_key():
    return _read_key()[0]


def key_state():
    return _read_key()[1]


def set_key(key):
    """Raises OSError when the file can not be written; no api-key.tmp is left behind."""
    os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
    tmp = KEY_FILE + ".tmp"
    try:
        fd = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
        )  # created owner-only (a no-op on Windows, where the data folder is per user)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key.strip())
        os.replace(tmp, KEY_FILE)
    except BaseException:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        raise


def clear_key():
    """Only "there is no key file" is fine; any other failure raises OSError (the key would still be there)."""
    try:
        os.remove(KEY_FILE)
    except FileNotFoundError:
        pass


def put_back(key):
    """The settings that belong to a new key could not be saved: the old key again, or none at all."""
    try:
        if key:
            return set_key(key)
    except OSError as e:
        print("the old cloud key could not be put back:", type(e).__name__, flush=True)
    clear_key()  # never the new key with the old address


# ---- on / off
def selected():
    """The admin chose "Cloud service" (and this is not the public demo)."""
    return _settings()["read_source"] == "cloud" and not demo.enabled()


def config():
    """(base, model, key) when a card may be sent to the cloud right now, else None. THE off-by-default rule."""
    st = _settings()
    if st["read_source"] != "cloud" or demo.enabled():
        return None
    base, key, model = safe_base(st["cloud_base_url"]), get_key(), (st["cloud_model"] or "").strip()
    return (base, model, key) if base and key and MODEL_RE.fullmatch(model) else None


def active():
    return config() is not None


NAMES = {"generativelanguage.googleapis.com": "Google Gemini"}  # an address nobody recognises


def service():
    """Who gets the cards right now, for the pages and the history of a card; None while nothing can be sent."""
    cfg = config()
    host = cfg and urlsplit(cfg[0]).hostname
    return f"{NAMES[host]} ({host})" if host in NAMES else host


# ---- "is the key good?": ONE small text-only request when the cloud settings are saved
def check(timeout=15):
    """-> {"ok": bool, "note": str}. No image, no card data. The provider's own text is never passed on."""
    cfg = config()
    if not cfg:
        if key_state() == "unreadable":
            return {"ok": False, "note": "The saved API key can't be read. Enter it again."}
        return {"ok": False, "note": "Cloud reading is not set up yet (needs a key)."}
    base, model, key = cfg
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with the word OK."}],
        "temperature": 0,
        "max_tokens": 64,
        "reasoning_effort": "low",
    }
    try:
        out = post(base, "/chat/completions", body, key, timeout)
    except CloudError as e:
        if e.kind == "refused":
            return {"ok": False, "note": "The service refused the key."}
        if e.kind == "redirect":
            return {"ok": False, "note": "The service answered with a redirect. Check the web address."}
        if e.kind == "limited":
            return {
                "ok": False,
                "note": "The service is busy or gets too many requests from this key, so the key could not be checked.",
            }
        if e.kind == "http":
            return {
                "ok": False,
                "note": f"The service answered with an error (HTTP {e.code}). Check the web address and the model name.",
            }
        if e.kind == "format":
            return {"ok": False, "note": "The service answered, but not in the expected format."}
        return {"ok": False, "note": "Could not reach the service."}
    if not isinstance(out.get("choices"), list):
        return {"ok": False, "note": "The service answered, but not in the expected format."}
    return {"ok": True, "note": "OK: the cloud service accepted the key and the model."}
