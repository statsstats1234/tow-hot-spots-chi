"""Train the Tow Risk models on Chicago Relocated Vehicles history.

Unit of analysis: (~550 m grid cell, calendar date).  Two models share 10 features:
  * Binary classifier   : P(at least one recorded relocation in the cell that day)
  * Poisson regressor   : expected NUMBER of relocations in the cell that day   (non-binary target)
Features: location, day of week/month/day, leave-one-out historical cell density, neighbor-cell density,
sweeping ward, and whether the cell's sweeping section is scheduled today / tomorrow.
Evaluation: time-based holdout (last 25% of days), compared with naive baselines.
"""
from __future__ import annotations
import json
from datetime import date, timedelta
import numpy as np, pandas as pd, joblib
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.metrics import (roc_auc_score, average_precision_score, brier_score_loss,
                             mean_absolute_error, mean_poisson_deviance)
import common as C

FEATURES = ["lat", "lon", "dow", "month", "dom", "density", "nbr_density", "ward", "sweep_today", "sweep_next_day"]

def sweep_sets(conn):
    s = {}
    for r in conn.execute("SELECT ward, section, sweep_date FROM street_sweeping"):
        s.setdefault((r["ward"], r["section"]), set()).add(r["sweep_date"])
    return s

def row_features(ci, cj, d: date, density, nbr, ward_sec, sweeps):
    lat, lon = C.cell_center(ci, cj)
    ds, nxt = d.isoformat(), (d + timedelta(days=1)).isoformat()
    sw = sweeps.get(ward_sec, set()) if ward_sec else set()
    return [lat, lon, d.weekday(), d.month, d.day, density, nbr, ward_sec[0] if ward_sec else 0,
            int(ds in sw), int(nxt in sw)]

def neighbor_sum(cnt: dict, ci, cj):
    return sum(cnt.get((ci + a, cj + b), 0) for a in (-1, 0, 1) for b in (-1, 0, 1) if (a, b) != (0, 0))

def build_panel(ev: pd.DataFrame, days: list, train_days: int, zones, sweeps):
    """Returns X, y_binary, y_count, is_train_row, cell_day_counts. Density features use TRAIN days only
    (leave-one-out for training rows) so nothing from the holdout period leaks into the features."""
    train = set(d.isoformat() for d in days[:train_days])
    tr = ev[ev.relocated_date.isin(train)]
    cnt = tr.groupby(["cell_i", "cell_j"]).relocated_date.nunique().to_dict()
    active = list(cnt)
    ws = {c: zones.lookup(*C.cell_center(*c)) for c in active}
    counts = ev.groupby(["cell_i", "cell_j", "relocated_date"]).size().to_dict()
    X, y, yc, when = [], [], [], []
    for d in days:
        ds, in_train = d.isoformat(), d.isoformat() in train
        for (ci, cj) in active:
            n = counts.get((ci, cj, ds), 0); lab = int(n > 0)
            own = (cnt[(ci, cj)] - (lab if in_train else 0)) / max(train_days - (1 if in_train else 0), 1)
            nb = neighbor_sum(cnt, ci, cj) / max(train_days, 1)
            X.append(row_features(ci, cj, d, own, nb, ws[(ci, cj)], sweeps)); y.append(lab); yc.append(n); when.append(in_train)
    return np.array(X, float), np.array(y), np.array(yc, float), np.array(when), cnt

def make_models():
    return (HistGradientBoostingClassifier(max_depth=5, learning_rate=0.08, max_iter=250, l2_regularization=1.0, random_state=42),
            HistGradientBoostingRegressor(loss="poisson", max_depth=5, learning_rate=0.08, max_iter=250, l2_regularization=1.0, random_state=42))

def evaluate(X, y, yc, is_train):
    clf, reg = make_models()
    clf.fit(X[is_train], y[is_train]); reg.fit(X[is_train], yc[is_train])
    p, yt = clf.predict_proba(X[~is_train])[:, 1], y[~is_train]
    mu, ct = np.clip(reg.predict(X[~is_train]), 1e-6, None), yc[~is_train]
    base_p = np.full_like(p, y[is_train].mean()); base_mu = np.full_like(mu, max(yc[is_train].mean(), 1e-6))
    k = max(int(0.1 * len(p)), 1); top = np.argsort(-p)[:k]
    return {"classifier": {
                "roc_auc": float(roc_auc_score(yt, p)) if yt.min() != yt.max() else None,
                "pr_auc": float(average_precision_score(yt, p)), "pr_auc_baseline": float(yt.mean()),
                "brier": float(brier_score_loss(yt, p)), "brier_baseline": float(brier_score_loss(yt, base_p)),
                "top_decile_hit_rate": float(yt[top].mean()), "top_decile_lift": float(yt[top].mean() / yt.mean()) if yt.mean() else None},
            "regressor": {
                "mae": float(mean_absolute_error(ct, mu)), "mae_baseline": float(mean_absolute_error(ct, base_mu)),
                "poisson_deviance": float(mean_poisson_deviance(ct, mu)), "poisson_deviance_baseline": float(mean_poisson_deviance(ct, base_mu))}}

def main():
    conn = C.connect()
    ev = pd.read_sql("""SELECT relocated_date, cell_i, cell_j FROM relocated_vehicles
                        WHERE cell_i IS NOT NULL AND relocated_date IS NOT NULL""", conn)
    if ev.empty:
        raise SystemExit("No relocation rows with coordinates. Run data_pipeline.py first.")
    days_all = sorted(pd.to_datetime(ev.relocated_date).dt.date.unique())
    if len(days_all) < 20:
        raise SystemExit("Need >= 20 days of relocation history; run data_pipeline.py (the daily cron accumulates more).")
    days = [days_all[0] + timedelta(days=i) for i in range((days_all[-1] - days_all[0]).days + 1)]
    cut = int(len(days) * 0.75)
    zones, sweeps = C.ZoneIndex(conn), sweep_sets(conn)
    if not zones.items:
        print("WARNING: no sweeping zones loaded - ward/sweep features will be 0.")
    print(f"{len(ev):,} relocations over {len(days)} days; building panel...")
    X, y, yc, is_train, _ = build_panel(ev, days, cut, zones, sweeps)
    m = evaluate(X, y, yc, is_train)
    m.update({"n_train_rows": int(is_train.sum()), "n_test_rows": int((~is_train).sum()), "test_positive_rate": float(y[~is_train].mean()),
              "train_days": cut, "test_days": len(days) - cut, "features": FEATURES, "n_events": int(len(ev)),
              "date_range": [days[0].isoformat(), days[-1].isoformat()]})
    X2, y2, yc2, _, cnt2 = build_panel(ev, days, len(days), zones, sweeps)  # refit on all days for deployment
    clf, reg = make_models(); clf.fit(X2, y2); reg.fit(X2, yc2)
    bundle = {"model": clf, "reg": reg, "cnt": cnt2, "n_days": len(days), "base_rate": float(y2.mean()), "features": FEATURES}
    try:
        joblib.dump(bundle, C.MODEL_PATH); C.METRICS_PATH.write_text(json.dumps(m, indent=2))
    except OSError as e:  # read-only server disk: keep the model in memory
        print("could not save model files:", e)
    print(json.dumps(m, indent=2))
    return bundle

if __name__ == "__main__":
    main()
