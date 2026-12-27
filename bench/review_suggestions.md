# Email and employer suggestions

Reviewers can ask for alternatives from the original photo. The scanner ranks existing OCR readings locally. The original scan, confidence values and review flags stay untouched. An alternative changes the form only when a reviewer chooses it.

The models run in the scanner process on demand. They have no external service, lookup list of contacts or model file download. Their coefficients come from the [fictional card factory](card_factory.md).

## Reproduce the experiment

Run these commands from the repository root with the locked Python environment.

```sh
.venv/bin/python bench/train_review_suggestions.py
.venv/bin/python bench/train_review_suggestions.py --test
.venv/bin/python -m pytest -q tests/unit/test_review_suggestions.py
```

The first command fits two L2-regularized logistic regressions using NumPy, evaluates a validation split, and prints the intercepts and weights for [the Python module](../app/_review_weights.py). It leaves the checkout unchanged. The second scores only the shipped weights on the separate test split. The fixed seed is 2027. All views of a card belong together. Six template families train the models and three each go to validation and test. The splits also have distinct brand roots and surnames.

Each example runs the rule parser and email evidence check on simulated transcripts. Each model predicts whether a proposed value matches a printed label. The training labels never enter prediction. The shipping code uses a score threshold of 0.8 and additional checks. The score is uncalibrated and hidden from the reviewer.

* Email candidates must match a complete OCR reading. Features cover agreement, website domain, name, domain ending and competing readings. The selector skips lists with multiple existing addresses. It suppresses weak changes to a recognized name, shared mailbox or known domain.
* Companies can occupy one line or two overlapping, nearby lines in the same column. Features include organization terms, similarity to contact domains, whether a following line looks like a suffix, word count and relative height. A strongly supported second line can extend a partial employer even when the first fragment looked reliable.
* Each choice keeps its evidence box when available. A joined employer uses the union of its lines. The normal scan path bypasses the rankers. Fields supported by QR are skipped.

## Recorded synthetic results

Fit on 2,400 English transcripts. Count each offer against the missing printed values. A proposal on an already correct field counts against the model. No automatic change or reviewer acceptance is assumed.

| Split | Field | Printed values missing initially | Useful proposals | Wrong proposals | Useful two-line proposals |
| --- | --- | ---: | ---: | ---: | ---: |
| Validation, 800 cards | Email | 278 | 51 | 2 | — |
| Validation, 800 cards | Company | 66 | 30 | 0 | 25 |
| Test, 800 cards | Email | 311 | 54 | 4 | — |
| Test, 800 cards | Company | 49 | 22 | 0 | 14 |

One test email suggestion competed with an already correct reading. No proposals targeted a confirmed absence on these test cards. This experiment does not measure performance on camera images. Simulated errors, repeated local naming conventions and frequent brand-domain agreement make the generated task different from live captures. Evaluate again with new layouts, devices and independently labeled examples before changing the suggestion policy. Measure wrong offers, missed values and reviewer time.
