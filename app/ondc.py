"""ONDC buyer-side (BAP) adapter for Pune Metro ticketing: Beckn builders/parsers, request signing, async callbacks.

Spec followed (fetched 2026-12-05):
  - Metro payloads: github.com/ONDC-Official/mobility-specification, branch `draft-TRV11-2.1.0`,
    commit 8882ee71c7a33daa8e90b2e25254923299a50811 (2026-10-06), domain ONDC:TRV11, context.version 2.1.0,
    examples under api/components/examples/metro/{search,on_search,select,on_select,init,on_init,confirm,on_confirm,status}.
    Its README lists v2.0.1 (20 Aug 2024, beckn core 1.2.0) as the last tagged release; 2.1.0 is the draft branch the
    metro examples live on, and its change log is dated through May 2026.
  - Signing: github.com/ONDC-Official/developer-docs registry/signing-verification.md (commit 49fbb7375ada4d70fce63893e97a99d22f35e26e)
    and the Python reference utilities/signing_and_verification/python/cryptic_utils.py in ONDC-Official/reference-implementations
    (commit 8105e9c57677dbbca22c9fdca897f19454ba5b01).
  - Gateway URLs: ONDC-Official/automation-api-service src/config/registryGatewayConfig.ts. NOTE the developer-docs onboarding
    page marks the *staging registry* as DECOMMISSIONED; pre-prod is the live test environment (see docs/ondc.md).

INFERRED (not in the spec, verify against Maha-Metro's real seller app):
  - station codes (upper-cased station name with underscores); real BPP codes will differ, so on_search is the source of truth.
  - city code std:020 for Pune (as the brief says); the seller's own catalog decides which items/providers exist.
  - one provider / one SJT item per station pair; real catalogs may add RJT, passes, several providers.
  - the QR `authorization.token` is a base64 PNG in the spec examples; a plain string is also tolerated.
  - payment: BAP-collected, the payment reference we send is our own id (no real payment gateway here).
  - inbound signature check pins the seller key from env/registry-less config; production must use the registry /v2.0/lookup.
"""
import base64
import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi import APIRouter, HTTPException, Request

DOMAIN, VERSION, CITY = "ONDC:TRV11", "2.1.0", "std:020"
MODE = os.environ.get("ONDC_MODE", "mock")  # mock | live
SUBSCRIBER_ID = os.environ.get("ONDC_SUBSCRIBER_ID", "sobat.example.com")
UNIQUE_KEY_ID = os.environ.get("ONDC_UNIQUE_KEY_ID", "dev-key-1")
GATEWAY_URL = os.environ.get("ONDC_GATEWAY_URL", "https://staging.gateway.proteantech.in").rstrip("/")
BAP_URI = os.environ.get("ONDC_BAP_URI", f"https://{SUBSCRIBER_ID}/ondc")
FINDER_FEE_PCT = os.environ.get("ONDC_FINDER_FEE_PCT", "1")
TIMEOUT = float(os.environ.get("ONDC_TIMEOUT_S", "20"))
# seller subscriber_id -> base64 Ed25519 public key. shortcut: pinned keys; replace with registry /v2.0/lookup before go-live.
BPP_KEYS = json.loads(os.environ.get("ONDC_BPP_PUBLIC_KEYS", "{}") or "{}")

_key = None


class OndcError(Exception):
    pass


# ---------------- keys and signing ----------------
def gen_keypair():
    """ONDC format: private = base64(seed32 + pub32) (libsodium style), public = base64(pub32)."""
    k = Ed25519PrivateKey.generate()
    seed = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(seed + pub).decode(), base64.b64encode(pub).decode()


def _priv(b64):
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(b64)[:32])


def public_key_of(priv_b64):
    return base64.b64encode(_priv(priv_b64).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def signing_key():
    """Our private key from ONDC_SIGNING_PRIVATE_KEY; mock mode falls back to an in-memory dev key (never persisted)."""
    global _key
    if _key is None:
        _key = os.environ.get("ONDC_SIGNING_PRIVATE_KEY", "")
        if not _key:
            if MODE != "mock":
                raise OndcError("ONDC_SIGNING_PRIVATE_KEY is not set")
            _key = gen_keypair()[0]
    return _key


def body_bytes(payload):
    return json.dumps(payload, separators=(",", ":")).encode()  # sign exactly the bytes we send


def _digest(body):
    return base64.b64encode(hashlib.blake2b(body, digest_size=64).digest()).decode()  # BLAKE-512


def _signing_string(created, expires, body):
    return f"(created): {created}\n(expires): {expires}\ndigest: BLAKE-512={_digest(body)}"


def sign_header(body, priv_b64=None, subscriber_id=None, key_id=None, created=None, ttl=3600):
    created = int(created if created is not None else time.time())
    expires = created + ttl
    sig = base64.b64encode(_priv(priv_b64 or signing_key()).sign(_signing_string(created, expires, body).encode())).decode()
    return (f'Signature keyId="{subscriber_id or SUBSCRIBER_ID}|{key_id or UNIQUE_KEY_ID}|ed25519",algorithm="ed25519",'
            f'created="{created}",expires="{expires}",headers="(created) (expires) digest",signature="{sig}"')


def verify_header(header, body, public_b64, now=None):
    """True only if the header parses, is inside its created..expires window, and the Ed25519 signature matches."""
    try:
        p = dict(re.findall(r'(\w+)="([^"]*)"', header or ""))
        if p["keyId"].split("|")[2] != p["algorithm"] or p["algorithm"] != "ed25519":
            return False
        created, expires = int(p["created"]), int(p["expires"])
        if not created <= (now if now is not None else time.time()) <= expires:
            return False
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(
            base64.b64decode(p["signature"]), _signing_string(created, expires, body).encode())
        return True
    except Exception:
        return False


def key_subscriber(header):
    m = re.search(r'keyId="([^|"]*)\|', header or "")
    return m.group(1) if m else None


# ---------------- builders ----------------
def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"


def station_code(name):
    return re.sub(r"[^A-Z0-9]+", "_", re.sub(r"\(.*?\)", "", name).upper()).strip("_")


def context(action, txn, bpp_id=None, bpp_uri=None):
    c = {"domain": DOMAIN, "action": action, "version": VERSION,
         "location": {"country": {"code": "IND"}, "city": {"code": CITY}},
         "bap_id": SUBSCRIBER_ID, "bap_uri": BAP_URI, "transaction_id": txn, "message_id": str(uuid.uuid4()),
         "timestamp": _now(), "ttl": "PT30S"}
    if bpp_id:
        c.update(bpp_id=bpp_id, bpp_uri=bpp_uri)
    return c


def _terms(**extra):
    vals = {"BUYER_FINDER_FEES_PERCENTAGE": FINDER_FEE_PCT, "STATIC_TERMS": f"{BAP_URI}/terms", **extra}
    return [{"descriptor": {"code": "BAP_TERMS", "name": "BAP Terms of Engagement"}, "display": False,
             "list": [{"descriptor": {"code": k}, "value": str(v)} for k, v in vals.items()]}]


def build_search(txn, from_code, to_code):
    stop = lambda t, c: {"type": t, "location": {"descriptor": {"code": c}}}
    return {"context": context("search", txn),
            "message": {"intent": {"fulfillment": {"stops": [stop("START", from_code), stop("END", to_code)],
                                                   "vehicle": {"category": "METRO"}},
                                   "payment": {"collected_by": "BAP"}, "tags": _terms()}}}


def _order_ref(ctx, item_id, count, provider_id):
    return {"context": ctx, "message": {"order": {"items": [{"id": item_id, "quantity": {"selected": {"count": count}}}],
                                                    "provider": {"id": provider_id}}}}


def build_select(txn, sel):
    return _order_ref(context("select", txn, sel["bpp_id"], sel["bpp_uri"]), sel["item_id"], sel["count"], sel["provider_id"])


def build_init(txn, sel, billing, settlement_amount):
    m = build_select(txn, sel)
    m["context"]["action"] = "init"
    o = m["message"]["order"]
    o["billing"] = billing
    o["payments"] = [{"collected_by": "BAP", "status": "NOT_PAID", "type": "PRE_ORDER"}]
    # the buyer app collects (collected_by BAP) and settles the total minus its finder fee to the seller
    net = round(float(settlement_amount) * (1 - float(FINDER_FEE_PCT) / 100), 2)
    o["tags"] = _terms(SETTLEMENT_AMOUNT=f"{net:.2f}", SETTLEMENT_TYPE="NEFT", MANDATORY_ARBITRATION="true",
                       COURT_JURISDICTION="Pune", DELAY_INTEREST="2.5")
    return m


def build_confirm(txn, sel, billing, amount, pay_ref):
    m = build_init(txn, sel, billing, amount)
    m["context"]["action"] = "confirm"
    m["message"]["order"]["payments"] = [{"id": "PA1", "collected_by": "BAP", "status": "PAID", "type": "PRE_ORDER",
                                          "params": {"transaction_id": pay_ref, "currency": "INR", "amount": str(amount)}}]
    return m


def build_status(txn, sel, order_id):
    return {"context": context("status", txn, sel["bpp_id"], sel["bpp_uri"]), "message": {"order_id": order_id}}


# ---------------- parsers ----------------
def parse_catalog(msg, count=1):
    """First provider/item of an on_search -> the selection we send in select. None if the catalog is empty."""
    ctx, m = msg["context"], msg["message"]
    for p in m.get("catalog", {}).get("providers", []):
        for it in p.get("items", []):
            return {"bpp_id": ctx.get("bpp_id"), "bpp_uri": ctx.get("bpp_uri"), "provider_id": p["id"],
                    "provider_name": p.get("descriptor", {}).get("name"), "item_id": it["id"],
                    "item_name": it.get("descriptor", {}).get("name"), "unit_inr": float(it["price"]["value"]),
                    "max_count": it.get("quantity", {}).get("maximum", {}).get("count", 6), "count": count}
    return None


def parse_quote(msg):
    q = msg["message"]["order"]["quote"]
    return {"total_inr": float(q["price"]["value"]), "breakup": q.get("breakup", [])}


def parse_tickets(msg):
    """on_confirm/on_status -> (order_id, status, [ticket dicts]). Tickets are the type=TICKET fulfillments."""
    o = msg["message"]["order"]
    out = []
    for f in o.get("fulfillments", []):
        if f.get("type") != "TICKET":
            continue
        auth = (f.get("stops") or [{}])[0].get("authorization", {})
        num = next((t["value"] for tg in f.get("tags", []) if tg["descriptor"]["code"] == "TICKET_INFO"
                    for t in tg["list"] if t["descriptor"]["code"] == "NUMBER"), f["id"])
        out.append({"number": num, "token": auth.get("token"), "valid_to": auth.get("valid_to"),
                    "state": auth.get("status")})
    return o.get("id"), o.get("status"), out


# ---------------- callbacks ----------------
PENDING, RESPONSES, _cv = set(), {}, threading.Condition()


def expect(txn):
    with _cv:
        PENDING.add(txn)


def forget(txn):
    with _cv:
        PENDING.discard(txn)
        for k in [k for k in RESPONSES if k[0] == txn]:
            RESPONSES.pop(k)


def receive(action, body, auth_header):
    """Shared by the /ondc/on_* endpoints and the in-process mock. Returns True if stored (ACK)."""
    try:
        msg = json.loads(body)
        ctx = msg["context"]
        txn = ctx["transaction_id"]
    except Exception:
        return False
    key = BPP_KEYS.get(key_subscriber(auth_header) or "")
    if ctx.get("action") != action or not key or not verify_header(auth_header, body, key):
        return False
    with _cv:
        if txn not in PENDING:  # only answers to requests we made
            return False
        RESPONSES[(txn, action)] = msg
        _cv.notify_all()
    return True


def wait_for(txn, action, timeout=None):
    """Block until the seller's callback arrives; OndcError on timeout or a Beckn error body."""
    end = time.monotonic() + (TIMEOUT if timeout is None else timeout)
    with _cv:
        while (txn, action) not in RESPONSES:
            left = end - time.monotonic()
            if left <= 0:
                raise OndcError(f"timeout waiting for {action}")
            _cv.wait(left)
        msg = RESPONSES.pop((txn, action))
    if msg.get("error"):
        raise OndcError(f"{action}: {msg['error'].get('message') or msg['error'].get('code')}")
    return msg


router = APIRouter()
ACK, NACK = {"message": {"ack": {"status": "ACK"}}}, {"message": {"ack": {"status": "NACK"}}}


def _make_cb(action):
    async def cb(request: Request):
        ok = receive(action, await request.body(), request.headers.get("authorization"))
        if not ok:
            raise HTTPException(401, detail=NACK)
        return ACK
    return cb


for _a in ("on_search", "on_select", "on_init", "on_confirm", "on_status"):
    router.add_api_route(f"/ondc/{_a}", _make_cb(_a), methods=["POST"], name=_a)


# ---------------- transport ----------------
def _post(action, payload, bpp_uri=None):
    body = body_bytes(payload)
    hdr = sign_header(body)
    if MODE == "mock":
        from . import ondc_mock_bpp  # in-process: the mock verifies our signature like a real seller would
        return ondc_mock_bpp.handle(action, body, hdr, public_key_of(signing_key()))
    url = f"{GATEWAY_URL if action == 'search' else bpp_uri.rstrip('/')}/{action}"
    r = httpx.post(url, content=body, headers={"Authorization": hdr, "Content-Type": "application/json"}, timeout=10)
    return r.json()


def _call(txn, action, payload, bpp_uri=None):
    ack = _post(action, payload, bpp_uri)
    if ack.get("message", {}).get("ack", {}).get("status") != "ACK":
        raise OndcError(f"{action} rejected: {ack.get('error') or 'NACK'}")
    return wait_for(txn, "on_" + action)


# ---------------- the two calls the ticket flow uses ----------------
BILLING = {"name": "Sobat rider", "email": "rider@example.com", "phone": "+91-0000000000"}  # shortcut: no rider identity captured yet


def quote(from_station, to_station, passengers):
    """search -> on_search -> select -> on_select -> init -> on_init. Returns the seller's order context and total."""
    txn = str(uuid.uuid4())
    expect(txn)
    try:
        sel = parse_catalog(_call(txn, "search", build_search(txn, station_code(from_station), station_code(to_station))), passengers)
        if not sel:
            raise OndcError("seller has no ticket for this trip")
        sel["count"] = max(1, min(passengers, sel["max_count"]))
        total = parse_quote(_call(txn, "select", build_select(txn, sel), sel["bpp_uri"]))["total_inr"]
        parse_quote(_call(txn, "init", build_init(txn, sel, BILLING, total), sel["bpp_uri"]))
        return {"txn": txn, "sel": sel, "unit_inr": sel["unit_inr"], "total_inr": total}
    except Exception:
        forget(txn)
        raise


def confirm(q):
    """confirm -> on_confirm after the buyer collected payment. Returns (seller order id, tickets)."""
    txn, sel = q["txn"], q["sel"]
    try:
        oid, status, tickets = parse_tickets(_call(txn, "confirm", build_confirm(
            txn, sel, BILLING, q["total_inr"], "PAY-" + uuid.uuid4().hex[:12]), sel["bpp_uri"]))
        if not tickets or len(tickets) != sel["count"]:
            raise OndcError("seller confirmed without the expected tickets")
        return oid, tickets
    finally:
        forget(txn)


def status(q, order_id):
    msg = _call(q["txn"], "status", build_status(q["txn"], q["sel"], order_id), q["sel"]["bpp_uri"])
    return parse_tickets(msg)
