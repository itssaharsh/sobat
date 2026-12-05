import json

import pytest
from fastapi.testclient import TestClient

from app import metro, payments
from app.main import app

c = TestClient(app)
SESSION = "sim:+917777"


@pytest.fixture
def rzp(monkeypatch):
    for k, v in {"PAYMENTS": "razorpay", "RAZORPAY_KEY_ID": "rzp_test_abc", "RAZORPAY_KEY_SECRET": "ksec",
                 "RAZORPAY_WEBHOOK_SECRET": "whsec", "PUBLIC_BASE_URL": "https://sobat.example"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PAYMENTS_LIVE", raising=False)
    calls = []

    class R:
        status_code = 200
        def json(self): return {"short_url": "https://rzp.io/i/xyz"}

    monkeypatch.setattr(payments.httpx, "post", lambda url, **kw: calls.append((url, kw)) or R())
    return calls


def quote():
    return metro.ORDERS[metro.quote_ticket(SESSION, "Aundh", "District Court", 2)["order_id"]]


def hook(order, pid="pay_1", amount=None, secret="whsec"):
    body = json.dumps({"event": "payment_link.paid", "payload": {
        "payment_link": {"entity": {"reference_id": order["id"]}},
        "payment": {"entity": {"id": pid, "status": "captured", "amount": amount or order["total_inr"] * 100}}}}).encode()
    return c.post("/api/payments/razorpay/webhook", content=body,
                  headers={"X-Razorpay-Signature": payments.hmac_hex(secret, body)})


def test_link_payload(rzp):
    o = quote()
    assert payments.pay_url(o, "http://x") == "https://rzp.io/i/xyz"
    url, kw = rzp[0]
    assert url == "https://api.razorpay.com/v1/payment_links" and kw["auth"] == ("rzp_test_abc", "ksec")
    j = kw["json"]
    assert j["amount"] == o["total_inr"] * 100 and j["currency"] == "INR" and j["reference_id"] == o["id"]
    assert j["callback_url"] == f"https://sobat.example/pay/{o['id']}/done" and j["upi_link"] is True
    payments.pay_url(o, "http://x")
    assert len(rzp) == 1  # cached
    assert payments.banner() == "TEST MODE: no real money"


def test_fake_pay_is_blocked_in_razorpay_mode(rzp):
    o = quote()
    assert c.post(f"/api/orders/{o['id']}/pay", data={"session": SESSION}).status_code == 404
    assert o["status"] == "awaiting_payment"


def test_webhook_signature_and_idempotency(rzp):
    o = quote()
    assert hook(o, secret="wrong").status_code == 403
    assert o["status"] == "awaiting_payment"
    assert hook(o, amount=100).status_code == 200 and o["status"] == "awaiting_payment"  # amount mismatch
    assert hook(o).status_code == 200 and o["status"] == "paid"
    ids = [t["id"] for t in o["tickets"]]
    assert len(ids) == 2
    hook(o)  # same payment again
    assert [t["id"] for t in o["tickets"]] == ids
    q = c.get("/api/whatsapp/outbox", params={"phone": SESSION}).json()["messages"]
    assert len(q) == 3  # tickets queued once, not twice


def test_callback_needs_valid_signature(rzp):
    o = quote()
    p = {"razorpay_payment_id": "pay_9", "razorpay_payment_link_id": "plink_1",
         "razorpay_payment_link_reference_id": o["id"], "razorpay_payment_link_status": "paid"}
    c.get(f"/pay/{o['id']}/done", params={**p, "razorpay_signature": "forged"})
    assert o["status"] == "awaiting_payment"
    sig = payments.hmac_hex("ksec", f"plink_1|{o['id']}|paid|pay_9")
    assert c.get(f"/pay/{o['id']}/done", params={**p, "razorpay_signature": sig}).status_code == 200
    assert o["status"] == "paid"


def test_live_key_refused_without_flag(monkeypatch):
    monkeypatch.setenv("PAYMENTS", "razorpay")
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_x")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "s")
    with pytest.raises(RuntimeError):
        payments.check_config()
    monkeypatch.setenv("PAYMENTS_LIVE", "1")
    payments.check_config()


def test_sandbox_unchanged(monkeypatch):
    monkeypatch.delenv("PAYMENTS", raising=False)
    o = quote()
    assert payments.pay_url(o, "http://x") == f"http://x/pay/{o['id']}" and payments.banner() == "SANDBOX: no money moves"
    assert c.post(f"/api/whatsapp/order/{o['id']}/pay").json()["status"] == "paid"
