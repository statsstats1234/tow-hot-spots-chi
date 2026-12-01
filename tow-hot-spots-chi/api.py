"""Back-end service (FastAPI). The Streamlit front end calls this over HTTP (set API_URL).
Run locally: uvicorn api:app --reload"""
from __future__ import annotations
import os
from datetime import date
from typing import Optional
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
import common as C, data_pipeline as P, notify, risk
from train_model import sweep_sets

app = FastAPI(title="Tow Hot Spots Chi API", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])
_cache: dict = {}
BASE_URL = os.environ.get("PUBLIC_URL", "http://localhost:8501")

def _ctx():
    if "zones" not in _cache:
        c = C.connect(); _cache["zones"], _cache["sweeps"] = C.ZoneIndex(c), sweep_sets(c); c.close()
    return _cache["zones"], _cache["sweeps"]

def _rows(sql, params=()):
    c = C.connect()
    try: return [dict(r) for r in c.execute(sql, params).fetchall()]
    finally: c.close()

def _auth(secret):
    if not os.environ.get("CRON_SECRET") or secret != os.environ["CRON_SECRET"]:
        raise HTTPException(403, "forbidden")

@app.get("/health")
def health():
    m = _rows("SELECT value FROM meta WHERE key='last_updated'")
    return {"ok": True, "last_updated": m[0]["value"] if m else None, "model_loaded": risk.load() is not None}

@app.get("/risk")
def get_risk(lat: float, lon: float, on: Optional[date] = None):
    zones, sweeps = _ctx()
    res = risk.score(lat, lon, on or date.today(), zones, sweeps)
    if res is None:
        raise HTTPException(503, "model not trained")
    return res

@app.get("/plate/{plate}")
def plate(plate: str):
    p = C.norm_plate(plate)
    if not p: raise HTTPException(400, "empty plate")
    towed = _rows("""SELECT t.*, f.hours AS facility_hours, COALESCE(NULLIF(t.facility_phone,''), f.phone) AS contact_phone
                     FROM towed_vehicles t LEFT JOIN impound_facilities f ON f.address=t.facility_address
                     WHERE t.plate_norm=? ORDER BY t.tow_date DESC""", (p,))
    return {"towed": towed, "relocated": _rows("SELECT * FROM relocated_vehicles WHERE plate_norm=? ORDER BY relocated_date DESC", (p,))}

@app.get("/sweeping")
def sweeping(ward: int, section: Optional[int] = None, start: Optional[date] = None):
    return _rows("""SELECT section, sweep_date FROM street_sweeping WHERE ward=? AND sweep_date>=? AND (? IS NULL OR section=?)
                    ORDER BY sweep_date LIMIT 12""", (ward, str(start or date.today()), section, section))

@app.get("/hotspots")
def hotspots(days: int = 14, limit: int = 10):
    c = C.connect()
    try: return [dict(r) for r in notify.top_hotspots(c, min(days, 90), min(limit, 50))]
    finally: c.close()

@app.get("/zone")
def zone(lat: float, lon: float):
    zones, _ = _ctx(); ws = zones.lookup(lat, lon)
    return {"ward": ws[0], "section": ws[1]} if ws else {}

@app.get("/feed.xml")
def feed():
    c = C.connect()
    try: return Response(notify.build_rss(c, BASE_URL), media_type="application/rss+xml")
    finally: c.close()

class Sub(BaseModel):
    consent: bool
    email: Optional[str] = None; phone: Optional[str] = None; discord_webhook: Optional[str] = None
    slack_webhook: Optional[str] = None; telegram_chat_id: Optional[str] = None
    ward: Optional[int] = None; section: Optional[int] = None; plate: Optional[str] = None

@app.post("/subscribe")
def subscribe(s: Sub):
    if not any([s.email, s.phone, s.discord_webhook, s.slack_webhook, s.telegram_chat_id]):
        raise HTTPException(400, "give at least one contact channel")
    if not (s.ward or s.plate):
        raise HTTPException(400, "give a ward and/or plate")
    c = C.connect()
    try: return {"unsubscribe_token": notify.add_subscription(c, **s.model_dump())}
    except ValueError as e: raise HTTPException(400, str(e))
    finally: c.close()

@app.post("/unsubscribe/{token}")
def unsub(token: str):
    c = C.connect()
    try: return {"removed": notify.unsubscribe(c, token)}
    finally: c.close()

class Fb(BaseModel):
    name: Optional[str] = None; rating: Optional[int] = None; message: str; permission_to_quote: bool = False

@app.post("/feedback")
def feedback(f: Fb):
    c = C.connect()
    with c: c.execute("INSERT INTO feedback(created,name,rating,message,permission_to_quote) VALUES(datetime('now'),?,?,?,?)",
                      (f.name, f.rating, f.message[:2000], int(f.permission_to_quote)))
    c.close(); return {"ok": True}

@app.post("/admin/refresh")
def admin_refresh(x_cron_secret: str = Header(None)):
    _auth(x_cron_secret); out = P.run(); _cache.clear(); return out

@app.post("/admin/notify")
def admin_notify(x_cron_secret: str = Header(None)):
    _auth(x_cron_secret); c = C.connect()
    try: return notify.run_alerts(c)
    finally: c.close()
