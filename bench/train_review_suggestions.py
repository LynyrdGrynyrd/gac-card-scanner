"""Fit the review-only models using disjoint, fictional card families from card_factory.

From the scanner root run .venv/bin/python bench/train_review_suggestions.py.
This prints aggregate validation results and the Python constants. Nothing is
written. Use --test to score the frozen app on the separate synthetic test split.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import email_evidence, parser, review_suggestions as review
from bench.card_factory import iter_cards

SEED = 2027
TRAIN = 2400
EVAL = 800


def _cases(count, split):
    for card in iter_cards(count=count, seed=SEED, split=split):
        lines = card["lines"]
        text = "\n".join(line["text"] for line in lines)
        f = parser.parse(text, lines)
        email_evidence.apply(f, lines, [], text)
        truth = card["expected"]
        targets = dict(
            emails={s.casefold() for s in truth["emails"]}, company={review._key(s) for s in truth["company"]}
        )
        yield f, lines, targets


def _fit(rows):
    """Logistic regression with L2 regularization and unpenalized intercept."""
    x = np.asarray([[1, *c] for c, _ in rows], dtype=float)
    y = np.array([match for _, match in rows], dtype=float)
    if not (0 < sum(y) < len(rows)):
        raise ValueError("Both positive and negative examples required")
    penalty = np.eye(x.shape[1]) * 8
    penalty[0, 0] = 0
    w = np.zeros(x.shape[1])
    for _ in range(40):
        p = 1 / (1 + np.exp(-x @ w))
        g = x.T @ (p - y) + penalty @ w
        h = x.T @ ((p * (1 - p))[:, None] * x) + penalty
        step = np.linalg.solve(h, g)
        w -= step
        if np.max(np.abs(step)) < 1e-8:
            return tuple(float(v) for v in w.round(6))
    raise ValueError("Fit did not converge")


def train():
    email, company = [], []
    for f, lines, targets in _cases(TRAIN, "train"):
        for c in review._emails(f, lines):
            email.append((c.features, c.value.casefold() in targets["emails"]))
        for c in review._companies(f, lines):
            company.append((c.features, review._key(c.value) in targets["company"]))
    return _fit(email), _fit(company)


def evaluate(split, count=EVAL):
    """No acceptance simulation. Count wrong proposals, even for previously wrong fields."""
    report = dict(emails=Counter(), company=Counter())
    for f, lines, targets in _cases(count, split):
        suggestions = review.suggest(f, lines)
        for k, d in report.items():
            truth = targets[k]
            key = str.casefold if k == "emails" else review._key
            current = (
                {key(v) for v in f["emails"]} if k == "emails" else ({key(f["company"])} if f["company"] else set())
            )
            choices = [s for s in suggestions if s["field"] == k]
            d.update(
                cards=1,
                prior_exact=current == truth,
                offered=bool(choices),
                offers_on_correct=bool(choices) and current == truth,
                targets=len(truth),
                missing_before=len(truth - current),
                absent=not truth,
            )
            for s in choices:
                right = key(s["value"]) in truth - current
                d.update(
                    proposed=1,
                    useful=right,
                    wrong=not right,
                    offered_on_absent=not truth,
                    adjacent_useful=right and s["source"] == "adjacent",
                )
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--test", action="store_true", help="Score shipped weights once on fresh templates, without refitting"
    )
    args = p.parse_args()
    if args.test:
        print(json.dumps(evaluate("test"), indent=2))
        return
    # Only in this offline process. The application never trains itself.
    w = review._review_weights
    w.EMAIL, w.COMPANY = train()
    print(json.dumps(evaluate("validation"), indent=2))
    print(f"EMAIL = {w.EMAIL}\nCOMPANY = {w.COMPANY}")


if __name__ == "__main__":
    main()
