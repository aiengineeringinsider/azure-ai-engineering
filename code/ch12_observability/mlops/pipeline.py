"""Section 12.1: train -> evaluate -> register, as an Azure Machine Learning pipeline.

    python -m ch12_observability.mlops.pipeline --data-version 2026-12

The pipeline never deploys. It registers a model version only when the evaluate step
says so, and the registered version carries the data version, the job, and the gate
decision as tags. Deployment is a separate, approved step (Chapter 13)."""
import argparse
import json
import os
import tempfile
from pathlib import Path

from azure.ai.ml import Input, MLClient, dsl, load_component
from azure.ai.ml.constants import AssetTypes
from azure.ai.ml.entities import Model
from azure.identity import DefaultAzureCredential

HERE = Path(__file__).parent
MODEL_NAME = "claims-risk"


def ml_client() -> MLClient:
    return MLClient(DefaultAzureCredential(), os.environ["AZURE_SUBSCRIPTION_ID"],
                    os.environ["AZURE_RESOURCE_GROUP"], os.environ["AZUREML_WORKSPACE"])


def champion_auc(ml: MLClient) -> float | None:
    """AUC of the version currently labelled 'champion', if any."""
    for m in ml.models.list(name=MODEL_NAME):
        if m.tags.get("stage") == "champion":
            return float(m.tags["auc"])
    return None


def build(data_version: str, champion: float | None):
    train = load_component(source=HERE / "components/train.yml")
    evaluate = load_component(source=HERE / "components/evaluate.yml")

    @dsl.pipeline(name="claims-risk-training", compute="serverless",
                  description="Train, gate, and (outside the pipeline) register the claims risk model")
    def training(history: Input, champion_auc: float):
        t = train(history=history)
        e = evaluate(metrics=t.outputs.metrics_output, champion_auc=champion_auc)
        return {"model": t.outputs.model_output, "metrics": t.outputs.metrics_output,
                "decision": e.outputs.decision}

    return training(history=Input(type=AssetTypes.MLTABLE, path=f"azureml:claims-history:{data_version}"),
                    champion_auc=-1.0 if champion is None else champion)


def register_if_approved(ml: MLClient, job_name: str, data_version: str) -> Model | None:
    with tempfile.TemporaryDirectory() as tmp:
        ml.jobs.download(job_name, output_name="decision", download_path=tmp)
        decision = json.loads(next(Path(tmp).rglob("decision.json")).read_text())
    if not decision["promote"]:
        print("not registered:", *decision["reasons"], sep="\n  ")
        return None
    model = Model(name=MODEL_NAME, type=AssetTypes.MLFLOW_MODEL,
                  path=f"azureml://jobs/{job_name}/outputs/model",
                  tags={"auc": f"{decision['candidate']['auc']:.4f}", "data": f"claims-history:{data_version}",
                        "job": job_name, "stage": "candidate"},
                  description="Logistic regression; reason codes from coefficients (Chapter 11).")
    return ml.models.create_or_update(model)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-version", required=True)
    args = ap.parse_args()
    ml = ml_client()
    job = ml.jobs.create_or_update(build(args.data_version, champion_auc(ml)), experiment_name="claims-risk")
    ml.jobs.stream(job.name)
    model = register_if_approved(ml, job.name, args.data_version)
    print("registered", f"{model.name}:{model.version}" if model else "nothing")


if __name__ == "__main__":
    main()
