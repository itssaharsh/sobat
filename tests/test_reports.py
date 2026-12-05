import pytest
from fastapi.testclient import TestClient

from app import agent, main, metro, reports

ST = "Aundh"


@pytest.fixture(autouse=True)
def clean():
    metro.REPORTS.clear()
    yield
    metro.REPORTS.clear()


def file(session="s1", category="cleanliness", desc="spilled water near gate 2", **kw):
    return reports.file(session, ST, category, desc, **kw)


@pytest.mark.parametrize("cat", ["unattended_item", "safety_hazard"])
def test_critical_categories_ignore_model_severity(cat):
    r = file(category=cat, severity="low")
    assert r["severity"] == "critical" and r["emergency"]
    assert metro.REPORTS[r["report_id"]]["severity"] == "critical"


def test_other_severity_kept_and_legacy_safety_maps():
    assert file(severity="high")["severity"] == "high"
    assert file(severity="bogus", desc="other thing")["severity"] == "medium"
    assert file(category="safety")["category"] == "safety_hazard"


def test_emergency_flag_set_by_code_through_agent_tool():
    # No Gemini call: the tool layer alone marks the emergency, and talk() swaps the reply for SOS_REPLY.
    actions = []
    agent._run_tool("report_issue", {"category": "unattended_item", "description": "black bag on platform"},
                    "s1", {"station": ST}, None, actions)
    assert actions[0]["data"]["emergency"] is True
    assert "112" in agent.SOS_REPLY["en"]


def test_dedupe_within_window_counts_riders():
    a = file("s1", now=1000)
    b = file("s2", desc="water spilled at gate 2", now=1000 + 29 * 60)
    assert b["duplicate"] and b["report_id"] == a["report_id"] and b["riders"] == 2
    assert len(metro.REPORTS) == 1
    assert file("s2", desc="water spilled at gate 2", now=1100)["riders"] == 2  # same rider is not +1 again


def test_no_dedupe_outside_window_or_different_station_category_text():
    file("s1", now=1000)
    assert not file("s2", now=1000 + 31 * 60)["duplicate"]
    assert not reports.file("s3", "Wakad Chowk", "cleanliness", "spilled water near gate 2", now=1000)["duplicate"]
    assert not file("s4", category="other", now=1000)["duplicate"]
    assert not file("s5", desc="lift stuck broken door", now=1000)["duplicate"]


def test_lifecycle_forward_only_with_timestamps():
    r = metro.REPORTS[file()["report_id"]]
    assert reports.advance(r, "acknowledged") is None
    assert reports.advance(r, "assigned") == "assigned needs a staff name"
    assert reports.advance(r, "assigned", "Ravi") is None and r["assignee"] == "Ravi"
    assert reports.advance(r, "acknowledged")  # no going back
    assert reports.advance(r, "fixed") is None
    assert reports.advance(r, "open") and reports.advance(r, "assigned", "X") and reports.advance(r, "fixed")
    assert [t["status"] for t in r["timeline"]] == ["open", "triaged", "acknowledged", "assigned", "fixed"]
    assert all(t["t"] for t in r["timeline"])


def test_board_sorted_severity_then_age():
    old_low = file("a", desc="litter", severity="low", now=1000)
    new_high = file("b", category="lift_escalator", desc="lift down", severity="high", now=2000)
    old_high = file("c", category="ticketing_gate", desc="gate jammed", severity="high", now=1500)
    crit = file("d", category="unattended_item", desc="bag", now=3000)
    ids = [r["id"] for r in sorted(metro.REPORTS.values(), key=reports.sort_key)]
    assert ids == [x["report_id"] for x in (crit, old_high, new_high, old_low)]


def test_lost_and_found_found_notifies_rider():
    c = TestClient(main.app)
    a = reports.file("rider1", ST, "lost_and_found", "blue umbrella with wooden handle")
    b = reports.file("rider2", ST, "lost_and_found", "blue umbrella with wooden handle")
    assert a["report_id"] != b["report_id"] and a["severity"] != "critical"  # never merged
    rid = a["report_id"]
    assert c.post(f"/api/reports/{rid}", json={"status": "found"}).status_code == 200
    mine = c.get("/api/me/rider1").json()["reports"][0]
    assert mine["status"] == "found" and mine["found_at"] == "Found, collect at Aundh counter"
    assert c.get("/api/me/rider2").json()["reports"][0]["status"] == "triaged"
    assert c.post(f"/api/reports/{rid}", json={"status": "acknowledged"}).status_code == 409
    other = file()["report_id"]
    assert c.post(f"/api/reports/{other}", json={"status": "found"}).status_code == 409


def test_board_hides_sessions():
    file()
    rep = TestClient(main.app).get("/api/board").json()["reports"][0]
    assert "session" not in rep and "sessions" not in rep


# ---------------- authority hand-off ----------------
BASE = "https://sobat.example"
ENV = ("AUTHORITY_CHANNEL", "AUTHORITY_WHATSAPP_TO", "AUTHORITY_EMAIL_TO", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
       "TWILIO_WHATSAPP_FROM", "SMTP_HOST")


@pytest.fixture
def net(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    calls = []
    monkeypatch.setattr(reports, "_twilio_post", lambda url, data, auth: calls.append(("twilio", url, data)) or {})
    monkeypatch.setattr(reports, "_smtp_send", lambda m: calls.append(("smtp", m)))
    return calls


def _rep():
    return metro.REPORTS[file(heard="paani saandla aahe", photo="data:image/jpeg;base64,AAAA", location_hint="gate 2")["report_id"]]


def test_complaint_format_and_consent_gates_photo(net):
    r = _rep()
    f = reports.complaint(r, BASE)["fields"]
    assert f["complaint_id"] == r["id"] and f["station"] == "Aundh" and f["location_hint"] == "gate 2"
    assert f["rider_original_words"] == "paani saandla aahe" and f["timestamp_ist"].endswith("IST")
    assert f["photo_url"] is None and f["rider_consent"] is False
    r["consent"] = True
    c = reports.complaint(r, BASE)
    assert c["fields"]["photo_url"] == f"{BASE}/api/reports/{r['id']}/photo" and "Rider consent: True" in c["text"]


def test_default_sends_nothing_and_gives_official_mailto(net):
    r = _rep()
    out = reports.deliver(r, BASE)
    assert out["sent"] is False and net == [] and r["status"] == "triaged"
    assert out["link"].startswith("mailto:" + reports.AUTHORITY["email"]["value"])


def test_whatsapp_adapter_uses_twilio_with_media_to_env_number(net, monkeypatch):
    for k, v in dict(AUTHORITY_CHANNEL="whatsapp", TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t",
                     TWILIO_WHATSAPP_FROM="+14155238886", AUTHORITY_WHATSAPP_TO="+919999900000").items():
        monkeypatch.setenv(k, v)
    r = _rep()
    r["consent"] = True
    assert reports.deliver(r, BASE)["sent"] and r["status"] == "sent_to_authority"
    _, url, data = net[0]
    assert "AC1" in url and data["To"] == "whatsapp:+919999900000" and data["MediaUrl"].endswith("/photo")


def test_email_adapter_and_unknown_channel(net, monkeypatch):
    monkeypatch.setenv("AUTHORITY_CHANNEL", "email")
    monkeypatch.setenv("AUTHORITY_EMAIL_TO", "me@example.com")
    assert reports.deliver(_rep(), BASE)["sent"] and net[0][1]["To"] == "me@example.com"
    net.clear()
    monkeypatch.setenv("AUTHORITY_CHANNEL", "fax")
    assert reports.channel() is None and not reports.deliver(_rep(), BASE)["sent"] and net == []


def test_rider_tap_is_consent_and_photo_gated(net):
    c = TestClient(main.app)
    r = _rep()
    assert c.get(f"/api/reports/{r['id']}/photo").status_code == 404
    assert c.post(f"/api/reports/{r['id']}/consent", data={"session": "stranger"}).status_code == 404
    j = c.post(f"/api/reports/{r['id']}/consent", data={"session": "s1"}).json()
    assert r["consent"] and "link" in j and net == []
    assert c.get(f"/api/reports/{r['id']}/photo").status_code == 200
