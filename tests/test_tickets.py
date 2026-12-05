from fastapi.testclient import TestClient

from app import metro
from app.main import app

c = TestClient(app)
A, B = "Hinjawadi Phase 1", "Wakad Chowk"


def issue():
    q = metro.quote_ticket("s", A, B, 1)
    return metro.pay_order(q["order_id"], session="s")["tickets"][0]


def scan(code, station, direction):
    return c.post("/api/tickets/scan", json={"code": code, "station": station, "direction": direction}).json()


def test_full_journey_and_counts():
    t = issue()
    before = c.get("/api/board").json()["tickets"]
    assert c.get(f"/api/tickets/{t['id']}").json()["state"] == "issued"
    assert scan(t["qr"], A, "in")["state"] == "entered"
    assert c.get(f"/api/tickets/{t['id']}").json()["state"] == "entered"
    r = scan(t["qr"], B, "out")
    assert r["ok"] and r["state"] == "used"
    after = c.get("/api/board").json()["tickets"]
    assert after["entries"] == before["entries"] + 1 and after["exits"] == before["exits"] + 1


def test_wrong_station_and_exit_before_entry():
    t = issue()
    assert scan(t["qr"], B, "in")["reason"] == "wrong_station"
    assert scan(t["qr"], B, "out")["reason"] == "not_entered"
    scan(t["qr"], A, "in")
    assert scan(t["qr"], A, "out")["reason"] == "wrong_station"


def test_reuse():
    t = issue()
    scan(t["qr"], A, "in")
    assert scan(t["qr"], A, "in")["reason"] == "already_inside"
    scan(t["qr"], B, "out")
    for d, s in (("in", A), ("out", B)):
        r = scan(t["qr"], s, d)
        assert not r["ok"] and r["reason"] == "already_used"


def test_bad_signature_and_unknown():
    t = issue()
    forged = t["qr"][:-1] + ("0" if t["qr"][-1] != "0" else "1")
    assert scan(forged, A, "in")["reason"] == "bad_signature"
    assert scan("garbage", A, "in")["reason"] == "bad_signature"
    assert c.get("/api/tickets/TKT-NOPE").status_code == 404
    assert c.post("/api/tickets/scan", json={"code": t["qr"], "station": A, "direction": "x"}).status_code == 422
