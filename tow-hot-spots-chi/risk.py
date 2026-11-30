"""Scoring helper used by the app."""
from __future__ import annotations
from datetime import date
import joblib, numpy as np
import common as C
from train_model import row_features, neighbor_sum

_bundle = None
def load():
    global _bundle
    if _bundle is None and C.MODEL_PATH.exists():
        _bundle = joblib.load(C.MODEL_PATH)
    return _bundle

def score(lat: float, lon: float, d: date, zones, sweeps):
    b = load()
    if not b:
        return None
    ci, cj = C.cell_of(lat, lon)
    n = max(b["n_days"], 1)
    ws = zones.lookup(lat, lon)
    x = row_features(ci, cj, d, b["cnt"].get((ci, cj), 0) / n, neighbor_sum(b["cnt"], ci, cj) / n, ws, sweeps)
    prob = float(b["model"].predict_proba(np.array([x], float))[0, 1])
    expected = float(max(b["reg"].predict(np.array([x], float))[0], 0.0)) if b.get("reg") is not None else None
    ratio = prob / b["base_rate"] if b["base_rate"] else 0
    tier = "HIGH" if ratio >= 3 else "MODERATE" if ratio >= 1.2 else "LOW"
    return {"probability": prob, "tier": tier, "x_base": ratio, "expected_count": expected, "ward_section": ws}
