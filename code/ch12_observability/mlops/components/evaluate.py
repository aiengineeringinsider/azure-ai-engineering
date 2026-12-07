"""Pipeline step 'evaluate': decide whether the candidate may be registered.

The gate is explicit and versioned: an absolute floor, no regression against the
current champion beyond a tolerance, a calibration ceiling, and a floor for every
slice. The decision and its reasons are written as a job output, so the registry
entry can point to the evidence."""
import argparse
import json
from pathlib import Path

GATE = {"min_auc": 0.70, "max_brier": 0.22, "max_auc_drop": 0.01, "min_slice_auc": 0.62}


def decide(candidate: dict, champion_auc: float | None, gate: dict = GATE) -> dict:
    reasons = []
    if candidate["auc"] < gate["min_auc"]:
        reasons.append(f"auc {candidate['auc']:.3f} < floor {gate['min_auc']}")
    if candidate["brier"] > gate["max_brier"]:
        reasons.append(f"brier {candidate['brier']:.3f} > {gate['max_brier']}")
    if champion_auc is not None and candidate["auc"] < champion_auc - gate["max_auc_drop"]:
        reasons.append(f"auc {candidate['auc']:.3f} regresses champion {champion_auc:.3f}")
    for k, v in candidate.items():
        if k.startswith("auc_type_") and v < gate["min_slice_auc"]:
            reasons.append(f"{k} {v:.3f} < slice floor {gate['min_slice_auc']}")
    return {"promote": not reasons, "reasons": reasons, "gate": gate, "candidate": candidate,
            "champion_auc": champion_auc}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics", type=Path, required=True)
    ap.add_argument("--champion_auc", type=float, default=-1.0)   # -1: no champion yet
    ap.add_argument("--decision", type=Path, required=True)
    a = ap.parse_args()
    result = decide(json.loads((a.metrics / "metrics.json").read_text()),
                    None if a.champion_auc < 0 else a.champion_auc)
    a.decision.mkdir(parents=True, exist_ok=True)
    (a.decision / "decision.json").write_text(json.dumps(result, indent=2))
    print(result)
