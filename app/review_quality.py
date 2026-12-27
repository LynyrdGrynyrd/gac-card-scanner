"""Aggregate recorded review work. No photo reads, contact values or individual timings in the response."""

import json
from itertools import groupby
from math import ceil
from statistics import median

# Only these fields contribute to edits, matching the accuracy tool. Count both halves of a name once.
FIELDS = ("name", "company", "title", "department", "emails", "phones", "website", "address")


def _detail(raw):
    # Older individual approvals have a history row with no detail. An unreadable row is different.
    try:
        value = {} if raw is None else json.loads(raw)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) and not value.get("redacted") else None


def summary(conn, batch, archived):
    """One query for a consistent snapshot. Start from the cards that still exist. History can outlive a card."""
    where = "coalesce(m.archived,0)=?"
    args = [int(archived)]
    if batch == "__none__":
        where += " AND m.batch IS NULL"
    elif batch:
        where += " AND m.batch=?"
        args.append(batch)
    rows = conn.execute(
        f"""SELECT c.id, c.status, h.action, h.detail
            FROM cards c LEFT JOIN card_meta m ON m.card_id=c.id
            LEFT JOIN card_history h ON c.status='approved' AND h.card_id=c.id AND
                (h.action='edited' OR (h.action='decision' AND h.to_status='approved'))
            WHERE {where} ORDER BY c.id, h.id""",
        args,
    )
    totals = dict.fromkeys(("pending", "approved", "rejected", "individual", "bulk", "bulk_checked", "edited"), 0)
    fields = dict.fromkeys(FIELDS, 0)
    times = []
    for (_, status), history in groupby(rows, lambda row: (row[0], row[1])):
        if status not in ("pending", "approved", "rejected"):
            continue
        totals[status] += 1
        if status != "approved":
            continue
        edited = set()
        decision = None
        for _, _, action, raw in history:
            if action == "decision":
                decision = _detail(raw)  # Latest approval only, even if a card was reopened.
            elif action == "edited":
                for key, change in (_detail(raw) or {}).items():
                    field = "name" if key in ("first_name", "last_name") else key
                    if field in fields and isinstance(change, dict) and "from" in change and "to" in change:
                        edited.add(field)
        if edited:
            totals["edited"] += 1
            for key in edited:
                fields[key] += 1
        if decision is None:
            continue
        if decision.get("bulk"):
            totals["bulk"] += 1
            totals["bulk_checked"] += bool(decision.get("check"))
            continue
        totals["individual"] += 1
        ms = decision.get("review_ms")
        if type(ms) is int and 0 < ms <= 86_400_000:
            times.append(ms)
    times.sort()
    return totals | {
        "fields": fields,
        "timed": len(times),
        "median_ms": median(times) if times else None,
        "p95_ms": times[ceil(len(times) * 0.95) - 1] if times else None,
    }
