import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import common as C, data_pipeline as P

def test_norm_plate():
    assert C.norm_plate(" ab-12 3 ") == "AB123"

def test_clean_street():
    assert C.clean_street("1200 north State Street") == "1200 N STATE ST"

def test_clean_schedule_expands_dates():
    rows = [{"ward": "1", "section": "2", "month_number": "4", "dates": "7, 8, 21"}]
    assert P.clean_schedule(rows) == [(1, 2, "2026-04-07"), (1, 2, "2026-04-08"), (1, 2, "2026-04-21")]

def test_cell_roundtrip():
    i, j = C.cell_of(41.8781, -87.6298)
    lat, lon = C.cell_center(i, j)
    assert abs(lat - 41.8781) < C.GRID and abs(lon + 87.6298) < C.GRID

def test_towed_and_relocated_cleaning():
    t = P.clean_towed([{"inventory_number": "9", "tow_date": "2026-11-20T00:00:00.000", "plate": "ab-123",
                        "make": "ford", "towed_to_address": "10300 S Doty Ave", "tow_facility_phone": "312-555-0100"}])
    assert t[0][7] == "AB123" and t[0][1] == "2026-11-20"
    r = P.clean_relocated([{"relocated_date": "2026-11-20T08:30:00.000", "plate": "x1",
                            "relocated_from_latitude": "41.9", "relocated_from_longitude": "-87.65"}])
    assert r[0][2] == 8 and r[0][16] is not None

def test_alerts_and_rss(tmp_path):
    from datetime import date, timedelta
    import sqlite3, notify as N
    c = C.connect(tmp_path / "t.db")
    c.execute("INSERT INTO street_sweeping VALUES(2,3,?)", ((date.today() + timedelta(days=1)).isoformat(),))
    c.commit()
    try:
        N.add_subscription(c, False, email="a@b.c", ward=2); assert False
    except ValueError:
        pass
    tok = N.add_subscription(c, True, email="a@b.c", ward=2)
    assert [k for _, k, _, _ in N.pending_alerts(c, date.today())][0].startswith("sweep:")
    assert "<rss" in N.build_rss(c)
    assert N.unsubscribe(c, tok) and not N.unsubscribe(c, tok)

def test_schedule_variants_and_zone_strings():
    rows = [{"ward_section": "3-4", "month_name": "May", "dates": "1, 2"}]
    assert P.clean_schedule(rows) == [(3, 4, "2026-05-01"), (3, 4, "2026-05-02")]
    z = P.clean_zones([{"ward": "1", "section": "2", "the_geom": '{"type": "Polygon", "coordinates": [[[0,0],[1,0],[1,1],[0,0]]]}'}])
    assert z and z[0][0] == 1

def test_facility_hours_from_known_lots(tmp_path):
    c = C.connect(tmp_path / "f.db")
    c.execute("INSERT INTO towed_vehicles VALUES('1','2026-11-01','FORD','','', 'RED','A1','A1','IL','701 N SACRAMENTO AVE','312-555-0000')")
    P.build_facilities(c)
    row = c.execute("SELECT * FROM impound_facilities").fetchone()
    assert "24 hours" in row["hours"] and "Sacramento" in row["name"]
