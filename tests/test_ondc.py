import pytest

from app import metro, ondc, ondc_mock_bpp


@pytest.fixture(autouse=True)
def _mode(monkeypatch):
    monkeypatch.setattr(ondc, "MODE", "mock")
    monkeypatch.setattr(ondc, "TIMEOUT", 3.0)
    monkeypatch.setenv("TICKETING", "ondc")


def test_signature_round_trip_and_tamper():
    priv, pub = ondc.gen_keypair()
    body = ondc.body_bytes({"context": {"action": "search"}, "message": {}})
    h = ondc.sign_header(body, priv, "buyer.example", "k1", created=1000)
    assert h.startswith('Signature keyId="buyer.example|k1|ed25519",algorithm="ed25519",created="1000",expires="4600"')
    assert 'headers="(created) (expires) digest"' in h
    assert ondc.verify_header(h, body, pub, now=1500)
    assert not ondc.verify_header(h, body + b" ", pub, now=1500)  # body changed
    assert not ondc.verify_header(h, body, ondc.gen_keypair()[1], now=1500)  # wrong key
    assert not ondc.verify_header(h, body, pub, now=5000)  # expired
    assert not ondc.verify_header("garbage", body, pub)


def test_context_fields():
    c = ondc.build_search("t1", "A", "B")["context"]
    for k in ("domain", "action", "bap_id", "bap_uri", "transaction_id", "message_id", "timestamp", "ttl"):
        assert c[k]
    assert c["domain"] == "ONDC:TRV11" and c["location"]["city"]["code"] == "std:020"


def test_full_mock_flow_issues_working_tickets():
    q = metro.quote_ticket("s1", "District Court", "Hinjawadi Phase 1", 2)
    expected = metro.plan_trip("District Court", "Hinjawadi Phase 1")["fare_inr"]
    assert q["fare_inr"] == expected and q["total_inr"] == 2 * expected
    paid = metro.pay_order(q["order_id"], session="s1")
    assert paid["status"] == "paid" and len(paid["tickets"]) == 2
    t = paid["tickets"][0]
    assert t["qr"].startswith("MOCK-ONDC|") and metro.verify_ticket(t["qr"]) and not metro.verify_ticket(t["qr"] + "x")
    assert metro.TICKETS[t["id"]] is t
    assert metro.pay_order(q["order_id"], session="s1")["tickets"] == paid["tickets"]  # no second confirm
    assert metro.ORDERS[q["order_id"]]["seller_order_id"]


def test_status_and_unknown_trip():
    q = ondc.quote("Maan", "District Court (Pink Line)", 1)
    oid, tickets = ondc.confirm(q)
    ondc.expect(q["txn"])
    assert ondc.status(q, oid)[2][0]["number"] == tickets[0]["number"]
    ondc.forget(q["txn"])
    with pytest.raises(ondc.OndcError):
        ondc.quote("Maan", "Nowhere", 1)


def test_timeout_when_seller_is_silent(monkeypatch):
    monkeypatch.setattr(ondc_mock_bpp, "DELAY", 30)  # callback arrives long after the wait ends
    monkeypatch.setattr(ondc, "TIMEOUT", 0.2)
    r = metro.quote_ticket("s1", "Maan", "District Court", 1)
    assert r["error"] == "ticketing unavailable, try again" and "timeout" in r["detail"]


def test_callback_endpoint_rejects_unknown_or_unsigned():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/ondc/on_search", json={"context": {"transaction_id": "nope", "action": "on_search"}}).status_code == 401
    assert c.post("/mock-bpp/search", content=b"{}").json()["message"]["ack"]["status"] == "NACK"


def test_sandbox_unchanged(monkeypatch):
    monkeypatch.setenv("TICKETING", "sandbox")
    q = metro.quote_ticket("s2", "District Court", "Hinjawadi Phase 1", 1)
    assert q["order_id"].startswith("ORD-") and metro.ORDERS[q["order_id"]]["seller"] is None
    t = metro.pay_order(q["order_id"], session="s2")["tickets"][0]
    assert not t["qr"].startswith("MOCK") and "ondc" not in t and metro.verify_ticket(t["qr"])


def test_settlement_is_total_minus_finder_fee():
    from app import ondc
    m = ondc.build_init("t1", {"bpp_id": "b", "bpp_uri": "https://b", "item_id": "i", "count": 1, "provider_id": "p"}, {}, "100")
    tags = str(m["message"]["order"]["tags"])
    assert f"{100 * (1 - float(ondc.FINDER_FEE_PCT) / 100):.2f}" in tags
