"""Scoring script for the MLflow model, with production data collection.

Collected inputs and outputs (same correlation ID) land in workspace blob storage as
the data assets that model monitoring reads. Collect features, never raw claim text."""
import json
import logging
import os
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
from azureml.ai.monitoring import Collector

model = None
inputs_collector = outputs_collector = None
MODEL_VERSION = os.environ.get("MODEL_VERSION", "unknown")


def init() -> None:
    global model, inputs_collector, outputs_collector
    root = Path(os.environ["AZUREML_MODEL_DIR"])
    model_dir = next(root.rglob("MLmodel")).parent          # folder layout differs by registration
    model = mlflow.sklearn.load_model(str(model_dir))
    inputs_collector = Collector(name="model_inputs", on_error=lambda e: logging.warning("collect: %s", e))
    outputs_collector = Collector(name="model_outputs", on_error=lambda e: logging.warning("collect: %s", e))


def top_factors(row: pd.DataFrame, n: int = 3) -> list[str]:
    scaler, lr = model.steps[0][1], model.steps[-1][1]
    contrib = scaler.transform(row)[0] * lr.coef_[0]
    order = np.argsort(-np.abs(contrib))[:n]
    return [f"{row.columns[i]}{'+' if contrib[i] > 0 else '-'}" for i in order]


def run(raw: str) -> list[dict]:
    rows = pd.DataFrame(json.loads(raw)["rows"])
    context = inputs_collector.collect(rows)                 # returns the correlation context
    proba = model.predict_proba(rows)[:, 1]
    out = pd.DataFrame({"probability": proba.round(4)})
    outputs_collector.collect(out, context)                  # joined to inputs by correlation ID
    return [{"probability": float(p), "model_version": MODEL_VERSION,
             "top_factors": top_factors(rows.iloc[[i]])} for i, p in enumerate(proba)]
