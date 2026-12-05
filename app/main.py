import asyncio
import base64
import hashlib
import io
import os
import time
from pathlib import Path

import segno

from fastapi import FastAPI, Request, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, announce, authority, live, metro, ondc, reports, tickets, trains, whatsapp

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
MAX_AUDIO = 4 * 1024 * 1024
MAX_PHOTO = 3 * 1024 * 1024

app = FastAPI(title="Sobat")
app.include_router(live.router)
app.include_router(announce.router)
app.include_router(tickets.router)
app.include_router(trains.router)
app.include_router(whatsapp.router)
app.include_router(ondc.router)
if ondc.MODE == "mock":  # the MOCK seller exists only in mock mode
    from . import ondc_mock_bpp
    app.include_router(ondc_mock_bpp.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def rider():
    return FileResponse(STATIC / "index.html")


@app.get("/staff")
def staff():
    return FileResponse(STATIC / "staff.html")


@app.get("/gate")
def gate():
    return FileResponse(STATIC / "gate.html")


@app.get("/guard")
def guard_page():
    return FileResponse(STATIC / "guard.html")


@app.get("/both")
def both():
    return FileResponse(STATIC / "both.html")


@app.get("/api/stations")
def stations():
    return {"stations": [{k: s.get(k) for k in ("name", "name_mr", "lat", "lon")} for s in metro.STATIONS],
            "closed": sorted(metro.CLOSED), "source": metro.DATA["source"]}


def photo_mime(photo):
    """The client picks the content type and it ends up in an <img src> on the staff screen: allow image types only."""
    m = (photo.content_type or "").lower()
    return m if m in ("image/jpeg", "image/png", "image/webp", "image/gif") else "image/jpeg"


@app.post("/api/talk")
async def talk(session: str = Form(...), text: str = Form(None), station: str = Form(None),
               audio: UploadFile = File(None), photo: UploadFile = File(None)):
    if len(session) > 64:
        raise HTTPException(400, "bad session")
    a = await audio.read() if audio else None
    p = await photo.read() if photo else None
    if a and len(a) > MAX_AUDIO or p and len(p) > MAX_PHOTO:
        raise HTTPException(413, "too large")
    if not a and not (text or "").strip() and not p:
        raise HTTPException(400, "say or type something")
    data_url = f"data:{photo_mime(photo)};base64,{base64.b64encode(p).decode()}" if p else None
    try:
        # off the event loop: blocking Gemini calls (and ONDC seller callbacks this loop must serve) must not freeze it
        return await run_in_threadpool(
            agent.talk, session, audio=a, audio_mime=audio.content_type if audio else None,
            text=(text or "").strip()[:500] or None, photo_bytes=p,
            photo_mime=photo_mime(photo) if photo else None, photo_data_url=data_url, station=station)
    except Exception as e:  # Gemini down after retries and fallback model
        return JSONResponse({"error": "gemini_unavailable", "detail": type(e).__name__}, status_code=503)


_TTS = {}


class Speak(BaseModel):
    text: str
    lang: str = "mr"


@app.post("/api/speak")
def speak(body: Speak):
    t = body.text.strip()[:400]
    if not t:
        raise HTTPException(400, "empty")
    lang = body.lang if body.lang in agent.VOICES else "en"
    k = hashlib.sha1(f"{lang}|{t}".encode()).hexdigest()
    if k not in _TTS:
        try:
            _TTS[k] = agent.speak(t, lang)
        except Exception:
            raise HTTPException(503, "speech unavailable")
        if len(_TTS) > 300:
            _TTS.pop(next(iter(_TTS)))
    audio, mime = _TTS[k]
    return Response(audio, media_type=mime)


@app.post("/api/orders/{order_id}/pay")
def pay(order_id: str, session: str = Form(...)):
    r = metro.pay_order(order_id, session=session)
    if "error" in r:
        raise HTTPException(404, r["error"])
    return r


@app.get("/api/me/{session}")
def me(session: str):
    """What the rider's open requests look like now (guard accepted, replied)."""
    return {"help": [h for h in metro.HELP.values() if h["session"] == session],
            "reports": [r for r in metro.REPORTS.values() if session in r["sessions"]]}


@app.get("/api/board")
def board():
    """The staff screen: open help requests, reports and today's tickets, newest first."""
    help_ = sorted(metro.HELP.values(), key=lambda h: -h["created"])
    reps = sorted(metro.REPORTS.values(), key=reports.sort_key)
    paid = [o for o in metro.ORDERS.values() if o["status"] == "paid"]
    hide = lambda d: {k: v for k, v in d.items() if k != "session"}  # the board never needs rider session ids
    return {"help": [hide(h) for h in help_[:50]], "reports": [reports.public(r) for r in reps[:50]],
            "tickets": {"count": sum(o["passengers"] for o in paid), "revenue_inr": sum(o["total_inr"] for o in paid), **tickets.COUNTS,
                        "recent": [{"id": o["id"], "from": o["trip"]["from"], "to": o["trip"]["to"],
                                    "passengers": o["passengers"], "total_inr": o["total_inr"], "paid": o["paid"]}
                                   for o in sorted(paid, key=lambda o: -o["paid"])[:10]]},
            "now": time.time()}


@app.get("/api/tickets/{tid}/qr.svg")
def ticket_qr(tid: str):
    t = metro.TICKETS.get(tid)
    if not t:
        raise HTTPException(404, "no such ticket")
    if tid in metro.QR_PNG:
        return Response(metro.QR_PNG[tid], media_type="image/png")
    buf = io.BytesIO()
    segno.make(t["qr"], error="m").save(buf, kind="svg", scale=6, border=2, dark="#1d1a24", light=None)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.post("/api/help/{rid}/reply")
async def help_reply(rid: str, text: str = Form(None), audio: UploadFile = File(None)):
    """A guard answers by voice or text; the staff agent puts it into the rider's language."""
    h = metro.HELP.get(rid)
    if not h:
        raise HTTPException(404, "no such request")
    a = await audio.read() if audio else None
    if a and len(a) > MAX_AUDIO:
        raise HTTPException(413, "too large")
    if not a and not (text or "").strip():
        raise HTTPException(400, "say or type a reply")
    try:
        r = await run_in_threadpool(agent.staff_reply, h, audio=a, audio_mime=audio.content_type if audio else None,
                                    text=(text or "").strip()[:300] or None)
    except Exception as e:
        return JSONResponse({"error": "gemini_unavailable", "detail": type(e).__name__}, status_code=503)
    # the Gemini call takes seconds: a guard who pressed Done meanwhile must not see the request reopen
    h.update(status="accepted" if h["status"] == "waiting" else h["status"],
             reply=r["reply"], reply_heard=r["heard"], replied=time.time())
    return {**h, "photo": None}


class Update(BaseModel):
    status: str
    reply: str | None = None
    guard: str | None = None  # the guard handset (/guard) claims a request by name
    name: str | None = None


@app.post("/api/help/{rid}")
def update_help(rid: str, body: Update):
    h = metro.HELP.get(rid)
    if not h or body.status not in ("accepted", "done"):
        raise HTTPException(404, "no such request")
    guard = (body.guard or "").strip()[:40]
    if body.status == "accepted" and guard:
        if h.get("guard") and h["guard"] != guard and h["status"] != "done":
            raise HTTPException(409, f"already taken by {h['guard']}")  # two guards must not both walk over
        h["guard"] = guard
    h["status"] = body.status
    if body.reply:
        h["reply"] = body.reply[:300]
    return h


@app.post("/api/reports/{rid}")
def update_report(rid: str, body: Update):
    r = metro.REPORTS.get(rid)
    if not r:
        raise HTTPException(404, "no such report")
    why = reports.advance(r, body.status, body.name)
    if why:
        raise HTTPException(409, why)
    return reports.public(r)


def _base(request):
    return os.environ.get("PUBLIC_BASE_URL") or str(request.base_url)


@app.get("/api/reports/{rid}/photo")
def report_photo(rid: str):
    r = metro.REPORTS.get(rid)
    if not r or not r.get("photo") or not r.get("consent"):  # served only once the rider agreed to share it
        raise HTTPException(404, "no photo")
    head, _, b64 = r["photo"].partition(",")
    return Response(base64.b64decode(b64), media_type=head[5:].split(";")[0] or "image/jpeg")


@app.post("/api/reports/{rid}/consent")
def report_consent(rid: str, request: Request, session: str = Form(...)):
    """The rider taps "Send to Maha-Metro": that is consent. They get the prefilled link and send it themselves."""
    r = metro.REPORTS.get(rid)
    if not r or session not in r["sessions"]:
        raise HTTPException(404, "no such report")
    r["consent"] = True
    c = reports.complaint(r, _base(request))
    return {"link": reports.manual_link(c["text"], f"Complaint {rid}"), "text": c["text"]}


@app.post("/api/reports/{rid}/send")
def report_send(rid: str, request: Request):
    """Staff: send through the configured adapter, or get the link to send by hand. Nothing is sent by default."""
    r = metro.REPORTS.get(rid)
    if not r:
        raise HTTPException(404, "no such report")
    try:
        return reports.deliver(r, _base(request))
    except Exception as e:
        raise HTTPException(502, f"authority delivery failed: {type(e).__name__}")


app.include_router(authority.router)


@app.get("/api/health")
def health():
    return {"ok": True, "models": agent.MODELS}


@app.get("/api/health/integrations")
def integrations():
    """Which outside services are switched on. Names only: never a key value."""
    on = lambda *ks: all(os.environ.get(k) for k in ks)
    rzp = os.environ.get("RAZORPAY_KEY_ID", "")
    return {"whatsapp_twilio": on("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM"),
            "whatsapp_meta": on("WHATSAPP_TOKEN", "WHATSAPP_PHONE_ID"),
            "voice_call": on("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_VOICE_FROM", "AUTHORITY_CALL_TO"),
            "email": on("SMTP_USER", "SMTP_PASSWORD", "AUTHORITY_EMAIL_TO"),
            "payments": os.environ.get("PAYMENTS", "sandbox") + (" (test)" if rzp.startswith("rzp_test_") else " (live)" if rzp else ""),
            "ticketing": os.environ.get("TICKETING", "sandbox") + (f" ({os.environ.get('ONDC_MODE', 'mock')})" if os.environ.get("TICKETING") == "ondc" else ""),
            "public_base_url": bool(os.environ.get("PUBLIC_BASE_URL"))}


@app.get("/api/health/gemini")
def health_gemini():
    try:
        r, model = agent._generate("Reply with the single word: ok", None)
        return {"gemini": "ok" if "ok" in (r.text or "").lower() else "unexpected", "model": model}
    except Exception as e:
        return JSONResponse({"gemini": "down", "detail": type(e).__name__}, status_code=503)
