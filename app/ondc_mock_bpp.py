"""MOCK Maha-Metro seller app (BPP). NOT the real Pune Metro. Mounted only when ONDC_MODE=mock (the default).

Answers the buyer adapter's search/select/init/confirm/status with signed on_* callbacks: Pink Line stations and
fares from app/metro.py, and a MOCK QR string. Nothing here is issued by Maha-Metro and no gate accepts it.
Payload shapes follow the TRV11 2.1.0 metro examples (see app/ondc.py docstring).
"""
import hashlib
import hmac
import json
import secrets
import threading
import time
import uuid

from fastapi import APIRouter, Request

from . import metro, ondc

BPP_ID = "mock-bpp.maha-metro.invalid"
BPP_URI = "http://mock-bpp.invalid/ondc"  # unused in-process; the mock is reached directly
PRIV, PUB = ondc.gen_keypair()
ondc.BPP_KEYS[BPP_ID] = PUB  # stands in for the registry lookup of the seller's key
DELAY = 0.05
_QR_KEY = secrets.token_bytes(16)
STATE = {}  # transaction_id -> {from,to,fare,count,order}
router = APIRouter(prefix="/mock-bpp")


def _by_code(code):
    return next((s for s in metro.STATIONS if ondc.station_code(s["name"]) == code), None)


def _ctx(req_ctx, action):
    c = dict(req_ctx, action=action, bpp_id=BPP_ID, bpp_uri=BPP_URI, message_id=str(uuid.uuid4()), timestamp=ondc._now())
    return c


def _stops(a, b):
    path = metro.plan_trip(a["name"], b["name"])["path"]
    out = []
    for i, n in enumerate(path):
        s = metro.find_station(n)
        t = "START" if i == 0 else "END" if i == len(path) - 1 else "INTERMEDIATE_STOP"
        d = {"id": str(i + 1), "type": t, "location": {"descriptor": {"name": s["name"], "code": ondc.station_code(s["name"])},
                                                       "gps": f"{s['lat']}, {s['lon']}"}}
        if i:
            d["parent_stop_id"] = str(i)
        out.append(d)
    return out


def _item(fare):
    return {"id": "I1", "category_ids": ["C1"], "descriptor": {"name": "MOCK Single Journey Ticket", "code": "SJT"},
            "price": {"currency": "INR", "value": str(fare)}, "quantity": {"maximum": {"count": 6}, "minimum": {"count": 1}},
            "fulfillment_ids": ["F1"]}


def _quote(fare, n):
    return {"price": {"currency": "INR", "value": str(fare * n)},
            "breakup": [{"title": "BASE_FARE", "item": {"id": "I1", "price": {"currency": "INR", "value": str(fare)},
                                                       "quantity": {"selected": {"count": n}}},
                         "price": {"currency": "INR", "value": str(fare * n)}}]}


def _provider(st, with_items=True):
    p = {"id": "P1", "descriptor": {"name": "MOCK Maha-Metro (Pune Pink Line) - not real"}}
    if with_items:
        p.update(categories=[{"id": "C1", "descriptor": {"name": "Ticket", "code": "TICKET"}}], items=[_item(st["fare"])],
                 fulfillments=[{"id": "F1", "type": "TRIP", "vehicle": {"category": "METRO"}, "stops": _stops(st["a"], st["b"])}])
    return p


def _tickets(txn, st):
    out = []
    for i in range(st["count"]):
        no = "MOCK-" + secrets.token_hex(3).upper()
        payload = f"MOCK-ONDC|{no}|{st['a']['name']}|{st['b']['name']}|{int(time.time())}"
        sig = hmac.new(_QR_KEY, payload.encode(), hashlib.sha256).hexdigest()[:16]
        out.append({"id": f"F{3 + i}", "type": "TICKET", "state": {"descriptor": {"code": "ACTIVE"}},
                    "stops": [{"type": "START", "authorization": {"type": "QR", "token": f"{payload}|{sig}", "status": "UNCLAIMED",
                                                                  "valid_to": time.strftime("%Y-%m-%dT23:59:59.999Z")}}],
                    "tags": [{"descriptor": {"code": "INFO"}, "list": [{"descriptor": {"code": "PARENT_ID"}, "value": "F1"}]},
                             {"descriptor": {"code": "TICKET_INFO"}, "list": [{"descriptor": {"code": "NUMBER"}, "value": no}]}]})
    return out


def _order(txn, st, status=None):
    o = {"items": [dict(_item(st["fare"]), quantity={"selected": {"count": st["count"]}})], "provider": {"id": "P1"},
         "quote": _quote(st["fare"], st["count"]), "fulfillments": [{"id": "F1", "type": "TRIP", "stops": _stops(st["a"], st["b"])}]}
    if status:
        o.update(id=st["order_id"], status=status)
        o["fulfillments"] += st["tickets"]
    return o


def _respond(action, req, build):
    """Compute the on_* body now, deliver it signed to the buyer after a short delay (async like a real BPP)."""
    ctx = req["context"]
    txn = ctx["transaction_id"]
    try:
        message = build(txn, req["message"])
        body = {"context": _ctx(ctx, "on_" + action), "message": message}
    except Exception as e:
        body = {"context": _ctx(ctx, "on_" + action), "error": {"type": "DOMAIN-ERROR", "code": "30000", "message": f"MOCK seller: {e}"}}
    raw = ondc.body_bytes(body)
    hdr = ondc.sign_header(raw, PRIV, BPP_ID, "mock-key-1")
    t = threading.Timer(DELAY, ondc.receive, ("on_" + action, raw, hdr))
    t.daemon = True
    t.start()


def _search(txn, m):
    stops = {s["type"]: s["location"]["descriptor"]["code"] for s in m["intent"]["fulfillment"]["stops"]}
    a, b = _by_code(stops.get("START")), _by_code(stops.get("END"))
    if not a or not b or a is b:
        return {"catalog": {"descriptor": {"name": "MOCK Maha-Metro"}, "providers": []}}
    t = metro.plan_trip(a["name"], b["name"])
    STATE[txn] = {"a": a, "b": b, "fare": t["fare_inr"], "count": 1}
    return {"catalog": {"descriptor": {"name": "MOCK Maha-Metro"}, "providers": [_provider(STATE[txn])]}}


def _select(txn, m):
    st = STATE[txn]
    st["count"] = m["order"]["items"][0]["quantity"]["selected"]["count"]
    return {"order": _order(txn, st)}


def _init(txn, m):
    st = STATE[txn]
    o = _order(txn, st)
    o["payments"] = [{"collected_by": "BAP", "status": "NOT_PAID", "type": "PRE_ORDER"}]
    return {"order": o}


def _confirm(txn, m):
    st = STATE[txn]
    pay = m["order"]["payments"][0]
    if pay["status"] != "PAID" or float(pay["params"]["amount"]) != st["fare"] * st["count"]:
        raise ValueError("payment not PAID for the quoted amount")
    if "tickets" not in st:  # confirm is idempotent per transaction
        st.update(order_id=uuid.uuid4().hex[:8], tickets=_tickets(txn, st))
    o = _order(txn, st, "ACTIVE")
    o["payments"] = [pay]
    return {"order": o}


def _status(txn, m):
    st = STATE[txn]
    if m["order_id"] != st.get("order_id"):
        raise ValueError("no such order")
    return {"order": _order(txn, st, "ACTIVE")}


HANDLERS = {"search": _search, "select": _select, "init": _init, "confirm": _confirm, "status": _status}


def handle(action, body, auth, buyer_pub):
    """The seller endpoint: verify the buyer's signature, ACK, and send the on_* callback."""
    if action not in HANDLERS or not ondc.verify_header(auth, body, buyer_pub):
        return ondc.NACK | {"error": {"type": "AUTH", "code": "401", "message": "MOCK seller: bad signature"}}
    _respond(action, json.loads(body), HANDLERS[action])
    return ondc.ACK


@router.post("/{action}")
async def http_entry(action: str, request: Request):
    """HTTP entry for pointing a real BAP at the mock; verifies against our own dev key (mock mode only)."""
    return handle(action, await request.body(), request.headers.get("authorization"), ondc.public_key_of(ondc.signing_key()))
