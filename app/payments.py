"""Payment rails: PAYMENTS=sandbox (default, nothing real) or PAYMENTS=razorpay (Razorpay Payment Links; test keys by default).

Tickets are issued only after the server has verified Razorpay's signature (webhook, or the callback's signed query).
"""
import hashlib
import hmac
import logging
import os
import threading

import httpx

from . import metro

log = logging.getLogger("sobat.payments")
API = "https://api.razorpay.com/v1"
_seen, _lock = set(), threading.Lock()  # payment ids already turned into tickets (shortcut: in memory, one instance)


def env(k):
    return os.environ.get(k, "").strip()


def mode():
    return "razorpay" if env("PAYMENTS").lower() == "razorpay" else "sandbox"


def is_test():
    return mode() == "sandbox" or env("RAZORPAY_KEY_ID").startswith("rzp_test_")


def banner():
    if mode() == "sandbox":
        return "SANDBOX: no money moves"
    return "TEST MODE: no real money" if is_test() else "LIVE PAYMENTS"


def check_config():
    """Refuse to start on a live key unless PAYMENTS_LIVE=1; refuse a half-configured razorpay mode."""
    if mode() != "razorpay":
        return
    if not (env("RAZORPAY_KEY_ID") and env("RAZORPAY_KEY_SECRET")):
        raise RuntimeError("PAYMENTS=razorpay needs RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET")
    if env("RAZORPAY_KEY_ID").startswith("rzp_live_") and env("PAYMENTS_LIVE") != "1":
        raise RuntimeError("live Razorpay key refused: set PAYMENTS_LIVE=1 to take real money")


def hmac_hex(secret, data):
    return hmac.new(secret.encode(), data if isinstance(data, bytes) else data.encode(), hashlib.sha256).hexdigest()


def create_link(order, base):
    """Razorpay Payment Link for the order; returns its short_url. reference_id is the order id."""
    body = {"amount": order["total_inr"] * 100, "currency": "INR", "reference_id": order["id"],
            "description": f"Pune Metro {order['trip']['from']} to {order['trip']['to']}, {order['passengers']} rider(s)",
            "callback_url": f"{(env('PUBLIC_BASE_URL') or base).rstrip('/')}/pay/{order['id']}/done",
            "callback_method": "get", "notes": {"order": order["id"]}}
    auth = (env("RAZORPAY_KEY_ID"), env("RAZORPAY_KEY_SECRET"))
    for upi in (True, False):  # UPI-only link first; fall back to a normal link if the account does not allow it
        r = httpx.post(f"{API}/payment_links", json={**body, **({"upi_link": True} if upi else {})}, auth=auth, timeout=15)
        if r.status_code < 300:
            return r.json()["short_url"]
        log.warning("razorpay link failed (%s, upi_link=%s)", r.status_code, upi)
    raise RuntimeError("razorpay payment link failed")


def pay_url(order, base):
    """Where the rider pays: our sandbox page, or the Razorpay link (cached on the order)."""
    if mode() == "sandbox":
        return f"{base}/pay/{order['id']}"
    if "rzp_url" not in order:
        try:
            order["rzp_url"] = create_link(order, base)
        except Exception as e:
            log.warning("razorpay link error: %s", type(e).__name__)
            return f"{base}/pay/{order['id']}"
    return order["rzp_url"]


def settle(order_id, payment_id, paise):
    """Issue tickets for a verified payment. Returns (result, first_time); one payment id never pays twice."""
    o = metro.ORDERS.get(order_id)
    if not o:
        return {"error": "no such order"}, False
    if paise != o["total_inr"] * 100:
        return {"error": "amount mismatch"}, False
    with _lock:
        if payment_id in _seen:
            return metro.pay_order(order_id, session=o["session"], gateway=True), False
        _seen.add(payment_id)
    first = o["status"] != "paid"
    return metro.pay_order(order_id, session=o["session"], gateway=True), first


check_config()
