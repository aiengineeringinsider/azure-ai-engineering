"""Write the claims history used by the training pipeline (synthetic stand-in for your
labelled claims). Register the file as a versioned data asset with data.yml.

    python -m ch12_observability.mlops.make_data data/claims_history.csv
"""
import sys
from pathlib import Path

import numpy as np

from ch11_multiagent.claims.risk_model.train import synthetic
from ch11_multiagent.claims.scoring import FEATURES

LABEL = "needs_review"


def write(path: Path, n: int = 4000, seed: int = 7) -> Path:
    X, y = synthetic(n, seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = ",".join([*FEATURES, LABEL])
    np.savetxt(path, np.column_stack([X, y]), delimiter=",", header=header, comments="", fmt="%.6g")
    return path


if __name__ == "__main__":
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent / "data/claims_history.csv"))))
