# AIML-Based Fake News Detection System

Web app that checks English news text and predicts **likely real** or
**likely fake** with a confidence percentage and the words that
influenced the result. Everyone can check by pasted text, article
link, or article file (.txt/.pdf/.docx single article; .txt/.csv
batch secondary); guests save nothing
and get stricter limits (link 5/min, file 3/min, batch 20 rows).
Accounts add saved history, higher limits (batch 100 rows), feedback
and reports. Live sources are checked automatically for text, link
and article-file checks.

Version 3.0.0 · Soham Santosh Bankar, Abhijit Rohidas Gadade,
Sarthak Dattatray Zagare, Sanket Arvind Khandagale

## Run (Windows, VS Code)

Python 3.11+ required. The trained model is included, so the app runs
offline after installing libraries once:

```
py -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
py run.py
```

Open http://127.0.0.1:5000. If PowerShell blocks activation, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and retry.
Use `py`, not `python` (Microsoft Store shortcut).

## How it works

Text is cleaned (lowercase; URLs/punctuation removed, same as
training), converted with TF-IDF (20,000 word + two-word features,
stop words kept), and classified by Logistic Regression (C=8).
Word contributions (TF-IDF × model weight) explain the result.
Short or near-50/50 input shows **Uncertain — verify live** instead
of a confident label.

**Live Web Check** searches current web coverage (trusted outlets,
fact-checks) as separate evidence for today's news. It never changes
the model verdict and needs internet.

**Person mentioned** (when a public figure is named): a small card
copied only from verified source snippets — Wikidata description and
Wikipedia intro with links, plus trusted/fact-check coverage of the
person + claim. Names come from a curated Indian/global list (common
misspellings included) and capitalised-name patterns; a pattern name
is shown only after Wikidata confirms a human (P31 = Q5). No
biography is generated: unverified names show no card. Short claims
about a person (e.g. a Sachin Tendulkar record) still route to
**Uncertain — verify live**. APIs, rate limits and fallbacks:
[DEPLOYMENT.md](DEPLOYMENT.md#external-verification-apis).

## Model and training data

Production model: Logistic Regression trained on a combined pool of
labelled historical datasets — **not** all real/fake news ever
published; no such labelled archive exists.

| Source | Coverage | Used for |
| --- | --- | --- |
| ISOT (Reuters real + flagged fake sites) | approx 2016–2017 | 30,703 train / 7,676 test |
| WELFake (compiled articles) | approx 2015–2018, exact range undocumented | pool + 2,000 held out |
| LIAR (PolitiFact statements, mapping A) | approx 2007–2016 | train+valid pool / official test held out |

Pool: 83,767 rows after cleaning, deduplication and leakage
removal (benchmark items excluded from training; see
`model/metrics.json` → `training_data`). Labels: real = 0, fake = 1.
LIAR mapping A: true/mostly-true = real, false/pants-fire/barely-true
= fake, half-true excluded.

Held-out results (never trained on):

| Benchmark | n | Accuracy |
| --- | --- | --- |
| ISOT test | 7,676 | 97.92% |
| WELFake held out | 2,000 | 95.65% |
| LIAR test (short statements) | 1,002 | 60.68% |
| FEVER dev sample (claims, eval only) | 2,000 | 51.30% |
| FakeNewsNet titles sample (eval only) | 2,000 | 52.05% |
| Hand-written probe (30 true + 30 false) | 60 | 56.67% |
| Macro balanced accuracy (excl. probe) | — | 71.36% |

Built-in examples: fake → **Likely Fake, 89.58%**;
real → **Likely Real, 97.35%**.

Additional datasets were evaluated on 12 Dec 2026 (IFND Indian
headlines, LIAR2, FEVER train, CoAID; FakeNewsNet-full and Fakeddit
rejected on licence/label grounds) with leakage-controlled retrains.
A combined IFND+LIAR2+FEVER candidate reached macro balanced
accuracy 73.78% and probe 68.33% with demo 96.85% / 96.03%, but its
gain is concentrated in same-family slices (FEVER dev, IFND
held-out) while ISOT/WELFake/LIAR2-test fall, and IFND fake data is
partly synthetically augmented with an unclear dataset licence — so
the shipped model above is kept. Full protocol and numbers:
`dataset/README.txt` and `model/metrics.json` →
`candidate_evaluation`.

ISOT citation: Ahmed, Traore & Saad (2018),
https://doi.org/10.1002/spy2.9

## Retrain (optional)

Place the dataset files listed in `dataset/README.txt`, then:

```
py train_model.py --combined
```

This rebuilds the production model and `model/metrics.json`.
`py train_model.py --quick` is an ISOT-only smoke test
(saves to `model_quick/`). Plain `py train_model.py` reruns the older
ISOT-only 4-model comparison and overwrites `model/` — avoid unless
intended.

## Tests

```
pip install -r requirements-dev.txt
py -m pytest tests -v
```

135 tests: auth/security, admin role, guest check, exact example
predictions, batch, API, Live Web Check and person verification
(all external APIs mocked), attack regressions.

## Admin panel

The four team members are the intended admins. No admin email or
password is hardcoded: set `ADMIN_EMAILS` in the server environment
to a comma-separated list of their account emails and each account
is promoted on register/login, or promote an existing account with
`FLASK_APP=run.py flask promote-admin <email>` (or
`py manage_admin.py promote <email>`; `demote` removes it). Admins
get an Admin nav link and `/admin` with registered users, site
totals and the feedback queue, plus `/api/v1/admin/users`,
`/api/v1/admin/stats` and `/api/v1/admin/feedback`. Guests are sent
to login (401 on the API) and normal users get 403; the check runs
on the server for every request.

## Limitations

- The model learns writing patterns, not facts. A well-written fake
  can fool it; an unusually written real article can be flagged.
- Training data is historical and mostly US/English; accuracy on
  today's Indian/local news is lower. Use Live Web Check for current
  stories.
- Short claims/headlines score near chance on held-out benchmarks
  (see table); that is why short/uncertain input routes to
  **Uncertain — verify live**.
- Feedback is stored, never auto-retrained; retraining is a gated
  offline step (`retrain_from_feedback.py`).

## Layout

`run.py` entry point · `app/` Flask package · `model/` trained model
+ metrics · `templates/`, `static/` UI · `tests/` pytest suite ·
`train_model.py` training · `dataset/README.txt` data sources.
Security: [SECURITY.md](SECURITY.md). Deployment:
[DEPLOYMENT.md](DEPLOYMENT.md). License: MIT.
