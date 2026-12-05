"""Station issue pipeline: triage rules, dedupe, lifecycle, lost and found. Pure code; the model only fills the fields."""
import base64
import json
import os
import re
import smtplib
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from . import metro

CATEGORIES = ["lift_escalator", "cleanliness", "safety_hazard", "unattended_item", "lost_and_found", "ticketing_gate", "other"]
SEVERITIES = ["low", "medium", "high", "critical"]
CRITICAL = {"unattended_item", "safety_hazard"}  # always critical, whatever the model says
LEGACY = {"safety": "safety_hazard", "broken": "other", "blocked": "other"}
DEDUPE_WINDOW = 30 * 60
SIMILAR = 0.4  # shortcut: token overlap (Jaccard), no stemming or translation; upgrade to embeddings if riders mix languages
FLOW = ["open", "triaged", "sent_to_authority", "acknowledged", "assigned", "fixed"]  # forward only; a lost item may also end at "found"
STOP = {"the", "a", "an", "is", "at", "in", "on", "of", "and", "to", "near", "by", "it", "this", "there", "my", "i"}


def _tokens(s):
    return {w for w in re.findall(r"\w+", (s or "").lower()) if w not in STOP}


def similar(a, b):
    ta, tb = _tokens(a), _tokens(b)
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= SIMILAR


def _text(r):
    return " ".join(filter(None, [r.get("description"), r.get("object"), r.get("problem")]))


def severity_for(category, severity):
    if category in CRITICAL:
        return "critical"
    return severity if severity in SEVERITIES else "medium"


def file(session, station, category, description, severity="medium", photo=None, heard=None,
         object=None, problem=None, location_hint=None, suggested_action=None, now=None):
    """File a report, or attach to a recent similar one. Returns the card data plus emergency/duplicate flags."""
    now = now or time.time()
    category = LEGACY.get(category, category)
    category = category if category in CATEGORIES else "other"
    s = metro.find_station(station) or metro.find_station("District Court")
    new = {"description": description, "object": object, "problem": problem}
    if category != "lost_and_found":  # every lost item is its own entry
        for r in metro.REPORTS.values():
            if (r["station"] == s["name"] and r["category"] == category and r["status"] not in ("fixed", "found")
                    and now - r["created"] <= DEDUPE_WINDOW and similar(_text(new), _text(r))):
                if session not in r["sessions"]:
                    r["sessions"].append(session)
                    r["riders"] = len(r["sessions"])
                    r["photo"] = r["photo"] or photo
                return _out(r, duplicate=True)
    rid = metro._id("RPT")
    r = metro.REPORTS[rid] = {
        "id": rid, "session": session, "sessions": [session], "riders": 1, "station": s["name"], "category": category,
        "description": description, "severity": severity_for(category, severity), "photo": photo, "heard": heard,
        "object": object, "problem": problem, "location_hint": location_hint, "suggested_action": suggested_action,
        "status": "triaged", "created": now, "timeline": [{"status": "open", "t": now}, {"status": "triaged", "t": now}],  # code triages at filing
        "assignee": None, "found_at": None, "consent": False}
    return _out(r, duplicate=False)


def _out(r, duplicate):
    return {"report_id": r["id"], "station": r["station"], "status": r["status"], "category": r["category"],
            "severity": r["severity"], "riders": r["riders"], "duplicate": duplicate,
            "emergency": r["category"] in CRITICAL}


def advance(r, status, name=None, now=None):
    """Move a report forward. Returns None on success, else the reason it was refused."""
    now = now or time.time()
    cur = r["status"]
    if cur in ("fixed", "found"):
        return "report is closed"
    if status == "found":
        if r["category"] != "lost_and_found":
            return "only lost items can be found"
        r["found_at"] = f"Found, collect at {r['station']} counter"
    elif status not in FLOW or FLOW.index(status) <= FLOW.index(cur):
        return f"cannot go from {cur} to {status}"
    elif status == "assigned":
        name = (name or "").strip()[:60]
        if not name:
            return "assigned needs a staff name"
        r["assignee"] = name
    r["status"] = status
    r["timeline"].append({"status": status, "t": now, **({"name": r["assignee"]} if status == "assigned" else {})})
    return None


def public(r):
    return {k: v for k, v in r.items() if k not in ("session", "sessions")}


def sort_key(r):
    return (r["status"] in ("fixed", "found"), -SEVERITIES.index(r["severity"]), r["created"])  # severity, then oldest


# ---------------- hand-off to the metro authority ----------------
# Checked on 2026-12-05 against the official site. Only the email and the web form are confirmed complaint channels.
AUTHORITY = {
    "checked_on": "2026-12-05",
    "name": "Maha-Metro (Pune Metro Rail)",
    "helpline": {"value": "1800 270 5501", "note": "toll-free customer care and control room", "source": "https://punemetrorail.org/customer-care"},
    "email": {"value": "customercare.pmrp@mahametro.org", "source": "https://punemetrorail.org/customer-care"},
    "complaint_form": {"value": "https://eportal.mahametro.org/complaint/complaintform", "source": "https://punemetrorail.org/customer-care"},
    "app": {"value": "https://play.google.com/store/apps/details?id=org.mahametro.punemobileapp", "source": "https://punemetrorail.org/customer-care"},
    # NOT confirmed: no official complaint WhatsApp. wa.me/9420101990 on the site is for booking e-tickets only, so it is not used.
    "whatsapp": None,
    # Not checked: CPGRAMS (central government grievances); whether it applies to Maha-Metro is unconfirmed.
    "cpgrams": None,
}
IST = timezone(timedelta(hours=5, minutes=30))


def photo_url(r, base):
    return f"{base.rstrip('/')}/api/reports/{r['id']}/photo" if r.get("photo") else None


def complaint(r, base):
    """The formal complaint, as fields and as text. The photo link is included only with the rider's consent."""
    f = {"complaint_id": r["id"], "station": r["station"], "location_hint": r.get("location_hint") or "not given",
         "category": r["category"], "severity": r["severity"], "description_en": r["description"],
         "rider_original_words": r.get("heard") or "not recorded",
         "timestamp_ist": datetime.fromtimestamp(r["created"], IST).strftime("%Y-%m-%d %H:%M IST"),
         "photo_url": photo_url(r, base) if r.get("consent") else None, "rider_consent": bool(r.get("consent")),
         "riders_reporting": r["riders"]}
    text = "Complaint to Maha-Metro, Pune Metro Pink Line (sent via the Sobat rider assistant)\n" + "\n".join(
        f"{k.replace('_', ' ').capitalize()}: {v}" for k, v in f.items() if v is not None)
    return {"fields": f, "text": text}


def manual_link(text, subject):
    """What a person clicks to send it themselves: wa.me if AUTHORITY_WHATSAPP_TO is set, else a mailto to the official email."""
    to = re.sub(r"\D", "", os.environ.get("AUTHORITY_WHATSAPP_TO", ""))
    if to:
        return f"https://wa.me/{to}?text={urllib.parse.quote(text)}"
    return f"mailto:{AUTHORITY['email']['value']}?subject={urllib.parse.quote(subject)}&body={urllib.parse.quote(text)}"


def _twilio_post(url, data, auth):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode(), method="POST")
    req.add_header("Authorization", "Basic " + base64.b64encode(auth.encode()).decode())
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def _smtp_send(msg):
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=15) as s:
        s.starttls()
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg)


def channel():
    c = os.environ.get("AUTHORITY_CHANNEL", "").lower()
    return c if c in ("whatsapp", "email") else None  # default: nothing is sent automatically


def deliver(r, base):
    """Send through the env-selected adapter. With none selected, send nothing and return the link a human clicks."""
    c = complaint(r, base)
    subject = f"Complaint {r['id']}: {r['category']} at {r['station']}"
    ch = channel()
    if ch == "whatsapp":  # AUTHORITY_WHATSAPP_TO must be the owner's own number in tests and demos, never the official one
        sid, tok = os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]
        data = {"From": "whatsapp:" + os.environ["TWILIO_WHATSAPP_FROM"].removeprefix("whatsapp:"),
                "To": "whatsapp:" + os.environ["AUTHORITY_WHATSAPP_TO"].removeprefix("whatsapp:"), "Body": c["text"]}
        if c["fields"]["photo_url"]:
            data["MediaUrl"] = c["fields"]["photo_url"]
        _twilio_post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data, f"{sid}:{tok}")
    elif ch == "email":
        m = EmailMessage()
        m["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", "sobat@localhost"))
        m["To"], m["Subject"] = os.environ["AUTHORITY_EMAIL_TO"], subject
        m.set_content(c["text"])
        _smtp_send(m)
    else:
        return {"sent": False, "link": manual_link(c["text"], subject), "text": c["text"]}
    if r["status"] in FLOW[:2]:
        advance(r, "sent_to_authority")
    return {"sent": True, "channel": ch, "text": c["text"]}
