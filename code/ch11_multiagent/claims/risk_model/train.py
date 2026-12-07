"""Train the claims risk model on synthetic data (replace with your labelled history).

    python -m ch11_multiagent.claims.risk_model.train --out outputs/

A logistic regression is chosen on purpose: in a regulated decision the coefficients
give stable, explainable reason codes. Chapter 12 registers it with MLflow and deploys
it to a managed online endpoint.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ch11_multiagent.claims.scoring import FEATURES, LOSS_TYPES

VERSION = "claims-risk-lr-3"


def synthetic(n: int = 4000, seed: int = 7):
    rng = np.random.default_rng(seed)
    ratio = rng.beta(2, 5, n)
    days = rng.integers(0, 365, n)
    police = rng.integers(0, 2, n)
    words = rng.integers(5, 120, n)
    types = rng.integers(0, len(LOSS_TYPES), n)
    onehot = np.eye(len(LOSS_TYPES))[types]
    logit = -3 + 3.5 * ratio - 0.01 * days - 1.0 * police - 0.01 * words + 1.2 * (types == 2)
    y = rng.random(n) < 1 / (1 + np.exp(-logit))
    X = np.column_stack([ratio, days, police, words, onehot])
    return X, y.astype(int)


def train(out: Path) -> dict:
    X, y = synthetic()
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=0, stratify=y)
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, class_weight="balanced"))
    model.fit(Xtr, ytr)
    auc = roc_auc_score(yte, model.predict_proba(Xte)[:, 1])
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "model.joblib")
    meta = {"version": VERSION, "features": FEATURES, "auc": round(float(auc), 4)}
    (out / "metadata.json").write_text(json.dumps(meta, indent=2))
    return meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="outputs")
    print(train(Path(ap.parse_args().out)))
