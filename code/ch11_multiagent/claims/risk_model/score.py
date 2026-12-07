"""Scoring script for the Azure ML managed online deployment (init/run contract).
Returns a probability and the three features that pushed the score up the most."""
import json
import os
from pathlib import Path

import joblib
import numpy as np

model = meta = None


def init():
    global model, meta
    root = Path(os.getenv("AZUREML_MODEL_DIR", "outputs"))
    path = next(root.rglob("model.joblib"))
    model = joblib.load(path)
    meta = json.loads((path.parent / "metadata.json").read_text())


def run(raw: str) -> list[dict]:
    rows = json.loads(raw)["rows"]
    X = np.array([[r[f] for f in meta["features"]] for r in rows], dtype=float)
    proba = model.predict_proba(X)[:, 1]
    scaler, lr = model.named_steps["standardscaler"], model.named_steps["logisticregression"]
    contrib = scaler.transform(X) * lr.coef_[0]
    out = []
    for p, c in zip(proba, contrib):
        top = [meta["features"][i] for i in np.argsort(-c)[:3] if c[i] > 0]
        out.append({"probability": round(float(p), 4), "model_version": meta["version"], "top_factors": top})
    return out
