"""Gated batch retraining from reviewed user feedback (gated, never."""
import argparse, csv, json, re, sqlite3, sys
from datetime import datetime, timezone
from pathlib import Path

URL = re.compile(r"https?://\S+|www\.\S+")
NONWORD = re.compile(r"[^a-z0-9\s]")
WS = re.compile(r"\s+")


def clean_text(t):
    if not isinstance(t, str):
        return ""
    return WS.sub(" ", NONWORD.sub(" ", URL.sub(" ", t.lower()))).strip()


def load_feedback(db_path):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, full_text, verdict, feedback, feedback_at FROM checks "
        "WHERE feedback IS NOT NULL ORDER BY id").fetchall()
    con.close()
    out = []
    for r in rows:
        pred = 1 if r["verdict"] == "fake" else 0
        true_label = pred if r["feedback"] == "correct" else 1 - pred
        out.append({"check_id": r["id"], "text": clean_text(r["full_text"]),
                    "label": true_label, "was_error": r["feedback"] == "incorrect"})
    return out


def export_queue(rows, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["check_id", "label_0real_1fake", "was_error", "text"])
        for r in rows:
            w.writerow([r["check_id"], r["label"], r["was_error"], r["text"][:500]])


def balanced_accuracy(y, pred):
    tp = sum(1 for a, b in zip(y, pred) if a == 1 and b == 1)
    fn = sum(1 for a, b in zip(y, pred) if a == 1 and b == 0)
    tn = sum(1 for a, b in zip(y, pred) if a == 0 and b == 0)
    fp = sum(1 for a, b in zip(y, pred) if a == 0 and b == 1)
    return 0.5 * (tp / max(tp + fn, 1) + tn / max(tn + fp, 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="instance/history.db")
    ap.add_argument("--train-csv", required=True,
                    help="CSV with text,label columns (base training set)")
    ap.add_argument("--benchmark-csv", required=True,
                    help="Fixed mixed benchmark CSV text,label (never trained on)")
    ap.add_argument("--probe-csv", default=None, help="Probe set CSV text,label")
    ap.add_argument("--approved-ids", default=None,
                    help="File with human-approved check ids, one per line")
    ap.add_argument("--export-queue", action="store_true")
    ap.add_argument("--correction-weight", type=float, default=5.0)
    ap.add_argument("--out-dir", default="model_candidate")
    args = ap.parse_args()

    rows = load_feedback(args.db)
    print(f"feedback rows: {len(rows)} "
          f"(errors marked: {sum(r['was_error'] for r in rows)})")
    if args.export_queue:
        export_queue(rows, "feedback_review_queue.csv")
        print("wrote feedback_review_queue.csv — review, then list approved "
              "check ids in a file and rerun with --approved-ids")
        return
    if not args.approved_ids:
        sys.exit("Refusing to train on unreviewed feedback. "
                 "Use --export-queue, review, then --approved-ids.")
    approved = {int(x) for x in Path(args.approved_ids).read_text().split()
                if x.strip().isdigit()}
    corrections = [r for r in rows if r["check_id"] in approved and r["text"]]
    print(f"approved corrections: {len(corrections)}")
    if len(corrections) < 20:
        print("WARNING: fewer than 20 corrections; effect will be negligible. "
              "Batch until the queue is meaningful.")

    import joblib
    import pandas as pd
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline

    train = pd.read_csv(args.train_csv)
    bench = pd.read_csv(args.benchmark_csv)
    # leakage guard: never train on benchmark texts
    bench_texts = set(bench["text"].astype(str))
    corrections = [c for c in corrections if c["text"] not in bench_texts]

    def make_pipe():
        return Pipeline([
            ("tfidf", TfidfVectorizer(max_features=20000, ngram_range=(1, 2),
                                      sublinear_tf=True)),
            ("clf", LogisticRegression(C=8, max_iter=1000,
                                       class_weight="balanced"))])

    def evaluate(pipe, df):
        return balanced_accuracy(df["label"].tolist(),
                                 pipe.predict(df["text"].astype(str)).tolist())

    base = make_pipe().fit(train["text"].astype(str), train["label"])
    aug_text = list(train["text"].astype(str)) + [c["text"] for c in corrections]
    aug_y = list(train["label"]) + [c["label"] for c in corrections]
    weights = [1.0] * len(train) + [args.correction_weight] * len(corrections)
    cand = make_pipe().fit(aug_text, aug_y, clf__sample_weight=weights)

    report = {"created_at": datetime.now(timezone.utc).isoformat(),
              "corrections_used": len(corrections),
              "correction_weight": args.correction_weight,
              "benchmark_balanced_acc_base": round(evaluate(base, bench), 4),
              "benchmark_balanced_acc_candidate": round(evaluate(cand, bench), 4)}
    if args.probe_csv:
        probe = pd.read_csv(args.probe_csv)
        report["probe_acc_base"] = round(
            float((base.predict(probe["text"].astype(str)) == probe["label"]).mean()), 4)
        report["probe_acc_candidate"] = round(
            float((cand.predict(probe["text"].astype(str)) == probe["label"]).mean()), 4)
    gate = (report["benchmark_balanced_acc_candidate"]
            >= report["benchmark_balanced_acc_base"] - 0.001)
    if args.probe_csv:
        gate = gate and (report["probe_acc_candidate"]
                         >= report["probe_acc_base"] - 0.02)
    report["validation_gate"] = ("PASS - candidate may be deployed manually"
                                 if gate else
                                 "FAIL - keep current model (rollback = do nothing)")

    version = datetime.now(timezone.utc).strftime("v%Y%m%d-%H%M%S")
    out = Path(args.out_dir) / version
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(cand.named_steps["clf"], out / "model.joblib")
    joblib.dump(cand.named_steps["tfidf"], out / "tfidf_vectorizer.joblib")
    (out / "retrain_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"candidate written to {out} (NOT deployed). "
          "Deploy = manual copy after review; keep previous model folder "
          "for rollback.")


if __name__ == "__main__":
    main()
