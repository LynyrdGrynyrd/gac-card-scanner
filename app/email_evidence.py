"""Compare readings of mailboxes and their independently printed websites."""

from difflib import SequenceMatcher
import re

from rapidfuzz.distance import Levenshtein

from .parser import EMAIL, SOCIAL, URL_ANY, clean_email
from .postfix import _dom, _public_mail, _spells

DOMAIN_LINE = re.compile(r"(?:web(?:site)?\s*:\s*)?(?:https?://)?(?:www\.)?([\w-]+(?:\.[\w-]+)+)/?", re.I)
HANDLE = re.compile(r"(?:(?:twitter|instagram|ig|x)\s*:\s*)?@[\w.-]+", re.I)


def _addresses(text):
    return {clean_email(m.group().casefold().strip(".")) for m in EMAIL.finditer(text)}


def email_line(readings):
    """A handle on its own is no evidence. A second reading with a local part still counts."""
    for text in readings:
        text = text.strip()
        if "@" in text and not HANDLE.fullmatch(text):
            return True
    return False


def _similar(a, b):
    return SequenceMatcher(None, a.casefold(), b.casefold(), autojunk=False).ratio()


def _printed_sites(lines):
    """A whole URL with a printed www or scheme. Undo transferred spaces only if a reader saw it intact."""
    for line in lines:
        text = line.get("text", "").strip().lower()
        url = re.sub(r"\s+", "", text)
        if (
            len(url) <= 255
            and URL_ANY.fullmatch(url)
            and not SOCIAL.search(url)
            and any(url == t.strip().lower() for t in line.get("readings", ()))
        ):
            yield url.rstrip("/"), text.rstrip("/")


def _possible_login(fields, site, lines):
    """A bare, uncorroborated 'firstname.string.tld' can be an email with its @ lost."""
    first, last = (fields.get(k) or "" for k in ("first_name", "last_name"))
    labels = site.split(".")
    if (
        fields.get("emails")
        or not last
        or len(first) < 4
        or len(labels) != 3
        or "/" in site
        or len(labels[1]) < len(last) + 3
        or Levenshtein.distance(first.casefold(), labels[0], score_cutoff=1) > 1
    ):
        return False
    matches = [line for line in lines if line.get("text", "").strip().lower() == site and "second" in line]
    return bool(matches) and not any(site in t.lower() for line in matches for t in line["second"])


def _lost_host_dot(company, domains, lines):
    """Both reads of a standalone www line can lose the last dot. Require the printed
    mailbox twice, an unambiguous company match and all www lines to agree."""
    if len(domains) != 1:
        return
    host = next(iter(domains))
    if not re.fullmatch(r"[a-z0-9-]{4,}\.[a-z]{2,}", host) or _public_mail(host) or not _spells(company, host):
        return
    compact = "www." + host.replace(".", "")
    website = email = False
    for line in lines:
        readings = line.get("readings") or [line.get("text", ""), *(line.get("second") or [])]
        row = [s.strip().casefold() for s in readings]
        if any(s.startswith("www.") and s != compact for s in row):
            return
        website |= row.count(compact) >= 2
        email |= sum(s.endswith("@" + host) for s in row) >= 2
    if website and email:
        return "www." + host


def restore_website(fields, full, cropped):
    """An email missing its @ can take the website slot. A space in a URL can leave only its tail.
    Never infer a site from just an email or change a different, independently printed URL."""
    lines = [*(full or []), *(cropped or [])]
    old = fields.get("website") or ""
    company = fields.get("company")
    domains = {e.rsplit("@", 1)[-1] for e in fields.get("emails") or []}
    if _possible_login(fields, old, lines):
        fields.setdefault("confidence", {})["website"] = 0.45
    # A reader saw "www company.org" and the company and email both back company.org.
    if (
        old.startswith("www")
        and old[3:] in domains
        and _spells(company, old[3:])
        and any(t.strip().lower() == "www " + old[3:] for line in lines for t in line.get("readings", ()))
    ):
        fields["website"] = "www." + old[3:]
        fields.setdefault("confidence", {})["website"] = 0.45
        return
    printed = list(_printed_sites(lines))
    sites = {url for url, _ in printed}
    if not old and not sites and (repaired := _lost_host_dot(company, domains, lines)):
        fields["website"] = repaired
        fields.setdefault("confidence", {})["website"] = 0.45
        return
    if len(sites) != 1:
        return
    url = sites.pop()
    domain = _dom(url)
    if old == url or domain not in domains and not _spells(company, domain):
        return
    if old:
        # A different printed URL is still a choice for a person. Only displace a truncated
        # tail from this line, or a reading of the email that the other reader gave an @.
        matches = [line for line in lines if line.get("text", "").strip().lower() == old]
        tail = not matches and any(text.endswith(" " + old) for _, text in printed)
        mailbox = (
            old.endswith(domain)
            and len(old) >= len(domain) + 3
            and any("@" in t for line in matches for t in line.get("readings", ()))
        )
        if not (tail or mailbox):
            return
    fields["website"] = url
    fields.setdefault("confidence", {})["website"] = 0.45


def _repair_guess(fields, groups, domains):
    """The parser can guess @ inside a surname when the actual @ is obscured. Require a complete
    printed first.last, independent company and website agreement, and a close domain on the same line."""
    existing = fields.get("emails") or []
    if len(existing) != 1 or (fields.get("confidence", {}).get("emails") or 0) >= 0.6:
        return
    first, last = ((fields.get(k) or "").casefold() for k in ("first_name", "last_name"))
    login = first + "." + last
    old, _, tail = existing[0].partition("@")
    if len(login) > 64 or not re.fullmatch(r"[a-z]{2,}\.[a-z]{3,}", login) or not login.startswith(old + "a"):
        return
    trial = old + "a" + tail
    group = next((g for g in groups if any(trial == read.lower() for read in g["reads"])), None)
    if not group or not trial.startswith(login) or any(_addresses(read) for g in groups for read in g["reads"]):
        return
    rest = trial[len(login) :]
    if not re.fullmatch(r"[a-z0-9-]{5,}\.[a-z]{2,}", rest):
        return
    # A second reader that saw the same name followed by @ backs the boundary even when it missed dots.
    seen_at = any(t.lower().replace(" ", "").startswith(first + last + "@") for t in group["reads"])
    candidates = set()
    for domain in domains:
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9-]*[a-z0-9]\.[a-z]{2,}", domain)
            or _public_mail(domain)
            or not _spells(fields.get("company"), domain)
            or not domain.endswith("." + rest.split(".")[-1])
        ):
            continue
        if rest[0] in "aegos" and Levenshtein.distance(rest[1:], domain, score_cutoff=1) <= 1:
            candidates.add(domain)
        if seen_at and len(domain.split(".")[0]) >= 8 and Levenshtein.distance(rest, domain, score_cutoff=2) <= 2:
            candidates.add(domain)
    if len(candidates) == 1:
        fields["emails"] = [login + "@" + candidates.pop()]
        mark_for_review(fields)


def _printed_name(first, last, lines):
    """Both readers saw the name on a line separate from the mailbox."""
    if not first or not last:
        return False
    printed = re.compile(r"\b" + re.escape(first) + r"\s+" + re.escape(last) + r"\b", re.I)
    return any(
        "@" not in line.get("text", "")
        and printed.search(line.get("text", ""))
        and any("@" not in t and printed.search(t) for t in line.get("second", ()))
        for line in lines
    )


def _personal_mailbox(fields, choices, lines, reads):
    """Two spellings of one login. Trust a complete reading that matches a separately printed
    name, only when both readers agree on that name. Never resolve an ambiguous separator."""
    existing = fields.get("emails") or []
    if len(existing) != 1 or len(choices) != 2 or existing[0] not in choices:
        return None
    first, last = ((fields.get(k) or "").casefold() for k in ("first_name", "last_name"))
    old = existing[0]
    other = next(iter(choices - {old}))
    login, domain = other.split("@")
    if (
        not first
        or not last
        or login != first + "." + last
        or not old.endswith("@" + domain)
        or not re.fullmatch(r"[a-z]+\.[a-z]+", old.split("@")[0])
        or Levenshtein.distance(old, other, score_cutoff=1) != 1
        or sum(old in t.casefold() for t in reads) > 1
        or not any(other == t.strip().casefold() for t in reads)
    ):
        return None
    if _printed_name(first, last, lines):
        return other


def _restore_dot(fields, lines, domains):
    """A reader and the pixels support a dot. Require the exact name and host on separate lines too."""
    addresses = fields.get("emails") or []
    if len(addresses) != 1 or not any(l.get("email_dot") for l in lines):
        return
    first, last = ((fields.get(k) or "").casefold() for k in ("first_name", "last_name"))
    login, _, host = addresses[0].partition("@")
    if login != first + last or host not in domains or not _printed_name(first, last, lines):
        return
    dotted = f"{first}.{last}@{host}"
    if not any(l.get("email_dot") == len(first) and l["readings"][0].casefold() == addresses[0] for l in lines):
        return
    for line in lines:
        for reading in line.get("readings", ()):
            value = reading.casefold().strip()
            if EMAIL.fullmatch(value) and value not in (addresses[0], dotted):
                return
    fields["emails"] = [dotted]


def _boundary_addresses(reads):
    # One reader saw @ and its neighbors. Use the other reader's punctuation
    # only when both sides align, including a whole domain with a printed dot.
    candidates = set()
    for read in reads:
        if read.count("@") != 1:
            continue
        left, right = read.casefold().split("@")
        left = re.sub(r"[^a-z0-9]", "", left)
        right = re.sub(r"[^a-z0-9]", "", right)
        if len(left) < 3 or len(right) < 5:
            continue
        for other in reads:
            raw = other.strip().casefold()
            if "@" in raw or not re.fullmatch(r"[a-z0-9._+'-]+", raw):
                continue
            for pos in range(3, len(raw) - 4):
                local, domain = raw[:pos], raw[pos + 1 :]
                if re.sub(r"[^a-z0-9]", "", local) != left or not re.fullmatch(
                    r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", domain
                ):
                    continue
                if raw[pos] not in "aegos" or _similar(right, domain.replace(".", "")) < 0.80:
                    continue
                if not local.endswith(".") and EMAIL.fullmatch(local + "@" + domain):
                    candidates.add(local + "@" + domain)
    return candidates


def _groups(full, cropped):
    # Only full-frame coordinates refer to the original upload.
    groups = [{"reads": line["readings"][:], "box": line.get("box")} for line in full if line.get("readings")]
    originals = groups[:]
    used = set()
    for line in cropped:
        if not (reads := line.get("readings")):
            continue
        matches = [
            i
            for i, group in enumerate(originals)
            if i not in used and max(_similar(a, b) for a in reads for b in group["reads"]) >= 0.92
        ]
        if len(matches) == 1:
            i = matches[0]
            originals[i]["reads"].extend(reads)
            used.add(i)
        else:
            groups.append({"reads": reads[:], "box": None})
    return groups


def apply(fields, full, cropped, text):
    domains = {m.group(1).casefold() for line in text.splitlines() if (m := DOMAIN_LINE.fullmatch(line.strip()))}
    lines = [*(full or []), *(cropped or [])]
    sites = {_dom(site) for site, _ in _printed_sites(lines)}
    domains.update(sites)
    evidence = []
    groups = _groups(full or [], cropped or [])
    if "@" not in text and fields.get("emails"):
        # The parser may have filled the site from a code. Only independently printed
        # domains count when repairing the location of an obscured @.
        domain = _dom(fields.get("website"))
        if domain and any(domain == t.strip().lower() for g in groups for t in g["reads"]):
            domains.add(domain)
        _repair_guess(fields, groups, domains)
    for group in groups:
        reads = group["reads"]
        sets = [_addresses(t) for t in reads]
        choices = set.union(*sets)
        if not choices and not email_line(reads):
            continue
        if choices and all(values == choices for values in sets):
            continue
        # Spacing around a printed dot is immaterial if the full address is already in the form.
        compact = {re.sub(r"\s*\.\s*", ".", t.strip().casefold()) for t in reads}
        if (
            len(compact) == 1
            and compact.intersection(fields.get("emails") or [])
            and sum(t.strip().casefold() in compact for t in reads) >= 2
        ):
            continue
        if not choices and not fields.get("emails"):
            inferred = _boundary_addresses(reads)
            if len(inferred) == 1:
                fields["emails"] = sorted(inferred)
            elif inferred and len({s.replace(".", "") for s in inferred}) == 1:
                # Whitespace in the secondary transcription corroborates a printed local-part separator.
                with_dot = [
                    s
                    for s in inferred
                    if "." in s.split("@")[0]
                    and any(
                        re.sub(r"\s+", ".", t.casefold().split("@")[0].strip()) == s.split("@")[0]
                        for t in reads
                        if "@" in t
                    )
                ]
                if len(with_dot) == 1:
                    fields["emails"] = with_dot
        supported = []
        for addr in choices:
            local, domain = addr.rsplit("@", 1)
            others = [
                re.sub(r"\s+", "", t).casefold() for t, values in zip(reads, sets, strict=True) if addr not in values
            ]
            boundary = any(re.fullmatch(re.escape(local) + r"[^@\s]?" + re.escape(domain), t) for t in others)
            if domain in domains and (sum(addr in values for values in sets) >= 2 or boundary):
                supported.append(addr)
        personal = _personal_mailbox(fields, choices, lines, reads)
        if personal:
            supported = [personal]
        if len(supported) == 1 and supported[0] not in (fields.get("emails") or []):
            addr = supported[0]
            existing = fields.get("emails") or []
            # A card can carry both a personal and an office mailbox. Add an address
            # only if every address we would retain is printed on a separate line.
            elsewhere = {
                email for other in groups if other is not group for read in other["reads"] for email in _addresses(read)
            }
            if not existing or (not choices.intersection(existing) and all(e in elsewhere for e in existing)):
                fields["emails"] = [*existing, addr]
            elif len(existing) == 1 and existing[0] not in elsewhere:
                # Transferring spaces between readers can turn alexsmith@ into just smith@.
                # A split inside a surname can leave as little as a single letter.
                login = addr.split("@")[0]
                first, last = ((fields.get(k) or "").casefold() for k in ("first_name", "last_name"))
                initial = (
                    login == first[:1] + last
                    and len(last) >= 3
                    and len(addr) - len(existing[0]) >= 2  # "E smith@" could be a label.
                    and _printed_name(first, last, lines)
                )
                transferred = [l.get("text", "") for l in lines if addr in l.get("readings", ())]
                split = (
                    first
                    and last
                    and (login == first + last or initial)
                    and sum(t.strip().casefold() == addr for t in reads) >= 2
                    and any(
                        t.strip().casefold().endswith(" " + existing[0]) and t.replace(" ", "").casefold() == addr
                        for t in reads + transferred
                    )
                )
                if (
                    personal
                    or split
                    or (fields.get("confidence", {}).get("emails") or 0) < 0.6
                    and _similar(existing[0], addr) >= 0.72
                ):
                    fields["emails"] = [addr]
        evidence.append({"readings": list(dict.fromkeys(reads)), "box": group["box"]})
    if evidence:
        _restore_dot(fields, lines, domains)
        fields["email_evidence"] = evidence
        mark_for_review(fields)


def mark_for_review(fields):
    confidence = fields.setdefault("confidence", {})
    confidence["emails"] = min(confidence.get("emails") or 0.5, 0.5)
    if "emails" not in fields.setdefault("needs_review", []):
        fields["needs_review"].append("emails")
    values = [v for v in confidence.values() if isinstance(v, (int, float))]
    fields["overall_confidence"] = round(min(sum(values) / len(values), min(values) + 0.25), 2)
