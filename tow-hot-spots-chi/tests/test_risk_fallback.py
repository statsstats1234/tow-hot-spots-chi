import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import common as C, risk

def test_bad_model_file_does_not_crash(tmp_path, monkeypatch):
    bad = tmp_path / "model.joblib"; bad.write_bytes(b"not a real pickle")
    monkeypatch.setattr(C, "MODEL_PATH", bad)
    monkeypatch.setattr(C, "DB_PATH", tmp_path / "x.db")
    monkeypatch.setattr(risk, "_bundle", None); monkeypatch.setattr(risk, "_tried_training", False)
    assert risk.load() is None
    assert risk.ensure() is None          # no data to retrain on -> graceful None, no exception
