"""WhatsApp channel (Twilio Sandbox + Meta Cloud API) and the sandbox payment checkout.

Every inbound message becomes one agent.talk turn; the reply goes back as TwiML (Twilio) or a Graph API call (Meta).
Sessions: Twilio's From ("whatsapp:+91..."), or "sim:+91..." from the /wa simulator (which skips the signature check
and only ever gets its replies from the in-memory outbox, so it can never message a real phone).
"""
import base64
import hashlib
import hmac
import io
import logging
import os
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlparse
from xml.sax.saxutils import escape

import httpx
import segno
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, PlainTextResponse, Response

from . import agent, metro, payments

log = logging.getLogger("sobat.whatsapp")
router = APIRouter()
STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_AUDIO, MAX_PHOTO = 4 * 1024 * 1024, 3 * 1024 * 1024
GRAPH = "https://graph.facebook.com/v20.0"
OUTBOX = defaultdict(lambda: deque(maxlen=20))  # session -> [(body, media_url)] waiting for the simulator
CHANNEL = {}  # session -> "twilio" | "meta": where tickets paid on the web page go back to
FAIL = "Sobat is busy right now. Please send that again in a minute."


def env(k):
    return os.environ.get(k, "").strip()


def base_url(request):
    """Absolute origin for links and for the Twilio signature (PUBLIC_BASE_URL wins behind a proxy)."""
    if env("PUBLIC_BASE_URL"):
        return env("PUBLIC_BASE_URL").rstrip("/")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0]
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}"


def twilio_signature(token, url, params):
    data = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def twiml(messages):
    """messages: [(body, media_url|None)] -> one <Message> each (WhatsApp takes one media per message)."""
    out = "".join(f"<Message><Body>{escape(b)}</Body>{f'<Media>{escape(m)}</Media>' if m else ''}</Message>"
                  for b, m in messages)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{out}</Response>', media_type="application/xml")


# ---- the turn: shared by Twilio and Meta ----

def run_turn(session, base, text=None, audio=None, audio_mime=None, photo=None, photo_mime=None):
    """One agent turn -> [(body, media_url)]. A quote gets its /pay link; a paid order gets its QR media."""
    if not (text or "").strip() and not audio and not photo:
        return [("Send a message, a voice note or a photo.", None)]
    data_url = f"data:{photo_mime or 'image/jpeg'};base64,{base64.b64encode(photo).decode()}" if photo else None
    try:
        r = agent.talk(session, text=(text or "").strip()[:500] or None, audio=audio, audio_mime=audio_mime,
                       photo_bytes=photo, photo_mime=photo_mime, photo_data_url=data_url)
    except Exception as e:
        log.warning("agent failed: %s", type(e).__name__)
        return [(FAIL, None)]
    body = r["reply"] or "..."
    for a in r["actions"]:
        if a["type"] == "quote":
            o = metro.ORDERS[a["data"]["order_id"]]
            body += f"\n\nPay Rs {o['total_inr']} ({payments.banner()}): {payments.pay_url(o, base)}"
    msgs = [(body, None)]
    for a in r["actions"]:
        if a["type"] == "tickets":
            msgs += ticket_messages(a["data"]["tickets"], base)
    if len(msgs) > 1:  # put the first QR on the reply itself
        msgs = [(msgs[0][0] + "\n" + msgs[1][0], msgs[1][1])] + msgs[2:]
    return msgs


def ticket_messages(tickets, base):
    return [(f"Ticket {t['id']}: {t['from']} to {t['to']}", f"{base}/api/tickets/{t['id']}/qr.png") for t in tickets]


async def fetch_media(url, ctype, twilio=True):
    """Bytes of an attachment. Only data: URLs (simulator) and twilio.com hosts are fetched, never an arbitrary URL."""
    if url.startswith("data:"):
        return base64.b64decode(url.split(",", 1)[1])
    host = urlparse(url).hostname or ""
    if urlparse(url).scheme != "https" or not host.endswith("twilio.com"):
        raise ValueError("media host not allowed")
    auth = (env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")) if env("TWILIO_ACCOUNT_SID") and env("TWILIO_AUTH_TOKEN") else None
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:  # httpx drops auth on the cross-host redirect
        r = await c.get(url, auth=auth)
        r.raise_for_status()
        return r.content


# ---- Twilio WhatsApp ----

@router.post("/api/whatsapp/webhook")
async def webhook(request: Request):
    ctype = request.headers.get("content-type", "")
    if "json" in ctype:
        return await meta_post(request)
    form = {k: str(v) for k, v in (await request.form()).items()}
    sender = form.get("From", "")[:64]
    base = base_url(request)
    token = env("TWILIO_AUTH_TOKEN")
    if token and not sender.startswith("sim:"):
        sig = request.headers.get("x-twilio-signature", "")
        if not hmac.compare_digest(sig, twilio_signature(token, base + "/api/whatsapp/webhook", form)):
            raise HTTPException(403, "bad signature")
    if not sender:
        raise HTTPException(400, "missing From")
    CHANNEL[sender] = "sim" if sender.startswith("sim:") else "twilio"
    audio = photo = None
    amime = pmime = None
    try:
        if int(form.get("NumMedia") or 0) > 0 and form.get("MediaUrl0"):
            mt = form.get("MediaContentType0", "")
            data = await fetch_media(form["MediaUrl0"], mt)
            if mt.startswith("audio/") and len(data) <= MAX_AUDIO:
                audio, amime = data, mt
            elif mt.startswith("image/") and len(data) <= MAX_PHOTO:
                photo, pmime = data, mt
    except Exception as e:
        log.warning("media fetch failed: %s", type(e).__name__)
    msgs = await run_in_threadpool(run_turn, sender, base, form.get("Body"), audio, amime, photo, pmime)
    return twiml(msgs)


# ---- Meta WhatsApp Cloud API ----

@router.get("/api/whatsapp/webhook")
def meta_verify(request: Request):
    q = request.query_params
    if env("WHATSAPP_VERIFY_TOKEN") and q.get("hub.mode") == "subscribe" \
            and hmac.compare_digest(q.get("hub.verify_token", ""), env("WHATSAPP_VERIFY_TOKEN")):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403, "verify token mismatch")


def meta_enabled():
    return bool(env("WHATSAPP_TOKEN") and env("WHATSAPP_PHONE_ID"))


async def graph(method, path, **kw):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.request(method, path if path.startswith("http") else f"{GRAPH}/{path}",
                            headers={"Authorization": f"Bearer {env('WHATSAPP_TOKEN')}"}, **kw)
        r.raise_for_status()
        return r


async def meta_send(to, msgs):
    if not meta_enabled():
        log.info("meta reply not sent (WHATSAPP_TOKEN / WHATSAPP_PHONE_ID unset): %d message(s)", len(msgs))
        return
    for body, media in msgs:
        payload = {"messaging_product": "whatsapp", "to": to.removeprefix("whatsapp:+"),
                   **({"type": "image", "image": {"link": media, "caption": body[:1000]}} if media
                      else {"type": "text", "text": {"body": body}})}
        try:
            await graph("POST", f"{env('WHATSAPP_PHONE_ID')}/messages", json=payload)
        except Exception as e:
            log.warning("graph send failed: %s", type(e).__name__)


async def meta_post(request):
    raw = await request.body()
    secret = env("WHATSAPP_APP_SECRET")
    if secret:
        want = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(request.headers.get("x-hub-signature-256", ""), want):
            raise HTTPException(403, "bad signature")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "bad json")
    base = base_url(request)
    for entry in body.get("entry", []):
        for ch in entry.get("changes", []):
            for m in ch.get("value", {}).get("messages", []):
                session = "whatsapp:+" + str(m.get("from", ""))[:32]
                CHANNEL[session] = "meta"
                kind = m.get("type")
                text = (m.get("text") or {}).get("body") or (m.get(kind) or {}).get("caption") if kind else None
                audio = photo = amime = pmime = None
                if kind in ("audio", "image") and meta_enabled():
                    try:
                        info = (await graph("GET", m[kind]["id"])).json()
                        data = (await graph("GET", info["url"])).content
                        if kind == "audio" and len(data) <= MAX_AUDIO:
                            audio, amime = data, info.get("mime_type", "audio/ogg")
                        elif kind == "image" and len(data) <= MAX_PHOTO:
                            photo, pmime = data, info.get("mime_type", "image/jpeg")
                    except Exception as e:
                        log.warning("meta media failed: %s", type(e).__name__)
                msgs = await run_in_threadpool(run_turn, session, base, text, audio, amime, photo, pmime)
                await meta_send(session, msgs)
    return {"ok": True}


# ---- delivery back to the thread (used after the web checkout) ----

def send_whatsapp(to, body, media_url=None):
    """Send one WhatsApp message through Twilio's REST API (plain httpx, env credentials). True if Twilio accepted it."""
    sid, tok = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")
    if not (sid and tok):
        return False
    to = to if to.startswith("whatsapp:") else f"whatsapp:{to}"
    data = {"From": env("TWILIO_WHATSAPP_FROM") or "whatsapp:+14155238886", "To": to, "Body": body,
            **({"MediaUrl": media_url} if media_url else {})}
    try:
        r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=data,
                       auth=(sid, tok), timeout=15)
        r.raise_for_status()
        return True
    except Exception as e:
        log.warning("twilio send failed: %s", type(e).__name__)
        return False


async def deliver(session, msgs):
    """Twilio REST for a real Twilio thread, Meta Graph for a Meta thread; otherwise queue for the simulator."""
    ch = CHANNEL.get(session)
    if ch == "meta" and meta_enabled():
        return await meta_send(session, msgs)
    if ch == "twilio" and env("TWILIO_ACCOUNT_SID") and env("TWILIO_AUTH_TOKEN"):
        for body, media in msgs:
            await run_in_threadpool(send_whatsapp, session, body, media)
        return
    OUTBOX[session].extend(msgs)


@router.get("/api/whatsapp/outbox")
def outbox(phone: str):
    """The simulator polls this; only simulator sessions are readable."""
    if not phone.startswith("sim:"):
        raise HTTPException(403, "simulator sessions only")
    q = OUTBOX[phone]
    msgs = [{"body": b, "media": m} for b, m in q]
    q.clear()
    return {"messages": msgs}


# ---- sandbox checkout ----

@router.get("/pay/{order_id}")
def pay_page(order_id: str):
    return FileResponse(STATIC / "pay.html")


@router.get("/api/whatsapp/order/{order_id}")
def order_info(request: Request, order_id: str):
    o = metro.ORDERS.get(order_id)
    if not o:
        raise HTTPException(404, "no such order")
    t = o["trip"]
    return {"id": o["id"], "status": o["status"], "from": t["from"], "to": t["to"], "from_mr": t.get("from_mr"),
            "to_mr": t.get("to_mr"), "passengers": o["passengers"], "fare_inr": t["fare_inr"],
            "total_inr": o["total_inr"], "tickets": [x["id"] for x in o.get("tickets", [])],
            "banner": payments.banner(), "mode": payments.mode(),
            "pay_url": payments.pay_url(o, base_url(request)) if payments.mode() == "razorpay" and o["status"] != "paid" else None,
            # the rider page polls this after the Razorpay tab: hand back the issued tickets (the order id is the capability)
            "issued": [{k: v for k, v in x.items() if k != "session"} for x in o.get("tickets", [])] if o["status"] == "paid" else []}


@router.post("/api/whatsapp/order/{order_id}/pay")
async def pay(order_id: str, request: Request):
    """Same pay path as /api/orders/{id}/pay (the order id is the capability), then send the tickets to the thread."""
    o = metro.ORDERS.get(order_id)
    if not o:
        raise HTTPException(404, "no such order")
    was_paid = o["status"] == "paid"
    r = metro.pay_order(order_id, session=o["session"])
    if "error" in r:
        raise HTTPException(404, r["error"])
    if not was_paid:
        await deliver(o["session"], [("Paid. Your tickets:", None)] + ticket_messages(r["tickets"], base_url(request)))
    return {"status": "paid", "tickets": [t["id"] for t in r["tickets"]]}


async def settle_and_send(order_id, payment_id, paise, base):
    r, first = await run_in_threadpool(payments.settle, order_id, payment_id, paise)
    if "error" not in r and first:
        o = metro.ORDERS[order_id]
        await deliver(o["session"], [("Paid. Your tickets:", None)] + ticket_messages(r["tickets"], base))
    return r


@router.post("/api/payments/razorpay/webhook")
async def razorpay_webhook(request: Request):
    """Server-to-server confirmation: payment_link.paid / payment.captured, signed with RAZORPAY_WEBHOOK_SECRET."""
    raw = await request.body()
    secret = env("RAZORPAY_WEBHOOK_SECRET")
    if not secret or not hmac.compare_digest(request.headers.get("x-razorpay-signature", ""), payments.hmac_hex(secret, raw)):
        raise HTTPException(403, "bad signature")
    ev = await request.json()
    pl = ev.get("payload", {})
    pay_e = pl.get("payment", {}).get("entity", {})
    oid = pl.get("payment_link", {}).get("entity", {}).get("reference_id") or (pay_e.get("notes") or {}).get("order")
    if ev.get("event") in ("payment_link.paid", "payment.captured") and oid and pay_e.get("id") \
            and pay_e.get("status") in ("captured", "authorized"):
        r = await settle_and_send(oid, pay_e["id"], pay_e.get("amount"), base_url(request))
        if "error" in r:
            log.warning("razorpay settle refused: %s", r["error"])
    return {"ok": True}


@router.get("/pay/{order_id}/done")
async def pay_done(order_id: str, request: Request):
    """Razorpay's redirect. Tickets only if its signed query verifies; otherwise the page just shows the order status."""
    q = request.query_params
    pid, link = q.get("razorpay_payment_id", ""), q.get("razorpay_payment_link_id", "")
    msg = f"{link}|{q.get('razorpay_payment_link_reference_id', '')}|{q.get('razorpay_payment_link_status', '')}|{pid}"
    o = metro.ORDERS.get(order_id)
    if o and pid and payments.mode() == "razorpay" and q.get("razorpay_payment_link_reference_id") == order_id \
            and q.get("razorpay_payment_link_status") == "paid" \
            and hmac.compare_digest(q.get("razorpay_signature", ""), payments.hmac_hex(env("RAZORPAY_KEY_SECRET"), msg)):
        await settle_and_send(order_id, pid, o["total_inr"] * 100, base_url(request))  # the signature covers status, not amount
    return FileResponse(STATIC / "pay.html")


@router.get("/api/tickets/{tid}/qr.png")
def ticket_qr_png(tid: str):
    t = metro.TICKETS.get(tid)
    if not t:
        raise HTTPException(404, "no such ticket")
    buf = io.BytesIO()
    segno.make(t["qr"], error="m").save(buf, kind="png", scale=8, border=3)  # white background: WhatsApp needs opaque PNG
    return Response(buf.getvalue(), media_type="image/png")


@router.get("/wa")
def simulator():
    return FileResponse(STATIC / "wa.html")
