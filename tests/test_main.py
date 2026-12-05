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


def test_photo_content_type_cannot_break_out_of_the_img_src(monkeypatch):
    got = {}
    monkeypatch.setattr(agent, "talk", lambda *a, **k: got.update(k) or {})
    evil = 'image/jpeg" onerror="alert(1)'
    c.post("/api/talk", data={"session": "s"}, files={"photo": ("p.jpg", b"\xff\xd8", evil)})
    assert got["photo_data_url"].startswith("data:image/jpeg;base64,") and '"' not in got["photo_data_url"]
