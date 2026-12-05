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
