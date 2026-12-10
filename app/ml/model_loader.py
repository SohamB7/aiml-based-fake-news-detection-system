"""Loads the trained model, vectorizer and metrics once at startup."""

import json
import warnings
from pathlib import Path
from typing import Any, Optional

# Model trained on scikit-learn 1.5.1; predictions identical on newer versions.
warnings.filterwarnings("ignore", category=UserWarning, module="sklearn")

import joblib  # noqa: E402


class Predictor:
    """Holds the production model + TF-IDF vectorizer + metrics."""

    def __init__(self, model_dir: str) -> None:
        self.model_dir = Path(model_dir)
        self.model = None
        self.vectorizer = None
        self.metrics: dict[str, Any] = {}
        self.error: Optional[str] = None
        self._load()

    def _load(self) -> None:
        try:
            self.model = joblib.load(self.model_dir / "model.joblib")
            self.vectorizer = joblib.load(
                self.model_dir / "tfidf_vectorizer.joblib"
            )
            with open(self.model_dir / "metrics.json", encoding="utf-8") as f:
                self.metrics = json.load(f)
        except FileNotFoundError:
            self.error = (
                "Model files were not found in the model/ folder. "
                "Train the model first (see README: Retraining)."
            )
        except Exception as exc:  # e.g. scikit-learn version mismatch
            self.error = (
                "The saved model could not be loaded (%s). "
                "Check that requirements.txt is installed in the active venv."
                % exc
            )

    @property
    def loaded(self) -> bool:
        return self.model is not None and self.vectorizer is not None

    def model_info(self) -> Optional[dict[str, Any]]:
        """Model summary for the home page, read from metrics.json."""
        if not self.metrics:
            return None
        best_name = self.metrics.get("production_model", "logistic_regression")
        best = self.metrics.get("models", {}).get(best_name, {})
        pretty_names = {
            "logistic_regression": "Logistic Regression",
            "decision_tree": "Decision Tree",
            "gradient_boosting": "Gradient Boosting",
            "random_forest": "Random Forest",
        }
        comparison = []
        for name, scores in self.metrics.get("models", {}).items():
            comparison.append(
                {
                    "name": pretty_names.get(name, name),
                    "accuracy": scores.get("accuracy"),
                    "precision": scores.get("precision"),
                    "recall": scores.get("recall"),
                    "f1": scores.get("f1"),
                    "cv_f1_mean": scores.get("cv_f1_mean"),
                    "selected": name == best_name,
                }
            )
        # Best CV F1 first, same order we used for model selection.
        comparison.sort(key=lambda row: row["cv_f1_mean"] or 0, reverse=True)
        return {
            "algorithm": pretty_names.get(best_name, best_name),
            "train_articles": self.metrics.get("train_articles"),
            "test_articles": self.metrics.get("test_articles"),
            "accuracy": best.get("accuracy"),
            "precision": best.get("precision"),
            "recall": best.get("recall"),
            "f1": best.get("f1"),
            "cv_f1_mean": best.get("cv_f1_mean"),
            "confusion_matrix": best.get("confusion_matrix"),
            "comparison": comparison,
            "selection_method": self.metrics.get("selection_method"),
        }
