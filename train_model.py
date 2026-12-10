"""Training pipeline: ISOT data -> TF-IDF -> 4 classifiers -> best by CV F1 saved to model/. --quick = smoke test to model_quick/."""

import argparse
import io
import json
import re
import sys
from pathlib import Path

import joblib
import pandas as pd
import requests
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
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
    # 20k word+bigram features, English stop words, sublinear TF.
    return TfidfVectorizer(
        max_features=20000,
        ngram_range=(1, 2),
        stop_words="english",
        sublinear_tf=True,
    )


def build_models(quick=False):
    models = {
        "logistic_regression": LogisticRegression(max_iter=1000),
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
        scores = cross_val_score(
            model, train_features, train_data["label"], cv=cv, scoring="f1"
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train the fake news model")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="train on a small subset (Logistic Regression only) "
             "and save to model_quick/",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="folder to save model files in (default: model/, "
             "or model_quick/ with --quick)",
    )
    args = parser.parse_args()
    train(quick=args.quick, output_dir=args.output_dir)
