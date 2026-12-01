"""Tow Hot Spots Chi - Chicago Parking & Towing Risk Checker (Streamlit)."""
from __future__ import annotations
from datetime import date, timedelta
import pandas as pd, plotly.express as px, pydeck as pdk, requests, streamlit as st
import json, os, common as C, data_pipeline as P, notify, risk
from train_model import sweep_sets, FEATURES

st.set_page_config(page_title="Tow Hot Spots Chi", page_icon="🚗", layout="wide")

@st.cache_resource
def conn():
    c = C.connect(); c.row_factory = __import__("sqlite3").Row; return c

@st.cache_data(show_spinner=False, ttl=3600)
def geocode(addr: str):
    """US Census geocoder first, Nominatim (OSM) fallback. Returns (lat, lon, matched) or None."""
    q = addr if "chicago" in addr.lower() else f"{addr}, Chicago, IL"
    try:
        r = requests.get("https://geocoding.geo.census.gov/geocoder/locations/onelineaddress",
                         params={"address": q, "benchmark": "Public_AR_Current", "format": "json"}, timeout=15).json()
        m = r["result"]["addressMatches"]
        if m:
            return m[0]["coordinates"]["y"], m[0]["coordinates"]["x"], m[0]["matchedAddress"]
    except Exception:
        pass
    try:
        r = requests.get("https://nominatim.openstreetmap.org/search", params={"q": q, "format": "json", "limit": 1},
                         headers={"User-Agent": "TowHotSpotsChi-COMP150/1.0"}, timeout=15).json()
        if r:
            return float(r[0]["lat"]), float(r[0]["lon"]), r[0]["display_name"]
    except Exception:
        pass
    return None

def _api_url():
    url = os.environ.get("API_URL", "")
    if not url:
        try:
            url = st.secrets.get("API_URL", "")
        except Exception:  # no secrets file locally
            url = ""
    return url.rstrip("/")

API_URL = _api_url()

def api(method, path, **kw):
    """Call our back-end service; returns parsed JSON or None (caller falls back to local code)."""
    if not API_URL:
        return None
    try:
        r = requests.request(method, API_URL + path, timeout=20, **kw); r.raise_for_status(); return r.json()
    except Exception:
        return None

def q(sql, params=()):
    return pd.read_sql_query(sql, conn(), params=params)

# ---------- header ----------
st.title("🚗 Tow Hot Spots Chi")
st.caption("Chicago Parking & Towing Risk Checker")
@st.cache_resource(show_spinner="First start: downloading live Chicago data (about a minute)...")
def bootstrap():
    """If the database is empty (fresh server), pull the data once."""
    n = conn().execute("SELECT COUNT(*) FROM relocated_vehicles").fetchone()[0]
    if n == 0:
        for offline in (False, True):
            try:
                P.run(offline=offline); break
            except Exception as e:
                print("bootstrap failed:", e)
    return True

bootstrap()
meta = q("SELECT value FROM meta WHERE key='last_updated'")
STAMP = meta.value[0] if len(meta) else ""

@st.cache_resource(show_spinner="Preparing the risk model for this server (one-time, can take a minute or two)...")
def ready_model(stamp):
    return risk.ensure() is not None

@st.cache_resource(show_spinner="Loading sweeping zones...")
def ctx(stamp):
    c = conn()
    return C.ZoneIndex(c), sweep_sets(c)
c1, c2 = st.columns([3, 1])
c1.caption(f"Live City of Chicago data last updated: **{meta.value[0] if len(meta) else 'never (run Refresh)'}**")
if c2.button("🔄 Refresh Live City Data"):
    with st.spinner("Pulling the latest records from the Chicago Data Portal..."):
        try:
            st.success(f"Refreshed: {P.run()}"); st.cache_data.clear(); st.rerun()
        except Exception as e:
            st.error(f"Live refresh failed ({e}). Showing last saved data.")

if "screen" not in st.session_state:
    st.session_state.screen = "home"
go = lambda s: st.session_state.update(screen=s)

# ---------- Screen 1 ----------
if st.session_state.screen == "home":
    a, b = st.columns(2)
    with a, st.container(border=True):
        st.subheader("Where are you planning to park?")
        st.text_input("Street address, block, or neighborhood", key="addr", placeholder="e.g. 1200 N Milwaukee Ave")
        st.number_input("Ward (optional, 1-50)", 0, 50, 0, key="ward_in", help="0 = detect from address")
        st.date_input("Parking date", date.today(), key="pdate")
        st.button("Check Towing Activity", type="primary", on_click=go, args=("activity",))
    with b, st.container(border=True):
        st.subheader("Did you already get towed?")
        st.text_input("License plate", key="plate", placeholder="e.g. AB 12345")
        st.button("Find My Towed Vehicle", type="primary", on_click=go, args=("find",))
    c_a, c_b = st.columns(2)
    c_a.button("🔔 Get alerts & give feedback", on_click=go, args=("alerts",))
    c_b.button("📊 Model & data sources", on_click=go, args=("model",))
    st.caption("Public RSS feed of daily hot spots: `<API_URL>/feed.xml` · [Privacy policy](https://github.com/statsstats1234/tow-hot-spots-chi/blob/main/PRIVACY.md)")

# ---------- Screen 2 ----------
elif st.session_state.screen == "activity":
    st.button("← Back", on_click=go, args=("home",))
    addr, d = st.session_state.get("addr", ""), st.session_state.get("pdate", date.today())
    ward = st.session_state.get("ward_in", 0) or None
    geo = geocode(addr) if addr.strip() else None
    section = None
    zones, sweeps = ctx(STAMP)
    if geo:
        lat, lon, matched = geo
        st.success(f"Matched: {matched}")
        ws = zones.lookup(lat, lon)
        if ws:
            ward, section = ws
    elif addr.strip():
        st.warning("Couldn't geocode that address - showing citywide patterns" + (" and your ward's sweeping dates." if ward else "."))
    lat = lon = None
    if geo: lat, lon, _ = geo

    # -- risk score
    if lat is not None:
        ready_model(STAMP)
        res = api("GET", "/risk", params={"lat": lat, "lon": lon, "on": d.isoformat()}) or risk.score(lat, lon, d, zones, sweeps)
        if res:
            icon = {"HIGH": "🔴", "MODERATE": "🟠", "LOW": "🟢"}[res["tier"]]
            st.metric(f"{icon} Predicted tow-risk on {d:%a %b %d}", f"{res['tier']}  ({res['probability']:.0%})",
                      f"{res['x_base']:.1f}x the typical active-block rate", delta_color="off")
            if res.get("expected_count") is not None:
                st.write(f"Expected recorded relocations in this ~½ km cell that day: **{res['expected_count']:.2f}**")
            st.caption("Model estimate of the chance at least one recorded relocation tow happens within ~½ km that day. See model_metrics.json.")
        else:
            st.info("Risk model not trained yet - run `python train_model.py`.")

    # -- sweeping
    st.subheader("🧹 2026 Street Sweeping")
    if ward:
        sw = q("""SELECT section, sweep_date FROM street_sweeping WHERE ward=? AND sweep_date>=? AND (? IS NULL OR section=?)
                  ORDER BY sweep_date LIMIT 12""", (ward, str(d - timedelta(days=0)), section, section))
        if len(sw):
            first = pd.to_datetime(sw.sweep_date[0]).date()
            if first == d: st.error(f"⚠️ Ward {ward} sweeping is scheduled for {d:%b %d} - no parking during posted hours.")
            elif first == d + timedelta(days=1): st.warning(f"⚠️ Ward {ward} sweeping is scheduled tomorrow ({first:%b %d}).")
            else: st.info(f"Next Ward {ward} sweeping date: {first:%a %b %d, %Y}.")
            st.dataframe(sw.rename(columns={"section": "Section", "sweep_date": "Date"}), hide_index=True)
        else:
            st.write("No remaining 2026 sweeping dates found for this ward/section.")
    else:
        st.write("Enter an address (or a ward) to see sweeping dates.")

    # -- historical tows
    st.subheader("📍 Recorded relocations near this location")
    ev = q("SELECT * FROM relocated_vehicles WHERE from_lat IS NOT NULL")
    if lat is not None:
        ci, cj = C.cell_of(lat, lon)
        near = ev[(ev.cell_i.sub(ci).abs() <= 2) & (ev.cell_j.sub(cj).abs() <= 2)]
        scope = "within ~1 mile"
    else:
        near, scope = ev, "citywide"
    st.write(f"**{len(near)}** relocation records {scope} in the stored history.")
    if len(near):
        layers = [pdk.Layer("HeatmapLayer", near, get_position="[from_lon, from_lat]", radius_pixels=40)]
        if lat is not None:
            layers.append(pdk.Layer("ScatterplotLayer", pd.DataFrame({"lat": [lat], "lon": [lon]}),
                                    get_position="[lon, lat]", get_radius=60, get_fill_color=[220, 30, 30]))
        st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(
            latitude=lat or 41.8781, longitude=lon or -87.6298, zoom=13 if lat else 10)))
        st.caption("Takeaway: brighter areas are where more vehicles were relocated; the red dot is your search location.")
        ev2 = near.assign(dow=pd.to_datetime(near.relocated_date).dt.day_name())
        order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        by_dow = ev2.dow.value_counts().reindex(order).fillna(0).reset_index(); by_dow.columns = ["Day of week", "Relocations"]
        st.plotly_chart(px.bar(by_dow, x="Day of week", y="Relocations", title=f"Relocations by day of week ({scope})"))
        st.caption(f"Takeaway: {by_dow.sort_values('Relocations').iloc[-1]['Day of week']} has the most recorded relocations {scope}.")
        if near.relocated_hour.notna().any():
            h = near.relocated_hour.dropna().astype(int).value_counts().sort_index().reset_index(); h.columns = ["Hour", "Relocations"]
            st.plotly_chart(px.bar(h, x="Hour", y="Relocations", title="Relocations by hour of day"))
            st.caption(f"Takeaway: relocations peak around {int(h.sort_values('Relocations').iloc[-1]['Hour'])}:00.")
        mk = near.make.replace("", pd.NA).dropna().value_counts().head(8).reset_index(); mk.columns = ["Make", "Relocations"]
        if len(mk):
            st.plotly_chart(px.bar(mk, x="Make", y="Relocations", title="Top relocated makes"))
            st.caption(f"Takeaway: {mk.Make[0].title()} is the most frequently relocated make here.")
        col = near.color.replace("", pd.NA).dropna().value_counts().head(8).reset_index(); col.columns = ["Color", "Relocations"]
        if len(col):
            st.plotly_chart(px.bar(col, x="Color", y="Relocations", title="Top relocated colors"))
            st.caption(f"Takeaway: {col.Color[0].title()} vehicles are relocated most often here.")
        rs = near.reason.replace("", pd.NA).dropna().value_counts().head(6).reset_index(); rs.columns = ["Reason", "Relocations"]
        if len(rs):
            st.plotly_chart(px.bar(rs, x="Relocations", y="Reason", orientation="h", title="Why vehicles were relocated"))
            st.caption(f"Takeaway: '{rs.Reason[0].title()}' is the leading reason for relocation here.")
    st.caption("Note: the City's Towed Vehicles dataset records only where a car was taken (the impound lot), not where it was towed from, so street-level hotspots come from the Relocated Vehicles dataset.")

# ---------- Screen 4: alerts + feedback ----------
elif st.session_state.screen == "alerts":
    st.button("← Back", on_click=go, args=("home",))
    st.header("🔔 Alerts")
    st.write("Get a heads-up the evening before street sweeping in your ward, or when your plate shows up in the City's towed/relocated lists. "
             "We store only what you enter, use it only for these alerts, and you can delete it anytime (see Privacy Policy).")
    with st.form("sub"):
        em, ph = st.text_input("Email (optional)"), st.text_input("Mobile for SMS, e.g. +13125550123 (optional)")
        dc, tg = st.text_input("Discord webhook URL (optional)"), st.text_input("Telegram chat ID (optional)")
        sl = st.text_input("Slack webhook URL (optional)")
        wd, pl2 = st.number_input("Ward (1-50, 0 = none)", 0, 50, 0), st.text_input("License plate to watch (optional)")
        ok = st.checkbox("I agree to receive these alerts and to the Privacy Policy.")
        if st.form_submit_button("Subscribe"):
            body = dict(consent=ok, email=em or None, phone=ph or None, discord_webhook=dc or None, slack_webhook=sl or None, telegram_chat_id=tg or None,
                        ward=wd or None, plate=pl2 or None)
            if not ok: st.error("Please check the consent box.")
            elif not any([em, ph, dc, sl, tg]) or not (wd or pl2): st.error("Add at least one contact method and a ward or plate.")
            else:
                j = api("POST", "/subscribe", json=body)
                if j is None and not API_URL:
                    j = {"unsubscribe_token": notify.add_subscription(C.connect(), **{k: v for k, v in body.items() if k != "plate"}, plate=pl2)}
                st.success(f"Subscribed. Keep this code to unsubscribe: {j['unsubscribe_token']}") if j else st.error("Couldn't subscribe right now.")
    tok = st.text_input("Unsubscribe code")
    if st.button("Delete my subscription") and tok:
        j = api("POST", f"/unsubscribe/{tok}") or ({"removed": notify.unsubscribe(C.connect(), tok)} if not API_URL else None)
        st.info("Deleted." if j and j.get("removed") else "Code not found.")
    st.divider(); st.subheader("Feedback")
    with st.form("fb"):
        nm, rt = st.text_input("Name or initials (optional)"), st.slider("How useful was it?", 1, 5, 4)
        msg, pq = st.text_area("What did you think?"), st.checkbox("You may quote me (with my name/initials) in the class presentation.")
        if st.form_submit_button("Send feedback") and msg.strip():
            body = dict(name=nm or None, rating=rt, message=msg, permission_to_quote=pq)
            if api("POST", "/feedback", json=body) is None and not API_URL:
                with conn() as cx: cx.execute("INSERT INTO feedback(created,name,rating,message,permission_to_quote) VALUES(datetime('now'),?,?,?,?)", (nm, rt, msg, int(pq)))
            st.success("Thanks!")

# ---------- Model & data ----------
elif st.session_state.screen == "model":
    st.button("← Back", on_click=go, args=("home",))
    st.header("📊 Model & data sources")
    counts = {t: q(f"SELECT COUNT(*) n FROM {t}").n[0] for t in ("towed_vehicles", "relocated_vehicles", "street_sweeping", "street_sweeping_zones", "impound_facilities")}
    st.write("**Live data from the City of Chicago Data Portal (SODA API)**, refreshed daily by GitHub Actions and on demand:")
    st.dataframe(pd.DataFrame({"Dataset": ["Towed Vehicles", "Relocated Vehicles", "Street Sweeping Schedule 2026", "Street Sweeping Zones 2026"],
                               "ID": [C.DATASETS[k] for k in ("towed", "relocated", "sweep_schedule", "sweep_zones")],
                               "Rows stored": [counts["towed_vehicles"], counts["relocated_vehicles"], counts["street_sweeping"], counts["street_sweeping_zones"]]}), hide_index=True)
    st.caption(f"Last updated: {STAMP or 'never'}. Stored in SQLite (tow_hotspots.db) and queried with parameterized SQL.")
    if C.METRICS_PATH.exists():
        m = json.loads(C.METRICS_PATH.read_text()); cl, rg = m["classifier"], m["regressor"]
        st.subheader("Risk model (gradient boosting, time-based holdout)")
        st.write(f"Trained on {m['train_days']} days, tested on the next {m['test_days']} days, {len(m['features'])} input features: {', '.join(m['features'])}.")
        a, b, c = st.columns(3)
        a.metric("Classifier ROC-AUC", f"{cl['roc_auc']:.3f}" if cl["roc_auc"] else "n/a", "0.5 = coin flip", delta_color="off")
        b.metric("Top-10% hit rate", f"{cl['top_decile_hit_rate']:.1%}", f"{cl['top_decile_lift']:.1f}x base rate", delta_color="off")
        c.metric("PR-AUC", f"{cl['pr_auc']:.3f}", f"baseline {cl['pr_auc_baseline']:.3f}", delta_color="off")
        d1, d2 = st.columns(2)
        d1.metric("Count model MAE", f"{rg['mae']:.4f}", f"baseline {rg['mae_baseline']:.4f}", delta_color="off")
        d2.metric("Poisson deviance", f"{rg['poisson_deviance']:.4f}", f"baseline {rg['poisson_deviance_baseline']:.4f}", delta_color="off")
        st.caption("Takeaway: the model ranks block-days far better than chance; lower MAE/deviance than the baseline means it also predicts how many relocations to expect.")
    else:
        st.info("Model not trained yet - run `python train_model.py`.")
    st.caption("Limitations: only City-towed/relocated vehicles are recorded (not private tows); the portal keeps ~90 days, so history grows with each daily refresh; scores estimate area-level risk, not the chance your car is towed.")

# ---------- Screen 3 ----------
elif st.session_state.screen == "find":
    st.button("← Back", on_click=go, args=("home",))
    st.header("Find My Towed Vehicle")
    pl = C.norm_plate(st.text_input("License plate", st.session_state.get("plate", "")))
    def facility(addr):
        f = q("SELECT * FROM impound_facilities WHERE address=?", (addr,))
        return f.iloc[0] if len(f) else None
    shown = False
    if pl:
        j = api("GET", f"/plate/{pl}")
        if j is not None:
            t, r = pd.DataFrame(j["towed"]), pd.DataFrame(j["relocated"])
        else:
            t = q("SELECT * FROM towed_vehicles WHERE plate_norm=? ORDER BY tow_date DESC", (pl,))
            r = q("SELECT * FROM relocated_vehicles WHERE plate_norm=? ORDER BY relocated_date DESC", (pl,))
        for _, v in t.iterrows():
            shown = True; f = facility(v.facility_address)
            with st.container(border=True):
                st.success(f"IMPOUNDED - {v.make} {v.model} ({v.color.title()}) · Plate {v.plate} ({v.state}) · Towed {v.tow_date}")
                st.write(f"**Impound lot:** {v.facility_address.title()}  \n**Phone:** {v.facility_phone or (f.phone if f is not None else 'n/a')}  \n"
                         f"**Hours:** {v.get('facility_hours') or (f.hours if f is not None else 'Call to confirm hours')}")
        for _, v in r.iterrows():
            shown = True
            with st.container(border=True):
                st.warning(f"RELOCATED (not impounded) - {v.make} ({v.color.title()}) · Plate {v.plate} ({v.state}) · {v.relocated_date}")
                st.write(f"**From:** {v.from_address.title()}  \n**Moved to:** {v.to_address.title() or 'n/a'}  \n**Reason:** {v.reason.title() or 'n/a'}")
                if pd.notna(v.to_lat): st.map(pd.DataFrame({"lat": [v.to_lat], "lon": [v.to_lon]}))
    if pl and not shown:
        st.error("No exact plate match. Plates are often misread - try filtering by details below.")
    if pl and not shown or not pl:
        with st.expander("Filter by make / color / date", expanded=bool(pl)):
            mk = st.text_input("Make (e.g. TOYOTA)").upper().strip(); co = st.text_input("Color (e.g. BLACK)").upper().strip()
            rng = st.date_input("Tow date range", (date.today() - timedelta(days=14), date.today()))
            if mk or co:
                lo, hi = (rng if isinstance(rng, tuple) and len(rng) == 2 else (rng, rng))
                res = q("""SELECT tow_date, make, model, color, plate, state, facility_address, facility_phone FROM towed_vehicles
                           WHERE (?='' OR make LIKE ?) AND (?='' OR color LIKE ?) AND tow_date BETWEEN ? AND ?
                           ORDER BY tow_date DESC LIMIT 200""", (mk, f"%{mk}%", co, f"%{co}%", str(lo), str(hi)))
                st.dataframe(res, hide_index=True); st.caption(f"{len(res)} matching impounded vehicles (max 200 shown).")
