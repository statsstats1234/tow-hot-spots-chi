"""Alerts + RSS. Channels: email (SMTP), SMS (Twilio), Discord, Slack, Telegram.
Every sender is a no-op that returns False when its credentials are not configured."""
from __future__ import annotations
import os, secrets, smtplib
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from xml.sax.saxutils import escape
import requests
import common as C

def send_email(to, subject, body):
    h = os.environ.get("SMTP_HOST")
    if not (h and to):
        return False
    m = EmailMessage(); m["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", "")); m["To"] = to; m["Subject"] = subject
    m.set_content(body)
    with smtplib.SMTP(h, int(os.environ.get("SMTP_PORT", 587)), timeout=30) as s:
        s.starttls(); s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"]); s.send_message(m)
    return True

def send_sms(to, body):
    sid, tok, frm = (os.environ.get(k) for k in ("TWILIO_SID", "TWILIO_TOKEN", "TWILIO_FROM"))
    if not (sid and tok and frm and to):
        return False
    r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", auth=(sid, tok),
                      data={"To": to, "From": frm, "Body": body[:1500]}, timeout=30)
    return r.ok

def send_discord(webhook, body):
    return bool(webhook) and requests.post(webhook, json={"content": body[:1900]}, timeout=30).ok

def send_slack(webhook, body):
    return bool(webhook) and requests.post(webhook, json={"text": body}, timeout=30).ok

def send_telegram(chat_id, body):
    t = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not (t and chat_id):
        return False
    return requests.post(f"https://api.telegram.org/bot{t}/sendMessage", json={"chat_id": chat_id, "text": body}, timeout=30).ok

def deliver(sub, subject, body) -> list[str]:
    sent = []
    for name, fn in [("email", lambda: send_email(sub["email"], subject, body)), ("sms", lambda: send_sms(sub["phone"], f"{subject}: {body}")),
                     ("discord", lambda: send_discord(sub["discord_webhook"], f"**{subject}**\n{body}")),
                     ("slack", lambda: send_slack(sub["slack_webhook"], f"*{subject}*\n{body}")),
                     ("telegram", lambda: send_telegram(sub["telegram_chat_id"], f"{subject}\n{body}"))]:
        try:
            if fn(): sent.append(name)
        except Exception as e:
            print(f"[notify] {name} failed: {e}")
    return sent

def add_subscription(conn, consent: bool, **f) -> str:
    """Opt-in only. Returns an unsubscribe token."""
    if not consent:
        raise ValueError("Consent is required to store contact info.")
    tok = secrets.token_urlsafe(16)
    plate = C.norm_plate(f.get("plate"))
    with conn:
        conn.execute("""INSERT INTO subscriptions(token,created,consent,email,phone,discord_webhook,slack_webhook,telegram_chat_id,ward,section,plate_norm)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                     (tok, datetime.now(timezone.utc).isoformat(), 1, f.get("email"), f.get("phone"), f.get("discord_webhook"),
                      f.get("slack_webhook"), f.get("telegram_chat_id"), f.get("ward"), f.get("section"), plate or None))
    return tok

def unsubscribe(conn, token: str) -> bool:
    with conn:
        return conn.execute("DELETE FROM subscriptions WHERE token=?", (token,)).rowcount > 0

def pending_alerts(conn, today: date):
    """Yield (sub, key, subject, body) for sweeping-tomorrow and plate-found alerts not yet sent."""
    tmr = (today + timedelta(days=1)).isoformat()
    for s in conn.execute("SELECT * FROM subscriptions WHERE consent=1").fetchall():
        if s["ward"]:
            hit = conn.execute("""SELECT DISTINCT section FROM street_sweeping WHERE ward=? AND sweep_date=?
                                  AND (? IS NULL OR section=?)""", (s["ward"], tmr, s["section"], s["section"])).fetchall()
            if hit:
                secs = ", ".join(str(r["section"]) for r in hit)
                yield s, f"sweep:{tmr}", "Street sweeping tomorrow", f"Ward {s['ward']} (section {secs}) is scheduled for sweeping on {tmr}. Move your car tonight to avoid a ticket or tow."
        if s["plate_norm"]:
            for r in conn.execute("SELECT * FROM towed_vehicles WHERE plate_norm=?", (s["plate_norm"],)):
                yield s, f"tow:{r['inventory_number']}", "Your plate appears in Chicago's towed-vehicle list", \
                    f"{r['make']} towed {r['tow_date']} to {r['facility_address'].title()}. Phone: {r['facility_phone'] or 'n/a'}. Call to confirm hours."
            for r in conn.execute("SELECT * FROM relocated_vehicles WHERE plate_norm=?", (s["plate_norm"],)):
                yield s, f"rel:{r['record_id']}", "Your plate appears in Chicago's relocated-vehicle list", \
                    f"Relocated {r['relocated_date']} from {r['from_address'].title()} to {r['to_address'].title()}. Reason: {r['reason'].title() or 'n/a'}."

def run_alerts(conn, today: date | None = None) -> dict:
    today, n = today or date.today(), 0
    for s, key, subj, body in pending_alerts(conn, today):
        if conn.execute("SELECT 1 FROM notified WHERE sub_id=? AND key=?", (s["id"], key)).fetchone():
            continue
        if deliver(s, subj, body):
            with conn: conn.execute("INSERT INTO notified VALUES(?,?)", (s["id"], key))
            n += 1
    return {"alerts_sent": n, "broadcast": broadcast_daily(conn, today)}

def top_hotspots(conn, days=14, limit=5):
    since = (date.today() - timedelta(days=days)).isoformat()
    return conn.execute("""SELECT cell_i, cell_j, COUNT(*) n, ROUND(AVG(from_lat),4) lat, ROUND(AVG(from_lon),4) lon,
        (SELECT from_street FROM relocated_vehicles r2 WHERE r2.cell_i=r.cell_i AND r2.cell_j=r.cell_j GROUP BY from_street
         ORDER BY COUNT(*) DESC LIMIT 1) street FROM relocated_vehicles r
        WHERE relocated_date>=? AND cell_i IS NOT NULL GROUP BY 1,2 ORDER BY n DESC LIMIT ?""", (since, limit)).fetchall()

def daily_summary(conn, today: date) -> str:
    hs = top_hotspots(conn)
    tmr = (today + timedelta(days=1)).isoformat()
    sw = conn.execute("SELECT COUNT(DISTINCT ward||'-'||section) c FROM street_sweeping WHERE sweep_date=?", (tmr,)).fetchone()["c"]
    lines = [f"Tow Hot Spots Chi - {today:%b %d}", f"Street sweeping tomorrow in {sw} ward sections."]
    lines += [f"Hot spot: {h['street'] or 'unknown street'} - {h['n']} relocations in 14 days" for h in hs]
    return "\n".join(lines)

def broadcast_daily(conn, today: date) -> list[str]:
    """Project-wide channels (no personal data): a Discord/Slack channel and a Telegram channel."""
    msg, sent = daily_summary(conn, today), []
    if send_discord(os.environ.get("DISCORD_WEBHOOK_URL"), msg): sent.append("discord")
    if send_slack(os.environ.get("SLACK_WEBHOOK_URL"), msg): sent.append("slack")
    if send_telegram(os.environ.get("TELEGRAM_CHANNEL_ID"), msg): sent.append("telegram")
    return sent

def build_rss(conn, base_url="https://example.com") -> str:
    today = date.today()
    items = []
    for h in top_hotspots(conn, 7, 10):
        items.append((f"Tow hot spot: {h['street'] or 'Unnamed block'}", f"{h['n']} recorded relocations in the past 7 days near ({h['lat']}, {h['lon']}).",
                      f"hotspot-{h['cell_i']}-{h['cell_j']}-{today}"))
    for r in conn.execute("""SELECT sweep_date, COUNT(DISTINCT ward||'-'||section) c FROM street_sweeping
                             WHERE sweep_date>=? GROUP BY 1 ORDER BY 1 LIMIT 7""", (today.isoformat(),)):
        items.append((f"Street sweeping on {r['sweep_date']}", f"{r['c']} ward sections scheduled.", f"sweep-{r['sweep_date']}"))
    now = format_datetime(datetime.now(timezone.utc))
    body = "".join(f"<item><title>{escape(t)}</title><description>{escape(d)}</description><guid isPermaLink=\"false\">{escape(g)}</guid><pubDate>{now}</pubDate><link>{escape(base_url)}</link></item>" for t, d, g in items)
    return (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Tow Hot Spots Chi</title><link>{escape(base_url)}</link>'
            f'<description>Daily Chicago tow hot spots and street sweeping dates</description><lastBuildDate>{now}</lastBuildDate>{body}</channel></rss>')

if __name__ == "__main__":
    print(run_alerts(C.connect()))
