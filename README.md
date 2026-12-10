# AIML-Based Fake News Detection System

A web application that checks a piece of news text and predicts whether
it is **likely real** or **likely fake**, with a confidence percentage
and the words that influenced the result.

**Version 3.0.0**

## Team

- Soham Santosh Bankar
- Abhijit Rohidas Gadade
- Sarthak Dattatray Zagare
- Sanket Arvind Khandagale

![Home page](docs/screenshot.png)

## Quick start (Windows, VS Code)

Open the project folder in VS Code
(**File → Open Folder**), then open the terminal
(**Terminal → New Terminal**) and run these four commands one by one:

```
py -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
py run.py
```

Then open **http://127.0.0.1:5000** in your browser and create an
account. That is it — the database and tables are created
automatically, there is no setup and no default password.
`pip install` needs internet **once**; after that the app runs fully
offline (only the optional article-URL check and live web check
need internet).

**Troubleshooting**

- *"Python was not found"* — that is the Microsoft Store shortcut, not
  real Python. Use the `py` commands above exactly as written.
- *Execution-policy error on Activate.ps1* — run this once, then retry
  the Activate line:
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
- *"Port 5000 is already in use"* — another program is using the port.
  Close it, or start on a different port:
  `$env:PORT=5001; py run.py` and open http://127.0.0.1:5001
- *pip install is slow/fails* — check your internet connection and run
  the same command again; it resumes from cache.
- *Forgot your password* — there is no email reset in this version;
  create a new account with a different email (see SECURITY.md).

---

## Features

- **Accounts + security** — register/login with hashed passwords
  (scrypt), brute-force lockout, CSRF tokens, security headers/CSP,
  rate limiting, per-user private history. See [SECURITY.md](SECURITY.md).
- **News analyzer** — paste text, fetch a public article URL, or run a
  **batch check** on a .txt/.csv file (up to 100 items, CSV download);
  get a Likely Real / Likely Fake verdict with confidence and bars.
- **Writing-style signals** — sentence length, capital-letter ratio,
  exclamation/question counts and unique-word ratio, clearly labelled
  as information only (not used by the model).
- **Live web check** — after a prediction, search the live web for
  coverage of the story: matching sources are labelled Trusted /
  Fact-check / Other, with a careful evidence summary. It is separate
  evidence and never changes the model verdict; needs internet and
  fails gracefully offline. No API key required.
- **Explainable result** — top words pushing towards fake/real
  (TF-IDF value × model weight) and the submitted text with those words
  highlighted.
- **History & statistics** — every check is saved in a local SQLite
  database (`instance/history.db`); the home page shows recent checks,
  totals and average confidence.
- **Feedback loop** — users can mark a prediction correct/incorrect.
  Feedback is stored for analysis (the model is *not* retrained
  automatically; retraining stays a deliberate offline step).
- **Downloadable report** — one click downloads a plain-text analysis
  report for any check.
- **Model dashboard** — accuracy, precision, recall, F1, confusion
  matrix and the 4-model comparison, all read from `model/metrics.json`.
- **Versioned JSON API** — `/api/v1/...` (health, predict, predict-url,
  live-check, batch, history, stats, feedback, report), legacy
  `/api/...` aliases,
  and a docs page at `/api/docs`.
- **Platform features** — environment-variable config (`.env.example`),
  logging to console + `logs/app.log`, input limits, JSON error
  responses, Dockerfile, GitHub Actions CI, and 39 automated tests.
- **Offline-first** — no CDN, fonts or build tools. Only the optional
  URL-fetch and live web check features need internet, and both fail
  with a friendly message.

---

## How to run in VS Code (Windows)

You need **Python 3.11 or newer** installed (tested up to Python 3.14).
On Windows the `py` launcher is the safest way to call Python. The trained model is already included in the `model/`
folder, so the app runs **offline** — no dataset download is needed.

1. Unzip this project and open the folder in VS Code
   (**File → Open Folder** → select `AIML-Based-Fake-News-Detection-System`).
2. Open the VS Code terminal (**Terminal → New Terminal**) and create a
   virtual environment:

   ```
   py -m venv venv
   ```

3. Activate it:

   ```
   .\venv\Scripts\Activate.ps1
   ```

   After this, your terminal line should start with `(venv)`.
   If PowerShell shows an execution-policy error, run this once and retry:

   ```
   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
   ```

4. Install the required libraries:

   ```
   pip install -r requirements.txt
   ```

5. Run the app:

   ```
   py run.py
   ```

   (Or press **F5** in VS Code — a launch configuration is already set up.)

6. Open this address in your browser:

   ```
   http://127.0.0.1:5000
   ```

7. **Create an account** (or log in), then click **Try a Fake Example**
   or **Try a Real Example** and **Check News**. You can also paste any
   English news paragraph, fetch an article URL, or upload a batch file.

To stop the server, press `Ctrl + C` in the terminal.

> **Important:** always activate the venv (`.\venv\Scripts\Activate.ps1`)
> before running the app, otherwise Python will not find Flask/scikit-learn.
>
> **"Python was not found" error?** That is the Microsoft Store shortcut,
> not real Python. Use the `py` commands above instead of `python`, or
> disable the shortcut in Settings → Apps → Advanced app settings →
> App execution aliases.

---

## Architecture

```mermaid
flowchart LR
    U[User in browser] -->|login, paste text / URL / batch file| F[Flask app package: blueprints + services]
    F -->|clean text| T[TF-IDF vectorizer]
    T --> M[Logistic Regression model]
    M -->|probabilities + word weights| F
    F -->|save check + feedback| DB[(SQLite instance/history.db)]
    F -->|verdict, explanation, history| U
    TR[train_model.py] -->|trains and saves| M
    TR -->|metrics| MJ[model/metrics.json]
    MJ --> F
```

The web app and the training pipeline are separate on purpose: training
is slow and offline, prediction must stay fast in normal use.

## API endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/v1/health` (public) | Status, model loaded, app version |
| POST | `/api/v1/predict` | `{"text": "..."}` → verdict, probabilities, explanation |
| POST | `/api/v1/predict-url` | `{"url": "..."}` → fetch article text, then predict |
| POST | `/api/v1/live-check` | `{"text": "...", "check_id": 1}` → live web evidence: sources, trusted outlets, fact-checks, summary (needs internet) |
| GET | `/api/v1/history` | Latest 20 saved checks |
| GET | `/api/v1/stats` | Totals, fake/real counts, average confidence, feedback accuracy |
| POST | `/api/v1/feedback` | `{"id": 1, "correct": true}` → save user feedback |
| GET | `/api/v1/report/<id>` | Download plain-text analysis report |
| POST | `/api/v1/report` | `{"id": 1}` → same downloadable report |
| POST | `/api/v1/batch` | .txt/.csv upload or `{"texts": [...]}` → results; `?format=csv` downloads CSV |
| GET | `/api/docs` | Human-readable API documentation page |
| GET | `/api/v1/csrf-token` | CSRF token for API clients (`X-CSRFToken` header) |

All endpoints except health require login (401 JSON for guests), and
every state-changing POST needs the CSRF token. The old `/api/...`
paths still work as aliases.

All API errors return JSON like `{"error": "..."}` with a proper HTTP
status code (400 for bad input, 404 for unknown id, 503 if the model
failed to load).

## Configuration

Copy `.env.example` to `.env` if you want to change settings
(host, port, debug, secret key, database path, max text length).
The app works with no `.env` file at all — defaults are in `app/config.py`.
Debug mode is **off** by default; set `FLASK_DEBUG=1` while developing.

## Docker (optional)

```
docker build -t fake-news-detection .
docker run -p 5000:5000 -e SECRET_KEY=<a-long-random-value> fake-news-detection
```

Then open http://127.0.0.1:5000. The image runs as a non-root user
under gunicorn with production configuration; `SECRET_KEY` is required.

## Production deployment

Configuration comes from environment
variables (see `.env.example`), debug is off by default, and `run.py`
exposes the WSGI `app` object for a production server:

```
pip install gunicorn
FLASK_ENV=production SECRET_KEY=<a-long-random-value> gunicorn run:app --bind 0.0.0.0:5000
```

Put it behind HTTPS (reverse proxy such as Nginx/Caddy) so session
cookies travel encrypted; production config then marks cookies Secure.
gunicorn is intentionally not in `requirements.txt` because local
development runs `py run.py` and gunicorn does not support Windows.

GitHub Actions CI (`.github/workflows/ci.yml`) installs the
requirements and runs the full test suite on every push.

---

## How prediction works

1. **Cleaning** — the pasted text is converted to lowercase and URLs,
   punctuation and extra spaces are removed. This is the same cleaning
   that was used during training, which is important.
2. **TF-IDF** — a computer cannot read text directly, so the cleaned text
   is converted into numbers. We use TF-IDF with 20,000 features
   (single words + two-word phrases like "breaking news"). A word gets a
   high score if it appears often in this article but rarely in other
   articles, so distinctive words count more than common words.
3. **Classification** — the trained Logistic Regression model takes these
   numbers and gives two probabilities: P(real) and P(fake). The bigger
   one becomes the verdict, and its value is shown as the confidence.
4. **Explanation** — for the "Why this result?" section, each word's
   contribution is calculated as `TF-IDF value × model weight`. Words with
   positive weight push towards *fake*, negative weight pushes towards
   *real*. This is a real calculation from the model, not a fixed list.

There is also a JSON API for testing:

```
POST http://127.0.0.1:5000/api/v1/predict
Body: {"text": "paste news text here"}
```

---

## Dataset

We used the **ISOT Fake News Dataset** — a labelled collection of real and
fake news articles:

- Kaggle: https://www.kaggle.com/datasets/clmentbisaillon/fake-and-real-news-dataset
- The dataset contains `Fake.csv` (fake articles) and `True.csv` (real
  articles), each with title, text, subject and date columns.
- Downloaded: 44,267 articles. After cleaning and removing empty/duplicate
  articles: **38,379 articles**.
- Split: **30,703 training** (16,740 real / 13,963 fake) and
  **7,676 test** (4,185 real / 3,491 fake), using a stratified 80/20 split
  with `random_state=42` so the result is reproducible.
- Labels: real = 0, fake = 1.

Citation: Ahmed, H., Traore, I., & Saad, S. (2018). *Detecting opinion spams
and fake news using text classification.* Security and Privacy, 1(1), e9.
https://doi.org/10.1002/spy2.9

The dataset files (~116 MB) are not included in this repository. See
`dataset/README.txt` for how to get them if you want to retrain.

---

## Results

Four classifiers were trained on the same TF-IDF features. The best model
was selected by **mean 5-fold cross-validation F1 score on the training
data only** (the test set was not used for selection, only for final
evaluation). Precision, recall and F1 treat *fake* as the positive class.

| Model | Accuracy | Precision | Recall | F1 | Mean CV F1 |
| --- | --- | --- | --- | --- | --- |
| **Logistic Regression** | **0.9840** | **0.9930** | **0.9716** | **0.9822** | **0.9829** |
| Random Forest | 0.9802 | 0.9912 | 0.9651 | 0.9779 | 0.9774 |
| Gradient Boosting | 0.9655 | 0.9792 | 0.9441 | 0.9614 | 0.9635 |
| Decision Tree | 0.9437 | 0.9401 | 0.9358 | 0.9380 | 0.9353 |

Logistic Regression won, so it is the model saved in `model/` and used by
the web app. Its confusion matrix on the 7,676 test articles is
`[[4161, 24], [99, 3392]]` — only 123 mistakes. There are more false
negatives (99 fake articles missed) than false positives (24 real articles
flagged), which means the model is slightly more likely to miss a fake
article than to wrongly accuse a real one.

### Built-in examples (checked against the production model)

- Fake example (button in the app) → **Likely Fake, about 76.7%**
- Real example (button in the app) → **Likely Real, about 81.4%**

---

## Retraining the model (optional)

The app already contains a trained model. Retrain only if you want to
reproduce the training yourself:

```
py train_model.py --quick
```

Quick mode trains Logistic Regression on a small subset (2,000 articles)
in a few seconds and saves to `model_quick/`, so the production model in
`model/` is not overwritten. Good for checking that training works.

```
py train_model.py
```

Full mode downloads the dataset automatically (or uses
`dataset/Fake.csv` + `dataset/True.csv` if you placed them there), trains
all four classifiers with 5-fold cross-validation, prints the comparison
table, and saves the best model into `model/`. On typical hardware this
takes a long time (the cross-validation of Random Forest and Gradient
Boosting is slow), so schedule it accordingly.

---

## Running the tests

```
pip install -r requirements-dev.txt
py -m pytest tests -v
```

39 tests cover the home page, authentication and security (lockout, CSRF, hashed passwords, headers, per-user isolation), batch analysis, API versioning, the exact built-in example predictions
(fake 76.7%, real 81.44%), input validation, health/stats/history,
feedback saving, report download, URL validation/extraction and
live web check parsing/classification (network mocked, so tests
need no internet). Each test uses
its own temporary SQLite database.

---

## Project structure

```
AIML-Based-Fake-News-Detection-System/
├── run.py                  Entry point (py run.py)
├── train_model.py          Training pipeline (dataset -> model)
├── requirements.txt        Runtime library versions
├── requirements-dev.txt    Test dependencies
├── pytest.ini              Test configuration
├── LICENSE                 MIT license
├── Dockerfile              Container image (optional)
├── SECURITY.md             Security design + deployment checklist
├── .env.example            Example configuration
├── .github/workflows/ci.yml  GitHub Actions: install + test + pip-audit
├── README.md               This file
├── app/                    Application package (factory pattern)
│   ├── __init__.py         create_app() factory
│   ├── config.py           Dev/Prod/Testing config classes
│   ├── constants.py        Built-in examples, version
│   ├── security.py         CSRF, headers, rate limiting, session guard
│   ├── blueprints/         pages.py (web pages + auth), api.py (JSON API)
│   ├── services/           prediction, history, auth, batch, url_extract, live_check
│   └── ml/model_loader.py  Loads model + vectorizer + metrics once
├── model/
│   ├── model.joblib            Trained Logistic Regression model
│   ├── tfidf_vectorizer.joblib Fitted TF-IDF vectorizer
│   └── metrics.json            Results of all 4 models
├── templates/              index, login, register, change password, API docs
├── static/                 style.css + script.js (no external CDN)
├── instance/               SQLite history.db (created at runtime)
├── logs/                   app.log + security.log (created at runtime)
├── dataset/README.txt      Where to put Fake.csv / True.csv
├── tests/test_app.py       39 pytest tests
├── docs/
│   └── screenshot.png      Home page screenshot
└── .vscode/                F5 launch + venv interpreter settings
```

---

## Security

Accounts with scrypt-hashed passwords, brute-force lockout (5 fails →
15 minutes), CSRF tokens on every form/API POST, strict
Content-Security-Policy and other security headers, HttpOnly +
SameSite session cookies with 30-minute idle timeout, per-IP rate
limiting, parameterized SQL, an SSRF guard on URL fetching, per-user
history isolation, security event logging, and `pip-audit` in CI.
Full threat → control table and deployment checklist:
[SECURITY.md](SECURITY.md).

## Limitations

- The model learns **writing patterns** from the training data; it does not
  verify facts. A well-written fake article can fool it, and an unusually
  written real article can be flagged.
- The ISOT articles are mostly from 2016–2017 and largely US politics, so
  accuracy on today's Indian/local news will be lower than 98.4%.
- Very short text (only a headline) gives less reliable results than a
  full paragraph.
- Future scope: train on recent data, try transformer models (like BERT)
  for comparison, and deepen source cross-checking beyond the
  current live web evidence panel.
