import sys, pathlib, random
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from datetime import date, timedelta
import pandas as pd
import train_model as T

class FakeZones:
    items = [1]
    def lookup(self, lat, lon):
        return (1, 1)

def _events():
    random.seed(1); rows, d0 = [], date(2026, 9, 1)
    hot = [(8370 + i, -17530 + j) for i in range(3) for j in range(3)]
    for k in range(90):
        d = d0 + timedelta(days=k)
        for _ in range(25):
            c = random.choice(hot) if random.random() < .7 else (8360 + random.randint(0, 15), -17540 + random.randint(0, 15))
            rows.append((d.isoformat(), c[0], c[1]))
    return pd.DataFrame(rows, columns=["relocated_date", "cell_i", "cell_j"]), [d0 + timedelta(days=i) for i in range(90)]

def test_models_beat_baselines_on_holdout():
    ev, days = _events()
    X, y, yc, tr, _ = T.build_panel(ev, days, 67, FakeZones(), {(1, 1): {"2026-10-05"}})
    assert X.shape[1] == len(T.FEATURES)
    m = T.evaluate(X, y, yc, tr)
    assert m["classifier"]["roc_auc"] > 0.65
    assert m["classifier"]["top_decile_lift"] > 1.5
    assert m["regressor"]["poisson_deviance"] < m["regressor"]["poisson_deviance_baseline"]

def test_no_holdout_leakage_in_density():
    ev, days = _events()
    X, y, yc, tr, cnt = T.build_panel(ev, days, 67, FakeZones(), {})
    assert max(cnt.values()) <= 67  # density counts only use training days
