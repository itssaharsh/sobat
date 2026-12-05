"""Real hand-off of one report to an authority: an email with the photo attached, and a Twilio voice call.

SAFETY. Destinations come only from AUTHORITY_CALL_TO and AUTHORITY_EMAIL_TO (env); there is no default. The official
Maha-Metro contacts in reports.AUTHORITY are for display only: 1800 270 5501 is also their emergency control room, so
anything that matches an official contact is refused even when set in env. Sending needs a staff member's explicit
confirmation on that one report (POST .../send-authority with confirm=true); filing a report never sends anything.
Limits: one call and one email per report, ten sends per hour overall. In tests and demos point both env vars at yourself.
"""
import hmac
import logging
import os
import re
import secrets
import smtplib
import time
from email.message import EmailMessage
from xml.sax.saxutils import escape

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from . import agent, metro, reports
from .whatsapp import base_url, env, twilio_signature

log = logging.getLogger("sobat.authority")
router = APIRouter()
HOURLY_LIMIT = 10
_SENT = []  # timestamps of every email and call, for the overall limit
AUDIO = {}  # token -> (bytes, mime): the spoken script, fetched by Twilio for <Play>
TWIML = {}  # report id -> the call's TwiML, for "press 2 to repeat"
EVENTS = {"email_sent": "Email sent", "call_placed": "Call placed", "call_answered": "Answered",
          "acknowledged_by_authority": "Pressed 1, acknowledged"}


class Refused(Exception):
    pass


def destinations():
    return {"call_to": env("AUTHORITY_CALL_TO"), "email_to": env("AUTHORITY_EMAIL_TO")}


def _official(kind, value):
    if kind == "email":
        return value.lower().endswith("@mahametro.org") or value.lower() == reports.AUTHORITY["email"]["value"].lower()
    return re.sub(r"\D", "", value).endswith(re.sub(r"\D", "", reports.AUTHORITY["helpline"]["value"]))


def check(r, now=None):
    """Raise Refused unless this report may be sent now. Returns the destinations to use."""
    now = now or time.time()
    d = destinations()
    if not d["call_to"] and not d["email_to"]:
        raise Refused("set AUTHORITY_CALL_TO and/or AUTHORITY_EMAIL_TO; there is no default destination")
    if d["call_to"] and _official("call", d["call_to"]) or d["email_to"] and _official("email", d["email_to"]):
        raise Refused("that is an official Maha-Metro contact; automated sends to it are blocked")
    sent = r.setdefault("authority", {})
    if d["email_to"] and "email" in sent:
        d["email_to"] = ""  # one email per report
    if d["call_to"] and "call" in sent:
        d["call_to"] = ""  # one call per report
    if not d["call_to"] and not d["email_to"]:
        raise Refused("this report was already sent to the authority")
    _SENT[:] = [t for t in _SENT if now - t < 3600]
    if len(_SENT) + bool(d["call_to"]) + bool(d["email_to"]) > HOURLY_LIMIT:
        raise Refused(f"limit of {HOURLY_LIMIT} sends per hour reached")
    if d["call_to"] and not (env("TWILIO_ACCOUNT_SID") and env("TWILIO_AUTH_TOKEN") and env("TWILIO_VOICE_FROM")):
        raise Refused("calls need TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_VOICE_FROM")
    if d["email_to"] and not env("SMTP_HOST"):
        raise Refused("email needs SMTP_HOST, SMTP_USER, SMTP_PASSWORD")
    return d


def _event(r, name, now=None, **extra):
    r["timeline"].append({"status": name, "t": now or time.time(), **extra})


# ---------------- what is written and said (Gemini, with a code fallback) ----------------
def _gemini(prompt):
    resp, _ = agent._generate(prompt, None)
    return (resp.text or "").strip()


def _facts(r):
    return (f"report id {r['id']}; station {r['station']}; location {r.get('location_hint') or 'not given'}; "
            f"category {r['category'].replace('_', ' ')}; severity {r['severity']}; object {r.get('object') or '-'}; "
            f"problem {r.get('problem') or '-'}; description {r['description']}; time {reports.complaint(r, '')['fields']['timestamp_ist']}")


def email_body(r, photo_attached):
    """English then Marathi, written by one Gemini call; a fixed template if Gemini fails. The rider's words are added by code."""
    try:
        text = _gemini("Write a short formal complaint to the Pune Metro customer care, first in English then in Marathi "
                       "(Devanagari), under the headings ENGLISH and MARATHI. Use only these facts, invent nothing, no promises: "
                       + _facts(r) + (". Say a photo is attached." if photo_attached else "")) or ""
        if "MARATHI" not in text.upper():
            raise ValueError("no marathi part")
    except Exception:
        log.warning("gemini email text failed, using template")
        text = (f"ENGLISH\nComplaint {r['id']}: {r['category'].replace('_', ' ')} ({r['severity']}) at {r['station']}, "
                f"{r.get('location_hint') or 'location not given'}. {r['description']}"
                f"{' A photo is attached.' if photo_attached else ''}\n\n"
                f"MARATHI\nतक्रार {r['id']}: {r['station']} स्थानक, {r.get('location_hint') or 'ठिकाण दिलेले नाही'}. "
                f"प्रकार: {r['category'].replace('_', ' ')}, तीव्रता: {r['severity']}. {r['description']}"
                f"{' फोटो जोडला आहे.' if photo_attached else ''}")
    return f"{text}\n\nRider's original words: {r.get('heard') or 'not recorded'}\n\n" + reports.complaint(r, "")["text"]


def call_script(r, photo_emailed):
    """(english, marathi) spoken scripts of about 20 to 30 seconds."""
    try:
        text = _gemini("Write a spoken phone message of 20 to 30 seconds (about 60 words) to a metro control room, first "
                       "in English then in Marathi (Devanagari), under the headings ENGLISH and MARATHI. Include report id, "
                       "station, location, what is wrong, severity" + (", and that a photo was emailed" if photo_emailed else "")
                       + ". Use only these facts, invent nothing: " + _facts(r))
        m = re.search(r"ENGLISH\W*(.*?)\W*MARATHI\W*(.*)", text, re.S | re.I)
        if not m or not m.group(1).strip() or not m.group(2).strip():
            raise ValueError("bad script")
        return m.group(1).strip(), m.group(2).strip()
    except Exception:
        log.warning("gemini call script failed, using template")
        en = (f"This is the Sobat rider assistant. Report {' '.join(r['id'])} at {r['station']}, "
              f"{r.get('location_hint') or 'location not given'}. {r['description']}. Severity {r['severity']}."
              f"{' A photo was emailed.' if photo_emailed else ''} Press 1 to acknowledge, or 2 to hear this again.")
        mr = (f"सोबत सहायकाकडून संदेश. {r['station']} स्थानकावर तक्रार {' '.join(r['id'])}. तीव्रता {r['severity']}. "
              f"{r['description']}.{' फोटो ईमेल केला आहे.' if photo_emailed else ''}")
        return en, mr


def twiml(rid, base, parts):
    """parts: [(text, audio_url|None)]. Play the audio, else Say in en-IN, inside a Gather that takes one digit."""
    inner = "".join(f"<Play>{escape(u)}</Play>" if u else f'<Say language="en-IN">{escape(t)}</Say>' for t, u in parts)
    return ('<?xml version="1.0" encoding="UTF-8"?><Response>'
            f'<Gather numDigits="1" action="{escape(base)}/api/reports/{escape(rid)}/call-ack" method="POST" timeout="8">{inner}'
            '<Say language="en-IN">Press 1 to acknowledge, or 2 to hear this again.</Say></Gather>'
            '<Say language="en-IN">No key pressed. Goodbye.</Say></Response>')


def _audio_url(text, lang, base):
    try:
        data, mime = agent.speak(text, lang)
    except Exception:
        return None  # the caller falls back to <Say>
    if len(AUDIO) > 40:
        AUDIO.pop(next(iter(AUDIO)))
    tok = secrets.token_urlsafe(12)
    AUDIO[tok] = (data, mime)
    return f"{base}/api/call-audio/{tok}"


# ---------------- delivery (these two are what tests replace) ----------------
def _smtp_send(msg):
    with smtplib.SMTP(env("SMTP_HOST"), int(env("SMTP_PORT") or 587), timeout=20) as s:
        s.starttls()
        if env("SMTP_USER"):
            s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
        s.send_message(msg)


def _twilio_call(sid, token, data):
    r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json", data=data, auth=(sid, token), timeout=20)
    r.raise_for_status()
    return r.json()


def send_email(r, to, base):
    m = EmailMessage()
    m["From"] = env("SMTP_FROM") or env("SMTP_USER")
    m["To"] = to
    m["Subject"] = f"[Sobat] {r['severity']} {r['category']} at {r['station']} · {r['id']}"
    photo = r.get("photo") if r.get("consent") else None  # no rider consent, no photo
    m.set_content(email_body(r, bool(photo)))
    if photo:
        head, _, b64 = photo.partition(",")
        import base64
        mt, _, st = (head[5:].split(";")[0] or "image/jpeg").partition("/")
        m.add_attachment(base64.b64decode(b64), maintype=mt, subtype=st or "jpeg", filename=f"{r['id']}.{st or 'jpeg'}")
    _smtp_send(m)
    _event(r, "email_sent")
    return bool(photo)


def place_call(r, to, base, photo_emailed):
    en, mr = call_script(r, photo_emailed)
    xml = twiml(r["id"], base, [(en, _audio_url(en, "en", base)), (mr, _audio_url(mr, "mr", base))])
    TWIML[r["id"]] = xml
    sid, tok = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")
    res = _twilio_call(sid, tok, {"To": to, "From": env("TWILIO_VOICE_FROM"), "Twiml": xml,
                                  "StatusCallback": f"{base}/api/reports/{r['id']}/call-status",
                                  "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"]})
    r["authority"]["call_sid"] = res.get("sid")
    _event(r, "call_placed", sid=res.get("sid"))


def send(r, base, confirmed):
    """The one entry point. Needs staff confirmation. Returns what was done; raises Refused if not allowed."""
    if confirmed is not True:
        raise Refused("staff must confirm on this report")
    d = check(r)
    done = {}
    photo = False
    now = time.time()
    if d["email_to"]:
        photo = send_email(r, d["email_to"], base)
        r["authority"]["email"] = now
        _SENT.append(now)
        done["email_to"] = d["email_to"]
    if d["call_to"]:
        place_call(r, d["call_to"], base, photo_emailed=photo)
        r["authority"]["call"] = now
        _SENT.append(now)
        done["call_to"] = d["call_to"]
    if r["status"] in reports.FLOW[:2]:
        reports.advance(r, "sent_to_authority")
    return done


# ---------------- routes ----------------
@router.get("/api/reports/{rid}/authority-plan")
def plan(rid: str):
    """What the staff confirm dialog shows: the exact destinations, and what would be skipped."""
    r = metro.REPORTS.get(rid)
    if not r:
        raise HTTPException(404, "no such report")
    try:
        return {"ok": True, **check(r), "photo": "attached" if r.get("photo") and r.get("consent") else "not attached (no rider consent)"}
    except Refused as e:
        return {"ok": False, "reason": str(e), **destinations()}


@router.post("/api/reports/{rid}/send-authority")
async def send_authority(rid: str, request: Request):
    r = metro.REPORTS.get(rid)
    if not r:
        raise HTTPException(404, "no such report")
    body = await request.json()
    try:
        return {"ok": True, **send(r, base_url(request), body.get("confirm"))}
    except Refused as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        log.warning("authority send failed: %s", type(e).__name__)
        raise HTTPException(502, f"send failed: {type(e).__name__}")


async def _form(request, path):
    form = {k: str(v) for k, v in (await request.form()).items()}
    token = env("TWILIO_AUTH_TOKEN")
    if token and not hmac.compare_digest(request.headers.get("x-twilio-signature", ""),
                                         twilio_signature(token, base_url(request) + path, form)):
        raise HTTPException(403, "bad signature")
    return form


def _xml(s):
    return Response(s, media_type="application/xml")


@router.post("/api/reports/{rid}/call-ack")
async def call_ack(rid: str, request: Request):
    form = await _form(request, f"/api/reports/{rid}/call-ack")
    r = metro.REPORTS.get(rid)
    if not r or "call" not in r.get("authority", {}):
        raise HTTPException(404, "no call for this report")
    digit = form.get("Digits")
    if digit == "1":
        if "ack" not in r["authority"]:
            r["authority"]["ack"] = time.time()
            _event(r, "acknowledged_by_authority")
            if r["status"] in reports.FLOW[:4]:
                r["status"] = "acknowledged"
        return _xml('<?xml version="1.0" encoding="UTF-8"?><Response><Say language="en-IN">Thank you. Acknowledged.</Say></Response>')
    if digit == "2" and rid in TWIML:
        return _xml(TWIML[rid])
    return _xml('<?xml version="1.0" encoding="UTF-8"?><Response><Say language="en-IN">Goodbye.</Say></Response>')


@router.post("/api/reports/{rid}/call-status")
async def call_status(rid: str, request: Request):
    form = await _form(request, f"/api/reports/{rid}/call-status")
    r = metro.REPORTS.get(rid)
    if not r or form.get("CallSid") != r.get("authority", {}).get("call_sid"):
        raise HTTPException(404, "unknown call")
    st = form.get("CallStatus", "")
    name = "call_answered" if st == "in-progress" else f"call_{st}" if st in ("completed", "busy", "no-answer", "failed", "canceled") else None
    if name and not any(t["status"] == name for t in r["timeline"]):
        _event(r, name)
    return Response(status_code=204)


@router.get("/api/call-audio/{tok}")
def call_audio(tok: str):
    if tok not in AUDIO:
        raise HTTPException(404, "gone")
    data, mime = AUDIO[tok]
    return Response(data, media_type=mime)
