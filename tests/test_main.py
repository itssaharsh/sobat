import asyncio

from fastapi.testclient import TestClient

from app import agent, main, metro

c = TestClient(main.app)


def test_talk_runs_off_the_event_loop(monkeypatch):
    def fake(*a, **k):
        try:
            asyncio.get_running_loop()
            return {"on_loop": True}
        except RuntimeError:
            return {"on_loop": False}
    monkeypatch.setattr(agent, "talk", fake)
    assert c.post("/api/talk", data={"session": "s", "text": "hi"}).json() == {"on_loop": False}


def test_trimmed_history_never_starts_with_an_orphan_tool_result():
    from google.genai import types
    u = lambda t: types.Content(role="user", parts=[types.Part.from_text(text=t)])
    call = types.Content(role="model", parts=[types.Part.from_function_call(name="plan_trip", args={})])
    res = types.Content(role="user", parts=[types.Part.from_function_response(name="plan_trip", response={})])
    h = agent._trim([u("a"), call, res, u("b")], keep=2)
    assert [x.parts[0].text for x in h] == ["b"]


def test_reply_to_a_done_request_does_not_reopen_it(monkeypatch):
    monkeypatch.setattr(agent, "staff_reply", lambda *a, **k: {"reply": "ok", "heard": "ok"})
    h = metro.request_help("s", "Aundh", "wheelchair")
    c.post(f"/api/help/{h['request_id']}", json={"status": "done"})
    assert c.post(f"/api/help/{h['request_id']}/reply", data={"text": "x"}).json()["status"] == "done"


def test_photo_content_type_cannot_break_out_of_the_img_src(monkeypatch):
    got = {}
    monkeypatch.setattr(agent, "talk", lambda *a, **k: got.update(k) or {})
    evil = 'image/jpeg" onerror="alert(1)'
    c.post("/api/talk", data={"session": "s"}, files={"photo": ("p.jpg", b"\xff\xd8", evil)})
    assert got["photo_data_url"].startswith("data:image/jpeg;base64,") and '"' not in got["photo_data_url"]


def test_second_guard_cannot_claim_a_taken_request():
    from fastapi.testclient import TestClient
    from app import main, metro
    c = TestClient(main.app)
    rid = metro.request_help("s-guard", "Aundh", "wheelchair")["request_id"]
    assert c.post(f"/api/help/{rid}", json={"status": "accepted", "guard": "Sunil"}).status_code == 200
    assert c.post(f"/api/help/{rid}", json={"status": "accepted", "guard": "Ravi"}).status_code == 409
    assert c.post(f"/api/help/{rid}", json={"status": "accepted", "guard": "Sunil"}).status_code == 200
    assert metro.HELP[rid]["guard"] == "Sunil"
    assert c.get("/guard").status_code == 200


def test_integrations_report_names_not_values(monkeypatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "ACsecretvalue"); monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok"); monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "whatsapp:+1")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_abc"); monkeypatch.setenv("PAYMENTS", "razorpay")
    j = c.get("/api/health/integrations").json()
    assert j["whatsapp_twilio"] is True and j["payments"] == "razorpay (test)" and j["email"] is False
    assert "ACsecretvalue" not in str(j) and "rzp_test_abc" not in str(j)
