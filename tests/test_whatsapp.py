import os
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app import agent, metro, whatsapp
from app.main import app

c = TestClient(app)
URL = "http://testserver/api/whatsapp/webhook"

@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in ("TWILIO_AUTH_TOKEN", "TWILIO_ACCOUNT_SID", "TWILIO_WHATSAPP_FROM", "PUBLIC_BASE_URL", "WHATSAPP_TOKEN",
              "WHATSAPP_PHONE_ID", "WHATSAPP_APP_SECRET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "vt")


def fake_gemini(monkeypatch, seen):
    """Stands in for Gemini: a ticket request makes a real quote, 'ho' pays the session's last order."""
    def talk(sid, **kw):
        seen.append((sid, kw))
        if kw.get("text") == "ho":
            o = [o for o in metro.ORDERS.values() if o["session"] == sid][-1]
            return {"reply": "Done", "actions": [{"type": "tickets", "data": metro.pay_order(o["id"], session=sid)}]}
        q = metro.quote_ticket(sid, "Aundh", "District Court", 2)
        return {"reply": "Total confirm?", "actions": [{"type": "quote", "data": q}]}
    monkeypatch.setattr(agent, "talk", talk)


def messages(r):
    root = ET.fromstring(r.text)
    assert root.tag == "Response"
    return [(m.findtext("Body"), m.findtext("Media")) for m in root.findall("Message")]


def test_twiml_session_from_and_pay_link(monkeypatch):
    seen = []
    fake_gemini(monkeypatch, seen)
    r = c.post("/api/whatsapp/webhook", data={"From": "whatsapp:+919811111111", "Body": "ticket"})
    assert r.headers["content-type"].startswith("application/xml")
    body, media = messages(r)[0]
    assert seen[0][0] == "whatsapp:+919811111111" and seen[0][1]["text"] == "ticket"
    oid = [o for o in metro.ORDERS if metro.ORDERS[o]["session"] == "whatsapp:+919811111111"][-1]
    assert f"http://testserver/pay/{oid}" in body and "Pay Rs" in body


def test_voice_note_reaches_agent_and_ho_returns_qr_media(monkeypatch):
    seen = []
    fake_gemini(monkeypatch, seen)
    monkeypatch.setattr(whatsapp, "fetch_media", lambda *a, **k: _co(b"OggS"))
    c.post("/api/whatsapp/webhook", data={"From": "whatsapp:+919822222222", "Body": "ticket"})
    r = c.post("/api/whatsapp/webhook", data={"From": "whatsapp:+919822222222", "Body": "ho"})
    msgs = messages(r)
    assert len(msgs) == 2 and all(m[1].endswith("/qr.png") for m in msgs)
    assert c.get(msgs[0][1].replace("http://testserver", "")).content[:4] == b"\x89PNG"
    c.post("/api/whatsapp/webhook", data={"From": "whatsapp:+919833333333", "NumMedia": "1",
                                          "MediaUrl0": "https://api.twilio.com/m/1", "MediaContentType0": "audio/ogg"})
    assert seen[-1][1]["audio"] == b"OggS" and seen[-1][1]["audio_mime"] == "audio/ogg"


async def _co(v):
    return v


def test_twilio_signature(monkeypatch):
    fake_gemini(monkeypatch, [])
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    form = {"From": "whatsapp:+919844444444", "Body": "hi"}
    assert c.post("/api/whatsapp/webhook", data=form).status_code == 403
    assert c.post("/api/whatsapp/webhook", data=form, headers={"X-Twilio-Signature": "nope"}).status_code == 403
    sig = whatsapp.twilio_signature("secret", URL, form)
    assert c.post("/api/whatsapp/webhook", data=form, headers={"X-Twilio-Signature": sig}).status_code == 200
    # known vector from Twilio's docs algorithm shape: signature depends on every param
    assert sig != whatsapp.twilio_signature("secret", URL, {**form, "Body": "x"})
    # the simulator needs no signature
    assert c.post("/api/whatsapp/webhook", data={"From": "sim:+91", "Body": "hi"}).status_code == 200


def test_meta_verify_handshake():
    ok = c.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "1234"})
    assert ok.status_code == 200 and ok.text == "1234"
    bad = c.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"})
    assert bad.status_code == 403


def test_meta_post_logs_only_without_token(monkeypatch):
    seen = []
    fake_gemini(monkeypatch, seen)
    body = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "919855555555", "type": "text", "text": {"body": "ticket"}}]}}]}]}
    assert c.post("/api/whatsapp/webhook", json=body).json() == {"ok": True}
    assert seen[0][0] == "whatsapp:+919855555555"


def test_checkout_pays_and_queues_tickets_for_simulator(monkeypatch):
    fake_gemini(monkeypatch, [])
    c.post("/api/whatsapp/webhook", data={"From": "sim:+910001", "Body": "ticket"})
    oid = [o for o in metro.ORDERS if metro.ORDERS[o]["session"] == "sim:+910001"][-1]
    info = c.get(f"/api/whatsapp/order/{oid}").json()
    assert info["status"] == "awaiting_payment" and info["passengers"] == 2 and "session" not in info
    assert c.get(f"/pay/{oid}").status_code == 200
    assert c.post(f"/api/whatsapp/order/{oid}/pay").json()["status"] == "paid"
    out = c.get("/api/whatsapp/outbox", params={"phone": "sim:+910001"}).json()["messages"]
    assert len(out) == 3 and out[1]["media"].endswith("/qr.png")
    assert c.get("/api/whatsapp/outbox", params={"phone": "sim:+910001"}).json()["messages"] == []
    assert c.get("/api/whatsapp/outbox", params={"phone": "whatsapp:+91"}).status_code == 403


@pytest.mark.skipif(not os.environ.get("TWILIO_ACCOUNT_SID") or not os.environ.get("TWILIO_TEST_TO"),
                    reason="live Twilio smoke: set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_TEST_TO")
def test_live_twilio_send():
    assert whatsapp.send_whatsapp(os.environ["TWILIO_TEST_TO"], "Sobat smoke test (sandbox)")
