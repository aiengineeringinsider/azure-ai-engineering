"""Section 12.1: what the drift numbers mean.

Azure Machine Learning model monitoring computes these for you (monitor.yml). Knowing
how they are computed tells you which threshold to set and why a small sample is noisy."""
import numpy as np


def _bins(reference: np.ndarray, bins: int) -> np.ndarray:
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    return edges


def _shares(values: np.ndarray, edges: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    counts = np.histogram(values, edges)[0].astype(float)
    return np.clip(counts / max(counts.sum(), 1.0), eps, None)


def psi(reference, production, bins: int = 10) -> float:
    """Population stability index on reference quantile bins. Rule of thumb: < 0.1 stable,
    0.1 to 0.25 moderate shift, > 0.25 investigate."""
    ref, prod = np.asarray(reference, float), np.asarray(production, float)
    edges = _bins(ref, bins)
    p, q = _shares(ref, edges), _shares(prod, edges)
    return float(np.sum((q - p) * np.log(q / p)))


def jensen_shannon(reference, production, bins: int = 10) -> float:
    """Jensen-Shannon distance (base 2, between 0 and 1): the default numerical drift metric
    in Azure Machine Learning model monitoring."""
    ref, prod = np.asarray(reference, float), np.asarray(production, float)
    edges = _bins(ref, bins)
    p, q = _shares(ref, edges), _shares(prod, edges)
    p, q = p / p.sum(), q / q.sum()
    m = (p + q) / 2
    js = 0.5 * np.sum(p * np.log2(p / m)) + 0.5 * np.sum(q * np.log2(q / m))
    return float(np.sqrt(max(js, 0.0)))
