import re

import pytest
from fastapi.testclient import TestClient

from app import authority, main, metro, reports
from app.whatsapp import twilio_signature

BASE = "https://sobat.example"
ENV = ("AUTHORITY_CALL_TO", "AUTHORITY_EMAIL_TO", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_VOICE_FROM",
       "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "PUBLIC_BASE_URL")


@pytest.fixture(autouse=True)
def net(monkeypatch):
    """Twilio, SMTP, Gemini and TTS are all mocked; `calls` records anything that would have left the machine."""
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    metro.REPORTS.clear()
    authority._SENT.clear()
    authority.AUDIO.clear()
    calls = []
    monkeypatch.setattr(authority, "_smtp_send", lambda m: calls.append(("smtp", m)))
    monkeypatch.setattr(authority, "_twilio_call", lambda sid, tok, data: calls.append(("call", data)) or {"sid": "CA123"})
    monkeypatch.setattr(authority, "_gemini", lambda p: "ENGLISH\nLift is out of order at gate 2.\nMARATHI\nलिफ्ट बंद आहे.")
    monkeypatch.setattr(authority.agent, "speak", lambda text, lang: (b"mp3", "audio/mpeg"))
    yield calls
    metro.REPORTS.clear()


def live_env(monkeypatch, **kw):
    for k, v in dict(AUTHORITY_CALL_TO="+919999900000", AUTHORITY_EMAIL_TO="me@example.com", TWILIO_ACCOUNT_SID="AC1",
                     TWILIO_AUTH_TOKEN="tok", TWILIO_VOICE_FROM="+15550001111", SMTP_HOST="smtp.gmail.com",
                     SMTP_USER="u@gmail.com", SMTP_PASSWORD="app", PUBLIC_BASE_URL=BASE, **kw).items():
        monkeypatch.setenv(k, v)


def rep(consent=True, desc="lift stuck"):
    r = metro.REPORTS[reports.file("s1", "Aundh", "lift_escalator", desc, "high", photo="data:image/jpeg;base64,AAAA",
                                   heard="lift band aahe", location_hint="gate 2")["report_id"]]
    r["consent"] = consent
    return r


def test_filing_sends_nothing_and_no_send_without_staff_confirm(net, monkeypatch):
    live_env(monkeypatch)
    r = rep()
    assert net == []  # filing never sends
    c = TestClient(main.app)
    assert c.post(f"/api/reports/{r['id']}/send-authority", json={}).status_code == 409
    assert c.post(f"/api/reports/{r['id']}/send-authority", json={"confirm": "yes"}).status_code == 409
    assert net == []


def test_no_send_without_explicit_destination_env(net):
    r = rep()
    with pytest.raises(authority.Refused):
        authority.send(r, BASE, True)
    assert net == []


@pytest.mark.parametrize("k,v", [("AUTHORITY_CALL_TO", "1800 270 5501"), ("AUTHORITY_CALL_TO", "+91 1800 270 5501"),
                                 ("AUTHORITY_EMAIL_TO", "customercare.pmrp@mahametro.org"), ("AUTHORITY_EMAIL_TO", "x@mahametro.org")])
def test_official_contacts_are_refused(net, monkeypatch, k, v):
    live_env(monkeypatch)
    monkeypatch.setenv(k, v)
    with pytest.raises(authority.Refused):
        authority.send(rep(), BASE, True)
    assert net == []


def test_send_email_with_attachment_subject_and_bilingual_body(net, monkeypatch):
    live_env(monkeypatch)
    r = rep()
    done = authority.send(r, BASE, True)
    msg = next(x[1] for x in net if x[0] == "smtp")
    assert msg["To"] == "me@example.com" and done["email_to"] == "me@example.com"
    assert msg["Subject"] == f"[Sobat] high lift_escalator at Aundh · {r['id']}"
    body = msg.get_body().get_content()
    assert "ENGLISH" in body and "लिफ्ट" in body and "lift band aahe" in body
    assert [p.get_content_type() for p in msg.iter_attachments()] == ["image/jpeg"]
    assert r["status"] == "sent_to_authority"


def test_email_has_fallback_template_and_no_photo_without_consent(net, monkeypatch):
    live_env(monkeypatch)
    monkeypatch.setattr(authority, "_gemini", lambda p: (_ for _ in ()).throw(RuntimeError("down")))
    r = rep(consent=False)
    authority.send(r, BASE, True)
    msg = next(x[1] for x in net if x[0] == "smtp")
    body = msg.get_body().get_content()
    assert "MARATHI" in body and r["id"] in body and list(msg.iter_attachments()) == []


def test_call_twiml_shape_and_audio_urls(net, monkeypatch):
    live_env(monkeypatch)
    r = rep()
    authority.send(r, BASE, True)
    data = next(x[1] for x in net if x[0] == "call")
    assert data["To"] == "+919999900000" and data["From"] == "+15550001111"
    assert data["StatusCallback"] == f"{BASE}/api/reports/{r['id']}/call-status"
    xml = data["Twiml"]
    assert f'<Gather numDigits="1" action="{BASE}/api/reports/{r["id"]}/call-ack"' in xml
    plays = re.findall(r"<Play>(.*?)</Play>", xml)
    assert len(plays) == 2 and all(p.startswith(BASE + "/api/call-audio/") for p in plays)
    c = TestClient(main.app)
    assert c.get(plays[0].replace(BASE, "")).content == b"mp3"
    assert "call_placed" in [t["status"] for t in r["timeline"]]


def test_call_falls_back_to_say_when_tts_fails(net, monkeypatch):
    live_env(monkeypatch)
    monkeypatch.setattr(authority.agent, "speak", lambda t, l: (_ for _ in ()).throw(RuntimeError("tts")))
    authority.send(rep(), BASE, True)
    xml = next(x[1] for x in net if x[0] == "call")["Twiml"]
    assert "<Play>" not in xml and '<Say language="en-IN">' in xml


def test_gather_press_1_acknowledges_press_2_repeats_signature_checked(net, monkeypatch):
    live_env(monkeypatch)
    r = rep()
    authority.send(r, BASE, True)
    c = TestClient(main.app)
    url = f"/api/reports/{r['id']}/call-ack"

    def post(digit, sign=True):
        form = {"Digits": digit}
        h = {"x-twilio-signature": twilio_signature("tok", BASE + url, form) if sign else "bad"}
        return c.post(url, data=form, headers=h)

    assert post("1", sign=False).status_code == 403 and "ack" not in r["authority"]
    assert "<Gather" in post("2").text
    assert post("1").status_code == 200
    assert r["status"] == "acknowledged" and r["authority"]["ack"]
    assert "acknowledged_by_authority" in [t["status"] for t in r["timeline"]]


def test_call_status_callback_records_answered_once(net, monkeypatch):
    live_env(monkeypatch)
    r = rep()
    authority.send(r, BASE, True)
    c = TestClient(main.app)
    url = f"/api/reports/{r['id']}/call-status"
    for st in ("ringing", "in-progress", "in-progress", "completed"):
        form = {"CallSid": "CA123", "CallStatus": st}
        assert c.post(url, data=form, headers={"x-twilio-signature": twilio_signature("tok", BASE + url, form)}).status_code == 204
    assert [t["status"] for t in r["timeline"] if t["status"].startswith("call_")] == ["call_placed", "call_answered", "call_completed"]


def test_rate_limits_one_per_report_ten_per_hour(net, monkeypatch):
    live_env(monkeypatch)
    r = rep()
    authority.send(r, BASE, True)
    with pytest.raises(authority.Refused):
        authority.send(r, BASE, True)  # already called and emailed
    assert len(net) == 2
    for w in ("alpha", "bravo", "charlie", "delta"):  # 2 sends so far + 4 reports x 2 = 10
        authority.send(rep(desc=w), BASE, True)
    with pytest.raises(authority.Refused, match="per hour"):
        authority.send(rep(desc="echo"), BASE, True)
    assert len(net) == 10
