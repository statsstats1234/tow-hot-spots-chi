"""Fetch fresh City of Chicago data (SODA), clean it, and upsert into SQLite.

Usage:  python data_pipeline.py            # live refresh (accumulates history)
        python data_pipeline.py --check    # print live column names for each dataset
        python data_pipeline.py --offline  # rebuild DB from data/cache/*.csv (demo fallback)
"""
from __future__ import annotations
import argparse, csv, hashlib, json, os, re, sys
from datetime import datetime, timezone
import requests
import common as C

TOKEN = os.environ.get("SODA_APP_TOKEN")  # optional, raises rate limits

def fetch(dsid: str, page: int = 50000) -> list[dict]:
    hdr = {"X-App-Token": TOKEN} if TOKEN else {}
    rows, off = [], 0
    while True:
        r = requests.get(f"{C.DOMAIN}/resource/{dsid}.json", headers=hdr, timeout=90,
                         params={"$limit": page, "$offset": off, "$order": ":id"})
        r.raise_for_status()
        batch = r.json()
        rows += batch
        if len(batch) < page:
            return rows
        off += page

def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None

def _date(s):
    """-> (YYYY-MM-DD, hour or None)"""
    if not s:
        return None, None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", ""))
        return d.strftime("%Y-%m-%d"), (d.hour if (d.hour or d.minute) else None)
    except ValueError:
        return None, None

def _s(x):
    return re.sub(r"\s+", " ", str(x or "")).strip().upper()

def clean_towed(rows):
    out = []
    for r in rows:
        d, _ = _date(r.get("tow_date"))
        inv = str(r.get("inventory_number") or "").strip() or hashlib.sha1(json.dumps(r, sort_keys=True).encode()).hexdigest()[:16]
        out.append((inv, d, _s(r.get("make")), _s(r.get("model")), _s(r.get("style")), _s(r.get("color")),
                    _s(r.get("plate")), C.norm_plate(r.get("plate")), _s(r.get("state")),
                    C.clean_street(r.get("towed_to_address")), str(r.get("tow_facility_phone") or "").strip()))
    return out

def clean_relocated(rows):
    out = []
    for r in rows:
        d, h = _date(r.get("relocated_date"))
        frm = " ".join(filter(None, [str(r.get("relocated_from_address_number") or ""),
                                     str(r.get("relocated_from_street_direction") or ""),
                                     str(r.get("relocated_from_street") or "")]))
        to = " ".join(filter(None, [str(r.get("relocated_to_address_number") or ""),
                                    str(r.get("relocated_to_street_direction") or ""),
                                    str(r.get("relocated_to_street") or "")]))
        lat, lon = _f(r.get("relocated_from_latitude")), _f(r.get("relocated_from_longitude"))
        ci, cj = C.cell_of(lat, lon) if lat and lon else (None, None)
        key = "|".join(map(str, [d, C.norm_plate(r.get("plate")), frm, to]))
        out.append((hashlib.sha1(key.encode()).hexdigest()[:20], d, h, _s(r.get("relocated_reason")),
                    _s(r.get("make")), _s(r.get("color")), _s(r.get("plate")), C.norm_plate(r.get("plate")),
                    _s(r.get("state")), C.clean_street(frm), C.clean_street(r.get("relocated_from_street")),
                    lat, lon, C.clean_street(to), _f(r.get("relocated_to_latitude")),
                    _f(r.get("relocated_to_longitude")), ci, cj))
    return out

_MONTHS = {m: i for i, m in enumerate(["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST",
                                         "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"], 1)}

def clean_schedule(rows, year=2026):
    """Tolerates column variants: ward/section (or a combined ward_section), month_number (or month_name)."""
    out = set()
    for r in rows:
        try:
            ward, sec = r.get("ward"), r.get("section")
            if ward is None or sec is None:
                nums = re.findall(r"\d+", str(r.get("ward_section") or r.get("ward_section_concatenated") or ""))
                ward, sec = nums[0], nums[1]
            ward, sec = int(float(ward)), int(float(sec))
            mon = r.get("month_number")
            mon = int(float(mon)) if mon not in (None, "") else _MONTHS[str(r.get("month_name", "")).strip().upper()]
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        for day in re.findall(r"\d+", str(r.get("dates") or "")):
            try:
                out.add((ward, sec, datetime(year, mon, int(day)).strftime("%Y-%m-%d")))
            except ValueError:
                pass
    return sorted(out)

def clean_zones(rows):
    out = []
    for r in rows:
        geom = None
        for v in r.values():
            if isinstance(v, str) and v.startswith("{") and "coordinates" in v:
                try: v = json.loads(v)
                except ValueError: continue
            if isinstance(v, dict) and "coordinates" in v:
                geom = v; break
        try:
            out.append((int(r["ward"]), int(r["section"]), json.dumps(geom)))
        except (KeyError, TypeError, ValueError):
            continue
    return out

# Source: chicago.gov > Auto Pound Locations (Central, O'Hare, #2 103rd & Doty, #6 Sacramento are open 24/7/365).
KNOWN_LOTS = [("WACKER", "Central Auto Pound (Lower Wacker)", "Open 24 hours, 365 days a year"),
              ("DOTY", "Auto Pound #2 / #1S (103rd & Doty)", "Open 24 hours, 365 days a year"),
              ("SACRAMENTO", "Auto Pound #6 (Sacramento)", "Open 24 hours, 365 days a year"),
              ("MANNHEIM", "O'Hare Airport Auto Pound", "Open 24 hours, 365 days a year"),
              ("BESSIE", "O'Hare Airport Auto Pound", "Open 24 hours, 365 days a year"),
              ("W GRAND", "Auto Pound #4 (Chicago Police)", "Open 24 hours, 365 days a year")]

def build_facilities(conn):
    """Lot address + phone come from the towed dataset; names/hours from KNOWN_LOTS (chicago.gov) or data/impound_hours.csv."""
    hours = {}
    p = C.ROOT / "data" / "impound_hours.csv"
    if p.exists():
        for r in csv.DictReader(p.open()):
            hours[C.clean_street(r["address"])] = r["hours"]
    rows = conn.execute("""SELECT facility_address, facility_phone, COUNT(*) n FROM towed_vehicles
        WHERE facility_address<>'' GROUP BY 1,2 ORDER BY n DESC""").fetchall()
    seen = {}
    for r in rows:
        seen.setdefault(r["facility_address"], r["facility_phone"])
    out = []
    for a, ph in seen.items():
        name, hrs = a.title(), "Call 311 to confirm hours"
        for key, nm, h in KNOWN_LOTS:
            if key in a:
                name, hrs = f"{nm} - {a.title()}", h
                break
        out.append((a, name, ph, hours.get(a, hrs)))
    conn.executemany("INSERT OR REPLACE INTO impound_facilities VALUES(?,?,?,?)", out)

def _write_cache(name, rows):
    C.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    keys = sorted({k for r in rows for k in r})
    flat = [{k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in r.items()} for r in rows]
    with (C.CACHE_DIR / f"{name}.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(flat)

def _read_cache(name):
    p = C.CACHE_DIR / f"{name}.csv"
    return list(csv.DictReader(p.open())) if p.exists() else []

def run(offline: bool = False) -> dict:
    """Refresh everything. Towed/relocated are UPSERTED so history accumulates beyond the portal's 90-day window."""
    src = {}
    for name, key in [("towed", "towed"), ("relocated", "relocated"),
                      ("sweep_schedule", "sweep_schedule"), ("sweep_zones", "sweep_zones")]:
        if offline:
            src[name] = _read_cache(name)
        else:
            src[name] = fetch(C.DATASETS[key])
            _write_cache(name, src[name])
    conn = C.connect()
    with conn:
        conn.executemany("INSERT OR REPLACE INTO towed_vehicles VALUES(?,?,?,?,?,?,?,?,?,?,?)", clean_towed(src["towed"]))
        conn.executemany("INSERT OR REPLACE INTO relocated_vehicles VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", clean_relocated(src["relocated"]))
        if src["sweep_schedule"]:
            conn.execute("DELETE FROM street_sweeping")
            conn.executemany("INSERT OR REPLACE INTO street_sweeping VALUES(?,?,?)", clean_schedule(src["sweep_schedule"]))
        if src["sweep_zones"]:
            conn.execute("DELETE FROM street_sweeping_zones")
            conn.executemany("INSERT OR REPLACE INTO street_sweeping_zones VALUES(?,?,?)", clean_zones(src["sweep_zones"]))
        build_facilities(conn)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        conn.execute("INSERT OR REPLACE INTO meta VALUES('last_updated', ?)", (stamp,))
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("towed_vehicles", "relocated_vehicles", "street_sweeping", "street_sweeping_zones", "impound_facilities")}
    conn.close()
    return {"last_updated": stamp, **counts}

def check():
    for k, d in C.DATASETS.items():
        r = requests.get(f"{C.DOMAIN}/resource/{d}.json", params={"$limit": 1}, timeout=60); r.raise_for_status()
        print(k, d, sorted(r.json()[0].keys()) if r.json() else "EMPTY")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--check", action="store_true"); ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    check() if a.check else print(run(offline=a.offline))
