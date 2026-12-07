"""Pipeline step 'train': fit the claims risk model, log it with MLflow, save an MLflow model.

Inside an Azure Machine Learning job, MLflow already points at the workspace tracking
server (azureml-mlflow), so the same code logs locally or in Azure without changes."""
import argparse
import json
from pathlib import Path

import mlflow
import pandas as pd
from mlflow.models import infer_signature
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

LABEL = "needs_review"


def run(history: Path, model_output: Path, metrics_output: Path, c: float = 1.0, seed: int = 0) -> dict:
    # An mltable input arrives as a folder (MLTable + CSV); a local run may pass the CSV itself.
    df = pd.read_csv(next(history.glob("*.csv")) if history.is_dir() else history)
    X, y = df.drop(columns=[LABEL]).astype("float64"), df[LABEL].astype(int)   # float: nulls stay representable
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=seed, stratify=y)
    model = make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=1000, class_weight="balanced"))
    model.fit(Xtr, ytr)
    proba = model.predict_proba(Xte)[:, 1]
    metrics = {"auc": float(roc_auc_score(yte, proba)), "brier": float(brier_score_loss(yte, proba)),
               "rows": int(len(df)), "positive_rate": float(y.mean())}
    # Slice metrics: the evaluate step refuses a model that is good on average and bad for one loss type.
    for col in [c for c in X.columns if c.startswith("type_")]:
        mask = Xte[col] == 1
        if mask.sum() >= 30 and yte[mask].nunique() == 2:
            metrics[f"auc_{col}"] = float(roc_auc_score(yte[mask], proba[mask.to_numpy()]))
    with mlflow.start_run(nested=mlflow.active_run() is not None):
        mlflow.log_params({"C": c, "seed": seed, "algorithm": "logistic_regression"})
        mlflow.log_metrics(metrics)
        signature = infer_signature(Xte, proba)
        mlflow.sklearn.save_model(model, str(model_output), signature=signature, input_example=Xte.head(3))
    metrics_output.mkdir(parents=True, exist_ok=True)
    (metrics_output / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", type=Path, required=True)
    ap.add_argument("--model_output", type=Path, required=True)
    ap.add_argument("--metrics_output", type=Path, required=True)
    ap.add_argument("--c", type=float, default=1.0)
    a = ap.parse_args()
    print(run(a.history, a.model_output, a.metrics_output, a.c))
