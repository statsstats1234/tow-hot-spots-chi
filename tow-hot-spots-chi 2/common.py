"""Shared helpers: DB schema/connection, plate + street cleaning, grid cells, zone lookup."""
from __future__ import annotations
import json, math, os, re, sqlite3
from pathlib import Path

ROOT = Path(__file__).parent
DB_PATH = Path(os.environ.get("TOW_DB", ROOT / "tow_hotspots.db"))
MODEL_PATH = ROOT / "model.joblib"
METRICS_PATH = ROOT / "model_metrics.json"
CACHE_DIR = ROOT / "data" / "cache"
DOMAIN = "https://data.cityofchicago.org"
DATASETS = {  # verified via Chicago Data Portal catalog
    "towed": "ygr5-vcbg",
    "relocated": "5k2z-suxx",
    "sweep_schedule": "u5ai-3efk",   # Street Sweeping Schedule - 2026
    "sweep_zones": "2r7q-emq3",      # Street Sweeping Zones - 2026
}
GRID = 0.005  # degrees (~550 m north-south) per risk cell

SCHEMA = """
CREATE TABLE IF NOT EXISTS towed_vehicles(
  inventory_number TEXT PRIMARY KEY, tow_date TEXT, make TEXT, model TEXT, style TEXT,
  color TEXT, plate TEXT, plate_norm TEXT, state TEXT, facility_address TEXT, facility_phone TEXT);
CREATE TABLE IF NOT EXISTS relocated_vehicles(
  record_id TEXT PRIMARY KEY, relocated_date TEXT, relocated_hour INTEGER, reason TEXT,
  make TEXT, color TEXT, plate TEXT, plate_norm TEXT, state TEXT,
  from_address TEXT, from_street TEXT, from_lat REAL, from_lon REAL,
  to_address TEXT, to_lat REAL, to_lon REAL, cell_i INTEGER, cell_j INTEGER);
CREATE TABLE IF NOT EXISTS street_sweeping(ward INTEGER, section INTEGER, sweep_date TEXT,
  PRIMARY KEY(ward, section, sweep_date));
CREATE TABLE IF NOT EXISTS street_sweeping_zones(ward INTEGER, section INTEGER, geom_json TEXT,
  PRIMARY KEY(ward, section));
CREATE TABLE IF NOT EXISTS impound_facilities(address TEXT PRIMARY KEY, name TEXT, phone TEXT, hours TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS subscriptions(id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, created TEXT,
  consent INTEGER NOT NULL, email TEXT, phone TEXT, discord_webhook TEXT, slack_webhook TEXT, telegram_chat_id TEXT,
  ward INTEGER, section INTEGER, plate_norm TEXT);
CREATE TABLE IF NOT EXISTS notified(sub_id INTEGER, key TEXT, PRIMARY KEY(sub_id, key));
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, name TEXT, rating INTEGER,
  message TEXT, permission_to_quote INTEGER);
CREATE INDEX IF NOT EXISTS ix_tow_plate ON towed_vehicles(plate_norm);
CREATE INDEX IF NOT EXISTS ix_tow_date ON towed_vehicles(tow_date);
CREATE INDEX IF NOT EXISTS ix_tow_make ON towed_vehicles(make, color);
CREATE INDEX IF NOT EXISTS ix_rel_plate ON relocated_vehicles(plate_norm);
CREATE INDEX IF NOT EXISTS ix_rel_date ON relocated_vehicles(relocated_date);
CREATE INDEX IF NOT EXISTS ix_rel_cell ON relocated_vehicles(cell_i, cell_j);
CREATE INDEX IF NOT EXISTS ix_sweep_date ON street_sweeping(sweep_date);
CREATE INDEX IF NOT EXISTS ix_sweep_ward ON street_sweeping(ward, section);
"""

def connect(path: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn

def norm_plate(s) -> str:
    """Case-insensitive, strips spaces/dashes/punctuation."""
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())

_SUFFIX = {"STREET": "ST", "AVENUE": "AVE", "BOULEVARD": "BLVD", "DRIVE": "DR", "ROAD": "RD",
           "PLACE": "PL", "COURT": "CT", "PARKWAY": "PKWY", "NORTH": "N", "SOUTH": "S",
           "EAST": "E", "WEST": "W"}

def clean_street(s) -> str:
    toks = re.sub(r"[^A-Z0-9 ]", " ", str(s or "").upper()).split()
    return " ".join(_SUFFIX.get(t, t) for t in toks)

def cell_of(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lat / GRID), math.floor(lon / GRID)

def cell_center(i: int, j: int) -> tuple[float, float]:
    return (i + 0.5) * GRID, (j + 0.5) * GRID

class ZoneIndex:
    """Point-in-polygon lookup of (ward, section) from the Street Sweeping Zones layer."""
    def __init__(self, conn: sqlite3.Connection):
        from shapely.geometry import shape
        from shapely.prepared import prep
        self.items = []
        for r in conn.execute("SELECT ward, section, geom_json FROM street_sweeping_zones"):
            try:
                g = shape(json.loads(r["geom_json"]))
                self.items.append((r["ward"], r["section"], g.bounds, prep(g)))
            except Exception:
                continue

    def lookup(self, lat: float, lon: float):
        from shapely.geometry import Point
        p = Point(lon, lat)
        for ward, section, (x0, y0, x1, y1), pg in self.items:
            if x0 <= lon <= x1 and y0 <= lat <= y1 and pg.contains(p):
                return ward, section
        return None
