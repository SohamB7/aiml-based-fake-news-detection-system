"""Training pipeline.

Production model: `--combined` trains Logistic Regression on the combined
ISOT + WELFake + LIAR pool (see dataset/README.txt) and saves to model/.
Plain mode is the older ISOT-only 4-classifier comparison; it also writes
to model/, so do not run it unless you mean to replace production.
"""

import argparse
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from statistics import mean

import joblib
import pandas as pd
import requests
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.base import clone
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.tree import DecisionTreeClassifier

BASE_DIR = Path(__file__).resolve().parent
DATASET_DIR = BASE_DIR / "dataset"
MODEL_DIR = BASE_DIR / "model"

# ISOT mirror; its labels (Fake=0, Real=1) are flipped to ours (fake=1, real=0).
HF_BASE = (
    "https://huggingface.co/datasets/"
    "ErfanMoosaviMonazzah/fake-news-detection-dataset-English/resolve/main/"
)
HF_FILES = ["train.tsv", "validation.tsv", "test.tsv"]

KAGGLE_LINK = (
    "https://www.kaggle.com/datasets/clmentbisaillon/fake-and-real-news-dataset"
)
# 1. Text cleaning (keep this identical to app/services/prediction.py)
URL_PATTERN = re.compile(r"https?://\S+|www\.\S+")
NON_WORD_PATTERN = re.compile(r"[^a-z0-9\s]")
WHITESPACE_PATTERN = re.compile(r"\s+")


def clean_text(raw_text):
    if not isinstance(raw_text, str):
        return ""
    text = raw_text.lower()
    text = URL_PATTERN.sub(" ", text)
    text = NON_WORD_PATTERN.sub(" ", text)
    return WHITESPACE_PATTERN.sub(" ", text).strip()


def build_text(title, body):
    # Headline + body: either alone is too little signal.
    title = title if isinstance(title, str) else ""
    body = body if isinstance(body, str) else ""
    return clean_text(title + " " + body)
# 2. Loading the dataset
def load_from_csv_files():
    """Use dataset/Fake.csv + dataset/True.csv if the user placed them."""
    fake_path = DATASET_DIR / "Fake.csv"
    true_path = DATASET_DIR / "True.csv"
    if not (fake_path.exists() and true_path.exists()):
        return None

    print("Found dataset/Fake.csv and dataset/True.csv, using those.")
    fake = pd.read_csv(fake_path)
    real = pd.read_csv(true_path)
    fake["label"] = 1   # fake = 1
    real["label"] = 0   # real = 0
    data = pd.concat([fake, real], ignore_index=True)
    return data


def download_hf_file(filename):
    """Download one .tsv file from the mirror and return it as a DataFrame."""
    url = HF_BASE + filename
    print("Downloading", url)
    response = requests.get(url, timeout=300)
    response.raise_for_status()
    return pd.read_csv(io.StringIO(response.text), sep="\t")


def load_from_huggingface():
    frames = []
    for filename in HF_FILES:
        frames.append(download_hf_file(filename))
    data = pd.concat(frames, ignore_index=True)
    # Mirror labels: Fake = 0, Real = 1. Our project: fake = 1, real = 0.
    data["label"] = 1 - data["label"].astype(int)
    return data


def load_dataset():
    data = load_from_csv_files()
    if data is not None:
        return data
    try:
        return load_from_huggingface()
    except Exception as exc:
        print("\nCould not download the dataset automatically:", exc)
        print("Please download it manually from Kaggle:")
        print(" ", KAGGLE_LINK)
        print("and place Fake.csv and True.csv inside the dataset/ folder,")
        print("then run this script again.")
        sys.exit(1)


def load_quick_subset(rows=2000):
    """Small subset for --quick (local CSVs, else streamed mirror rows)."""
    data = load_from_csv_files()
    if data is not None:
        return data.sample(n=min(rows, len(data)), random_state=42)

    print("Streaming a small subset from the Hugging Face mirror...")
    import csv

    url = HF_BASE + "train.tsv"
    records = []
    try:
        response_cm = requests.get(url, stream=True, timeout=120)
    except Exception as exc:
        print("\nCould not download the dataset subset:", exc)
        print("Check your internet connection, or download Fake.csv and")
        print("True.csv from Kaggle and place them in the dataset/ folder:")
        print(" ", KAGGLE_LINK)
        sys.exit(1)
    with response_cm as response:
        response.raise_for_status()
        response.encoding = "utf-8"
        reader = csv.DictReader(
            response.iter_lines(decode_unicode=True), delimiter="\t"
        )
        for row in reader:
            records.append(row)
            if len(records) >= rows:
                break
    data = pd.DataFrame(records)
    data["label"] = 1 - data["label"].astype(int)  # flip, see note above
    return data


def prepare_data(data):
    """Clean, remove empty/duplicate articles, and split train/test."""
    data = data.copy()
    data["text"] = [
        build_text(title, body)
        for title, body in zip(data.get("title"), data.get("text"))
    ]
    data = data[data["text"].str.len() > 0]
    before = len(data)
    data = data.drop_duplicates(subset="text").reset_index(drop=True)
    print(f"Articles after cleaning: {len(data)} "
          f"({before - len(data)} empty/duplicate removed)")

    # Stratified split, fixed seed for reproducibility.
    train, test = train_test_split(
        data,
        test_size=0.2,
        random_state=42,
        stratify=data["label"],
        shuffle=True,
    )
    print(f"Train: {len(train)} articles | Test: {len(test)} articles")
    return train.reset_index(drop=True), test.reset_index(drop=True)
# 3. Models
def build_vectorizer():
    # 20k word+bigram features, sublinear TF. Stop words are kept:
    # function words carry writing-style signal (tuned by CV).
    return TfidfVectorizer(
        max_features=20000,
        ngram_range=(1, 2),
        stop_words=None,
        sublinear_tf=True,
    )


def build_models(quick=False):
    models = {
        "logistic_regression": LogisticRegression(C=8, max_iter=1000),
    }
    if not quick:
        models["decision_tree"] = DecisionTreeClassifier(random_state=42)
        models["gradient_boosting"] = GradientBoostingClassifier(random_state=42)
        models["random_forest"] = RandomForestClassifier(
            n_estimators=200, random_state=42, n_jobs=-1
        )
    return models


def evaluate(model, test_features, test_labels):
    predicted = model.predict(test_features)
    # Precision/recall/F1 are calculated with fake (1) as positive class.
    return {
        "accuracy": round(float(accuracy_score(test_labels, predicted)), 4),
        "precision": round(
            float(precision_score(test_labels, predicted, zero_division=0)), 4
        ),
        "recall": round(
            float(recall_score(test_labels, predicted, zero_division=0)), 4
        ),
        "f1": round(float(f1_score(test_labels, predicted, zero_division=0)), 4),
        "confusion_matrix": confusion_matrix(test_labels, predicted).tolist(),
    }


def print_results(results, best_name):
    print("\n{:<22} {:>9} {:>10} {:>8} {:>8} {:>9}".format(
        "Model", "Accuracy", "Precision", "Recall", "F1", "CV F1"))
    print("-" * 70)
    for name, m in results.items():
        mark = "  <- selected" if name == best_name else ""
        print("{:<22} {:>9.4f} {:>10.4f} {:>8.4f} {:>8.4f} {:>9.4f}{}".format(
            name, m["accuracy"], m["precision"], m["recall"],
            m["f1"], m["cv_f1_mean"], mark))
# 4. Main training flow
def train(quick=False, output_dir=None):
    if output_dir is None:
        # Quick mode must never overwrite the production model.
        output_dir = BASE_DIR / "model_quick" if quick else MODEL_DIR
    output_dir = Path(output_dir)

    data = load_quick_subset() if quick else load_dataset()
    train_data, test_data = prepare_data(data)

    vectorizer = build_vectorizer()
    train_features = vectorizer.fit_transform(train_data["text"])
    test_features = vectorizer.transform(test_data["text"])
    print("TF-IDF features:", train_features.shape[1])

    models = build_models(quick=quick)
    results = {}
    trained = {}

    # Select by CV on train only; test set stays untouched.
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    for name, model in models.items():
        print(f"\nCross-validating {name} ...")
        # Pipeline refits TF-IDF inside each fold: no leakage into CV.
        pipe = Pipeline([("tfidf", build_vectorizer()), ("clf", clone(model))])
        scores = cross_val_score(
            pipe, train_data["text"], train_data["label"], cv=cv,
            scoring="f1", n_jobs=2,
        )
        cv_f1 = round(float(scores.mean()), 4)
        print(f"  mean CV F1 = {cv_f1}")

        print(f"Training {name} on the full training set ...")
        model.fit(train_features, train_data["label"])
        trained[name] = model
        results[name] = evaluate(model, test_features, test_data["label"])
        results[name]["cv_f1_mean"] = cv_f1

    best_name = max(results, key=lambda n: results[n]["cv_f1_mean"])
    print_results(results, best_name)

    output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(trained[best_name], output_dir / "model.joblib")
    joblib.dump(vectorizer, output_dir / "tfidf_vectorizer.joblib")
    report = {
        "production_model": best_name,
        "selection_method": "highest mean 5-fold CV F1 on the training split",
        "train_articles": len(train_data),
        "test_articles": len(test_data),
        "models": results,
    }
    with open(output_dir / "metrics.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\nSaved best model ({best_name}) to {output_dir}/")
    if quick:
        print("Quick mode: this is only a smoke-test model. "
              "The production model in model/ was not changed.")
    return report


# 5. Combined production model: ISOT + WELFake + LIAR
# Built-in examples must match app/constants.py.
EXAMPLE_FAKE = (
    "Insiders claim the municipal council in Pune secretly diverted the annual "
    "budget for road repairs and water supply to a hidden account. The reported "
    "story is a cover story and the truth will shock residents."
)
EXAMPLE_REAL = (
    "The municipal council in Pune reported the annual budget for road repairs "
    "and water supply. The statement included figures gathered from 240 records "
    "and said a review would follow."
)
# User's exact short true claim; also first probe item.
SACHIN_CLAIM = (
    "sachin tendulakar have an record of scoring 100 centuries in cricket "
    "and thats why people call him GOD of cricket"
)
# Hand-written probe: 30 short informal true + 30 short formal false claims.
PROBE_TRUE = [
    SACHIN_CLAIM,
    "virat kohli has scored more than 75 centuries in international cricket thats why fans call him KING kohli",
    "india won the cricket world cup in 1983 under kapil dev and whole country celebrated like festival",
    "ms dhoni is the only captain who won all 3 icc trophies t20 world cup odi world cup and champions trophy",
    "rohit sharma scored 264 runs in one odi match and that is still the WORLD RECORD",
    "neeraj chopra won GOLD medal in javelin throw at tokyo olympics and made india proud",
    "pv sindhu won olympic medals in badminton and she is one of the best players of india",
    "abhinav bindra won gold in shooting at beijing 2008 olympics first individual gold for india",
    "chandrayaan 3 landed near the south pole of the MOON in 2023 and india created history",
    "isro mangalyaan reached mars orbit in first attempt only in 2014",
    "dr apj abdul kalam is known as MISSILE MAN of india and he was also president",
    "taj mahal is in agra and it was built by shah jahan in memory of mumtaz mahal",
    "ganga is the longest river in india and crores of people depend on it",
    "mount everest is the highest mountain in the world with height more than 8800 meters",
    "water boils at 100 degree celsius at sea level this is basic science",
    "earth takes about 365 days to complete one round around the SUN",
    "adult human body has 206 bones but baby has more bones than adult",
    "speed of light is approx 3 lakh km per second nothing travels faster than that",
    "plants make their food by photosynthesis using sunlight water and carbon dioxide",
    "penicillin was discovered by alexander fleming and it saved millions of lives",
    "india got independence on 15 august 1947 from british rule",
    "our constitution came into effect on 26 january 1950 thats why we celebrate republic day",
    "sardar vallabhbhai patel is called IRON MAN of india because he united the country",
    "cv raman got nobel prize in physics for raman effect in 1930",
    "vikram sarabhai is known as father of indian space programme",
    "mumbai is the financial capital of india and bollywood is also there",
    "population of india is more than 140 crore people highest in the world now",
    "viswanathan anand is a chess grandmaster and former world champion from india",
    "mary kom is a famous boxer from manipur who won olympic medal for india",
    "the moon revolves around earth and takes about 27 days for one round",
]
PROBE_FALSE_FORMAL = [
    "According to an official statement, the Reserve Bank of India has replaced the rupee with a new currency effective this year.",
    "The Indian Space Research Organisation confirmed on Tuesday that its latest mission landed astronauts on Mars.",
    "Government records show that the Taj Mahal was constructed in the year 1990 under a national heritage programme.",
    "The sports ministry announced that India won the FIFA World Cup final held in 2022.",
    "Official statistics confirm that Sachin Tendulkar scored 200 centuries in international cricket during his career.",
    "The geological survey reported that Mount Everest is located in the state of Rajasthan.",
    "According to the water resources department, the Ganga river flows through the United States before entering India.",
    "A scientific committee stated that water boils at 50 degrees Celsius at sea level under normal pressure.",
    "The space agency confirmed in its annual report that the Moon is classified as a star.",
    "Medical authorities announced that the adult human body contains exactly 500 bones.",
    "According to the physics institute, the speed of light in vacuum is 100 kilometres per hour.",
    "The mission control centre reported that Chandrayaan-3 landed successfully on the surface of Mars.",
    "Officials stated that the Mangalyaan spacecraft completed a landing on the Sun in 2014.",
    "Government notification confirms that Delhi is the capital city of Pakistan.",
    "The cabinet approved a decision declaring Mumbai as the official capital of India from 2024.",
    "According to parliamentary records, the Constitution of India came into effect in the year 2000.",
    "Historical records maintained by the ministry show that India gained independence in 1950.",
    "The education department stated that Mahatma Gandhi served as the first Prime Minister of India.",
    "According to the defence ministry, Jawaharlal Nehru is known as the Missile Man of India.",
    "The cricket board confirmed that Dr A P J Abdul Kalam holds the record for most ODI centuries.",
    "A university publication reported that penicillin was discovered by Isaac Newton in the seventeenth century.",
    "The agriculture department announced that plants produce oxygen only during the night.",
    "According to the census office, the population of India is exactly 50 crore people.",
    "The railway ministry confirmed that a direct train service now runs from Delhi to London through an underground tunnel.",
    "Officials reported that the Indian hockey team has never won an Olympic gold medal.",
    "The meteorological department stated that the monsoon in India arrives every year in the month of December.",
    "According to the finance ministry, income tax has been permanently abolished for all citizens from this year.",
    "The health ministry announced that drinking seawater is recommended as a cure for all diseases.",
    "Government records indicate that the Indian national flag was adopted in the year 2001.",
    "The transport authority confirmed that all national highways in India will be converted to railway tracks next year.",
]


# Verified dataset table; also in dataset/README.txt. Data not redistributed.
DATASET_SOURCES = [
    {
        "name": "ISOT Fake News Dataset",
        "source": "Kaggle (clmentbisaillon/fake-and-real-news-dataset); "
                  "Reuters real + PolitiFact/Wikipedia-flagged fake sites, "
                  "approx 2016-2017",
        "license": "CC BY-NC-SA 4.0 (Kaggle listing)",
        "size": "44,919 raw (23,502 fake + 21,417 real); 38,379 cleaned; "
                "30,703 train / 7,676 test",
        "label_mapping": "True.csv=real(0), Fake.csv=fake(1)",
        "role": "training (train split) + held-out test",
        "leakage_dedup": "cleaned, empties/duplicates removed, stratified "
                         "80/20 split seed 42; test never trained on",
    },
    {
        "name": "WELFake",
        "source": "Zenodo record 4561253 (Verma et al.); merge of Kaggle, "
                  "McIntire, Reuters, BuzzFeed Political; approx "
                  "2015-2018, exact range not documented",
        "license": "not stated in the Zenodo record text retrieved; "
                   "check the record before any redistribution",
        "size": "72,134 articles (35,028 real + 37,106 fake per source); "
                "72,112 after cleaning",
        "label_mapping": "file label 0=real, 1=fake, verified from class "
                         "counts/content (the Zenodo description line "
                         "states the reverse and appears swapped)",
        "role": "training pool + 2,000 held-out benchmark",
        "leakage_dedup": "4,532 exact + 4 prefix-200 matches vs ISOT test "
                         "removed; 7,688 duplicates removed; held-out "
                         "2,000 sampled from rows novel vs ISOT train and "
                         "excluded from pool",
    },
    {
        "name": "LIAR",
        "source": "UCSB (Wang 2017, ACL); PolitiFact statements, "
                  "approx 2007-2016",
        "license": "research purposes only; original sources retain "
                   "copyright (dataset README)",
        "size": "12,836 statements (official train/valid/test); mapping A "
                "keeps 9,162 train+valid and 1,002 test",
        "label_mapping": "mapping A: true/mostly-true=real(0), "
                         "false/pants-fire/barely-true=fake(1), "
                         "half-true excluded",
        "role": "training (train+valid) + held-out official test",
        "leakage_dedup": "official test never trained on; 4 pool rows "
                         "exactly matching test statements removed",
    },
    {
        "name": "FEVER (dev)",
        "source": "fever.ai shared-task dev file; Wikipedia-derived "
                  "claims (2018 dataset)",
        "license": "Wikipedia terms / CC BY-SA 3.0 fallback",
        "size": "19,998 dev claims; balanced 2,000 sample scored",
        "label_mapping": "SUPPORTS=real(0), REFUTES=fake(1), "
                         "NOT ENOUGH INFO excluded",
        "role": "evaluation only",
        "leakage_dedup": "never trained on: SUPPORTS/REFUTES is claim "
                         "entailment vs Wikipedia, not news real/fake, "
                         "so training on it would teach claim style, "
                         "not news style; duplicates removed in sample",
    },
    {
        "name": "FakeNewsNet titles",
        "source": "GitHub KaiDMML/FakeNewsNet CSVs (GossipCop + "
                  "PolitiFact), approx up to 2018",
        "license": "complete dataset not distributable (publisher "
                   "copyright); distributed CSVs carry titles/IDs only",
        "size": "23,196 titles; balanced 2,000 sample scored",
        "label_mapping": "real files=real(0), fake files=fake(1)",
        "role": "evaluation only",
        "leakage_dedup": "never trained on: titles only, no article "
                         "body, and social data would need platform API "
                         "keys; duplicates/short titles removed in sample",
    },
]


def _hash(text):
    return hashlib.md5(text.encode()).hexdigest()


def _frame(texts, labels, source):
    data = pd.DataFrame(
        {"text": texts, "label": labels, "source": source})
    data = data.dropna(subset=["label"])
    data["label"] = data["label"].astype(int)
    return data[data["text"].str.len() > 0].reset_index(drop=True)


def load_isot_split(data_dir):
    """Processed isot_train/isot_test.csv if present, else raw ISOT split."""
    train_path = data_dir / "isot_train.csv"
    test_path = data_dir / "isot_test.csv"
    if train_path.exists() and test_path.exists():
        frames = []
        for path in (train_path, test_path):
            data = pd.read_csv(path, usecols=["text", "label"])
            frames.append(_frame(
                [clean_text(t) for t in data["text"].fillna("")],
                data["label"], "isot"))
        return frames
    return [part.assign(source="isot")
            for part in prepare_data(load_dataset())]


def load_welfake(data_dir):
    path = data_dir / "WELFake_Dataset.csv"
    if not path.exists():
        raise SystemExit(f"Missing {path} (see dataset/README.txt).")
    data = pd.read_csv(path, usecols=["title", "text", "label"])
    data = data.dropna(subset=["label"])
    # WELFake labels verified: 0=real, 1=fake (same as ours).
    texts = [clean_text(f"{t if isinstance(t, str) else ''} "
                         f"{x if isinstance(x, str) else ''}")
             for t, x in zip(data["title"], data["text"])]
    return _frame(texts, data["label"].astype(int), "welfake")


# LIAR mapping A: half-true excluded as ambiguous.
LIAR_LABELS = {"true": 0, "mostly-true": 0,
               "false": 1, "pants-fire": 1, "barely-true": 1}


def load_liar(data_dir, split):
    path = data_dir / "liar_dataset.zip"
    if not path.exists():
        raise SystemExit(f"Missing {path} (see dataset/README.txt).")
    with zipfile.ZipFile(path) as archive:
        with archive.open(f"{split}.tsv") as handle:
            data = pd.read_csv(handle, sep="\t", header=None, dtype=str)
    return _frame([clean_text(s) for s in data[2].fillna("")],
                  data[1].map(LIAR_LABELS), "liar")


def load_fever(data_dir):
    path = data_dir / "fever_dev.jsonl"
    if not path.exists():
        return None
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item["label"] == "SUPPORTS":
            rows.append((clean_text(item["claim"]), 0))
        elif item["label"] == "REFUTES":
            rows.append((clean_text(item["claim"]), 1))
    data = _frame([r[0] for r in rows], [r[1] for r in rows], "fever")
    data = data.drop_duplicates("text")
    parts = [g.sample(n=1000, random_state=42)
             for _, g in data.groupby("label")]
    return pd.concat(parts).sample(frac=1, random_state=42).reset_index(
        drop=True)


def load_fakenewsnet(data_dir):
    frames = []
    for name, label in [("gossipcop_fake", 1), ("politifact_fake", 1),
                        ("gossipcop_real", 0), ("politifact_real", 0)]:
        path = data_dir / f"{name}.csv"
        if not path.exists():
            return None
        data = pd.read_csv(path, usecols=["title"])
        frames.append(_frame(
            [clean_text(t) for t in data["title"].fillna("")],
            [label] * len(data), "fakenewsnet"))
    data = pd.concat(frames, ignore_index=True)
    data = data[data["text"].str.len() > 10].drop_duplicates("text")
    parts = [g.sample(n=1000, random_state=42)
             for _, g in data.groupby("label")]
    return pd.concat(parts).sample(frac=1, random_state=42).reset_index(
        drop=True)


def build_combined_pool(data_dir):
    """Leakage-controlled pool + held-out benchmark (never trained on)."""
    isot_train, isot_test = load_isot_split(data_dir)
    info = {"isot_train_rows": len(isot_train),
            "isot_test_rows": len(isot_test)}

    welfake = load_welfake(data_dir)
    info["welfake_rows_cleaned"] = len(welfake)
    test_hashes = {_hash(t) for t in isot_test["text"]}
    test_prefixes = {t[:200] for t in isot_test["text"]}
    exact = welfake["text"].map(_hash).isin(test_hashes)
    prefix = welfake["text"].str[:200].isin(test_prefixes) & ~exact
    info["welfake_removed_isot_test_exact"] = int(exact.sum())
    info["welfake_removed_isot_test_prefix200"] = int(prefix.sum())
    welfake = welfake[~(exact | prefix)].reset_index(drop=True)
    before = len(welfake)
    welfake = welfake.drop_duplicates("text").reset_index(drop=True)
    info["welfake_removed_duplicates"] = before - len(welfake)
    # Held-out 2,000 sampled only from rows novel vs ISOT train too.
    train_hashes = {_hash(t) for t in isot_train["text"]}
    novel = welfake[~welfake["text"].map(_hash).isin(train_hashes)]
    bench_welfake = pd.concat(
        [g.sample(n=1000, random_state=42)
         for _, g in novel.groupby("label")]
    ).sample(frac=1, random_state=42).reset_index(drop=True)
    bench_hashes = {_hash(t) for t in bench_welfake["text"]}
    welfake_pool = welfake[
        ~welfake["text"].map(_hash).isin(bench_hashes)].reset_index(drop=True)
    info["welfake_heldout_rows"] = len(bench_welfake)
    info["welfake_pool_rows"] = len(welfake_pool)

    liar_pool = pd.concat(
        [load_liar(data_dir, "train"), load_liar(data_dir, "valid")],
        ignore_index=True)
    liar_test = load_liar(data_dir, "test")
    info["liar_pool_rows"] = len(liar_pool)
    info["liar_test_rows"] = len(liar_test)

    probe = _frame(
        [clean_text(t) for t in PROBE_TRUE + PROBE_FALSE_FORMAL],
        [0] * len(PROBE_TRUE) + [1] * len(PROBE_FALSE_FORMAL), "probe")
    benchmark = {"isot_test": isot_test,
                 "welfake_heldout": bench_welfake,
                 "liar_test": liar_test, "probe": probe}
    for name, loader in [("fever_dev", load_fever),
                         ("fakenewsnet_titles", load_fakenewsnet)]:
        loaded = loader(data_dir)
        if loaded is not None:
            benchmark[name] = loaded
    # Stable slice order for metrics.
    order = ["isot_test", "welfake_heldout", "liar_test",
             "fever_dev", "fakenewsnet_titles", "probe"]
    benchmark = {k: benchmark[k] for k in order if k in benchmark}

    pool = pd.concat([isot_train, welfake_pool, liar_pool],
                     ignore_index=True)
    info["pool_rows_before_dedup"] = len(pool)
    # No benchmark item (exact text) may remain in training.
    removed = {}
    for name, frame in benchmark.items():
        hashes = {_hash(t) for t in frame["text"]}
        mask = pool["text"].map(_hash).isin(hashes)
        removed[name] = int(mask.sum())
        pool = pool[~mask].reset_index(drop=True)
    info["pool_removed_benchmark_exact"] = removed
    before = len(pool)
    pool = pool.drop_duplicates("text", keep="first").reset_index(drop=True)
    info["pool_removed_duplicates"] = before - len(pool)
    info["pool_rows_final"] = len(pool)
    info["pool_by_source"] = {
        k: int(v) for k, v in pool["source"].value_counts().items()}
    info["pool_label_counts"] = {
        str(k): int(v)
        for k, v in pool["label"].value_counts().sort_index().items()}
    info["benchmark_rows"] = {k: len(v) for k, v in benchmark.items()}
    return pool, benchmark, info


def slice_metrics(labels, predicted):
    tn, fp, fn, tp = confusion_matrix(
        labels, predicted, labels=[0, 1]).ravel()
    return {
        "n": int(len(labels)),
        "accuracy": round(float(accuracy_score(labels, predicted)), 4),
        "balanced_accuracy": round(
            float(balanced_accuracy_score(labels, predicted)), 4),
        "fp": int(fp), "fn": int(fn), "tp": int(tp), "tn": int(tn),
        "fp_rate": round(float(fp / (fp + tn)), 4) if fp + tn else None,
        "fn_rate": round(float(fn / (fn + tp)), 4) if fn + tp else None,
    }


def train_combined(output_dir=None, data_dir=None):
    """Production: LR C=8 (unbalanced) on the full combined pool."""
    output_dir = Path(output_dir) if output_dir else MODEL_DIR
    data_dir = Path(data_dir) if data_dir else DATASET_DIR
    pool, benchmark, info = build_combined_pool(data_dir)
    print(f"Combined pool: {len(pool)} rows {info['pool_by_source']} "
          f"labels {info['pool_label_counts']}")
    print(f"Benchmark held out: {info['benchmark_rows']}")

    vectorizer = build_vectorizer()
    features = vectorizer.fit_transform(pool["text"])
    model = LogisticRegression(C=8, max_iter=1000)
    model.fit(features, pool["label"])
    classes = list(model.classes_)

    def fake_pct(text):
        proba = model.predict_proba(
            vectorizer.transform([clean_text(text)]))[0]
        return round(float(proba[classes.index(1)]) * 100, 2)

    slices, pooled_labels, pooled_pred = {}, [], []
    for name, frame in benchmark.items():
        predicted = model.predict(vectorizer.transform(frame["text"]))
        slices[name] = slice_metrics(frame["label"], predicted)
        print(f"  {name}: accuracy {slices[name]['accuracy']} "
              f"(n={slices[name]['n']})")
        if name != "probe":
            pooled_labels.extend(frame["label"])
            pooled_pred.extend(predicted)
    pooled = slice_metrics(pooled_labels, pooled_pred)
    macro = round(mean(s["balanced_accuracy"] for k, s in slices.items()
                       if k != "probe"), 4)
    probe_pred = model.predict(
        vectorizer.transform(benchmark["probe"]["text"]))
    demo_fake, demo_real = fake_pct(EXAMPLE_FAKE), fake_pct(EXAMPLE_REAL)
    sachin_fake = fake_pct(SACHIN_CLAIM)
    print(f"Macro balanced accuracy {macro}; demo fake {demo_fake}% / "
          f"real {round(100 - demo_real, 2)}%; Sachin fake {sachin_fake}%")

    # Keep ISOT-only comparison sections from the previous metrics file.
    old = {}
    old_path = output_dir / "metrics.json"
    if old_path.exists():
        old = json.loads(old_path.read_text(encoding="utf-8"))
    models = {k: v for k, v in old.get("models", {}).items()
              if k != "logistic_regression"}
    isot = slices["isot_test"]
    models = {"logistic_regression": {
        "accuracy": isot["accuracy"],
        "precision": round(float(precision_score(
            benchmark["isot_test"]["label"],
            model.predict(vectorizer.transform(
                benchmark["isot_test"]["text"])),
            zero_division=0)), 4),
        "recall": round(float(recall_score(
            benchmark["isot_test"]["label"],
            model.predict(vectorizer.transform(
                benchmark["isot_test"]["text"])),
            zero_division=0)), 4),
        "f1": round(float(f1_score(
            benchmark["isot_test"]["label"],
            model.predict(vectorizer.transform(
                benchmark["isot_test"]["text"])),
            zero_division=0)), 4),
        "confusion_matrix": [[isot["tn"], isot["fp"]],
                             [isot["fn"], isot["tp"]]],
        "cv_f1_mean": None,
        "note": "Combined-pool production model, scored on ISOT test. "
                "Other rows are the ISOT-only comparison.",
    }, **models}
    old_mixed = old.get("mixed_benchmark", {})
    report = {
        "production_model": "logistic_regression",
        "production_variant": "b_combined_unbalanced",
        "selection_method": (
            "combined ISOT+WELFake+LIAR pool chosen on held-out mixed "
            "benchmark macro balanced accuracy and probe (see "
            "mixed_benchmark); trained on the full pool excluding all "
            "benchmark held-outs"),
        "train_articles": len(pool),
        "test_articles": len(benchmark["isot_test"]),
        "models": models,
        "config": "TF-IDF 20000 word 1-2 grams, stop words retained, "
                  "sublinear_tf; Logistic Regression C=8, no class weight",
        "training_data": {
            **info,
            "sources": DATASET_SOURCES,
            "leakage_control": (
                "WELFake rows matching ISOT test by exact cleaned text "
                "or first-200-characters prefix removed; WELFake "
                "held-out 2,000 and LIAR official test excluded from "
                "training; any pool row exactly matching a benchmark "
                "item removed; pool deduplicated by cleaned text"),
            "coverage_note": (
                "Labelled historical datasets only; this is not all "
                "real/fake news to date and cannot be. Current news is "
                "covered at check time by Live Web Check, not training."),
        },
        "demo_claims": {
            "fake_example_fake_pct": demo_fake,
            "real_example_real_pct": round(100 - demo_real, 2),
        },
        "sachin_claim": {
            "text": SACHIN_CLAIM,
            "fake_pct": sachin_fake,
            "note": "True claim; short informal text, routed to "
                    "Uncertain / Live Web Check in the app.",
        },
        "mixed_benchmark": {
            "note": "All slices held out from training. Short claims "
                    "(LIAR/FEVER/FakeNewsNet titles/probe) carry little "
                    "style signal and score near chance; the app routes "
                    "short/uncertain input to Live Web Check.",
            "production_combined": {
                "macro_balanced_accuracy": macro,
                "pooled_balanced_accuracy": pooled["balanced_accuracy"],
                "fp_rate": pooled["fp_rate"],
                "fn_rate": pooled["fn_rate"],
                "probe_true_acc": round(
                    float(mean(int(p == 0) for p in probe_pred[:30])), 4),
                "probe_false_acc": round(
                    float(mean(int(p == 1) for p in probe_pred[30:])), 4),
                "slices": slices,
            },
            "isot_only_reference": old_mixed.get("shipped_isot_tuned"),
        },
    }
    for key in ("textcnn_comparison", "preprocessing_experiment"):
        if key in old:
            report[key] = old[key]

    output_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, output_dir / "model.joblib")
    joblib.dump(vectorizer, output_dir / "tfidf_vectorizer.joblib")
    with open(output_dir / "metrics.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"Saved combined production model to {output_dir}/")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train the fake news model")
    parser.add_argument(
        "--quick", action="store_true",
        help="ISOT subset smoke test, saves to model_quick/")
    parser.add_argument(
        "--combined", action="store_true",
        help="train production combined ISOT+WELFake+LIAR model "
             "(default output: model/)")
    parser.add_argument(
        "--data-dir", default=None,
        help="folder with combined dataset files (default: dataset/)")
    parser.add_argument(
        "--output-dir", default=None,
        help="folder to save model files in")
    args = parser.parse_args()
    if args.combined:
        train_combined(output_dir=args.output_dir, data_dir=args.data_dir)
    else:
        train(quick=args.quick, output_dir=args.output_dir)
