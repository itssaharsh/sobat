import json

import pytest
from fastapi.testclient import TestClient

from app import agent, announce
from app.main import app

c = TestClient(app)
ST = "Shivajinagar"


class R:
    def __init__(self, text):
        self.text = text


@pytest.fixture(autouse=True)
def fake_gemini(monkeypatch):
    announce.ITEMS.clear()
    announce._next[0] = 1
    j = {"heard": "गाडी उशिरा", "mr": "गाडी उशिरा आहे.", "hi": "गाड़ी देर से है.", "en": "The train is late."}
    monkeypatch.setattr(agent, "_generate", lambda contents, config: (R("```json\n" + json.dumps(j) + "\n```"), "m"))


def post(**kw):
    return c.post("/api/announce", data={"text": "गाडी उशिरा", **kw})


def test_translation_json_parse():
    r = post(station="all", kind="info").json()
    assert r["texts"] == {"mr": "गाडी उशिरा आहे.", "hi": "गाड़ी देर से है.", "en": "The train is late."}
    assert r["id"] == 1 and r["original"] == "गाडी उशिरा"


def test_bad_json_sends_nothing(monkeypatch):
    monkeypatch.setattr(agent, "_generate", lambda *a: (R("sorry"), "m"))
    assert post().status_code == 503 and announce.ITEMS == []


def test_emergency_fixed_text():
    t = post(kind="emergency").json()["texts"]
    for k in ("mr", "hi", "en"):
        assert t[k].endswith(announce.EMERGENCY_FIXED[k])
    assert "112" in t["en"]


def test_since_filter():
    a, b = post().json()["id"], post().json()["id"]
    assert [i["id"] for i in c.get("/api/announcements", params={"since": a}).json()["items"]] == [b]


def test_station_filter():
    post(station="all")
    post(station=ST)
    post(station="Maan")
    ids = lambda s: [i["station"] for i in c.get("/api/announcements", params={"station": s}).json()["items"]]
    assert ids(ST) == ["all", ST]
    assert ids("maan") == ["all", "Maan"]
    assert post(station="Nowhere").status_code == 400


def test_cap():
    for _ in range(announce.MAX + 5):
        post()
    items = c.get("/api/announcements").json()["items"]
    assert len(items) == announce.MAX and items[-1]["id"] == announce.MAX + 5
