"""Ticket lifecycle: gates scan the signed QR; issued -> entered (origin) -> used (destination exit).

State is in memory like the rest of the app, behind a lock. Sandbox: no real gate hardware.
"""
import threading
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import metro

router = APIRouter()
LOCK = threading.Lock()
STATE = {}  # ticket id -> {"state", "entered_at", "entered_station", "exited_at"}
COUNTS = {"entries": 0, "exits": 0}

REASONS = {
    "bad_signature": "Not a valid Sobat ticket (bad signature)",
    "wrong_station": "Wrong station for this ticket",
    "already_used": "Ticket already used",
    "already_inside": "Already inside, this ticket has been scanned in",
    "not_entered": "Ticket was never scanned in at the entry gate",
}


class Scan(BaseModel):
    code: str
    station: str
    direction: str  # "in" | "out"


def _view(t):
    s = STATE.get(t["id"], {"state": "issued"})
    return {"id": t["id"], "from": t["from"], "to": t["to"], "from_mr": t.get("from_mr"), "to_mr": t.get("to_mr"),
            "fare_inr": t["fare_inr"], **s}


def _reply(ok, state, reason, ticket=None):
    return {"ok": ok, "state": state, "reason": reason, "reason_text": REASONS.get(reason), "ticket": ticket}


@router.post("/api/tickets/scan")
def scan(body: Scan):
    if body.direction not in ("in", "out"):
        raise HTTPException(422, "direction must be 'in' or 'out'")
    code = body.code.strip()
    t = metro.TICKETS.get(code.split("|", 1)[0])
    if not t or not metro.verify_ticket(code) or t["qr"] != code:
        return _reply(False, None, "bad_signature")
    st = metro.find_station(body.station)
    with LOCK:
        s = STATE.setdefault(t["id"], {"state": "issued"})
        if s["state"] == "used":
            return _reply(False, "used", "already_used", _view(t))
        if body.direction == "in":
            if s["state"] == "entered":
                return _reply(False, "entered", "already_inside", _view(t))
            if not st or st["name"] != t["from"]:
                return _reply(False, "issued", "wrong_station", _view(t))
            s.update(state="entered", entered_at=time.time(), entered_station=st["name"])
            COUNTS["entries"] += 1
            return _reply(True, "entered", None, _view(t))
        if s["state"] != "entered":
            return _reply(False, "issued", "not_entered", _view(t))
        if not st or st["name"] != t["to"]:
            return _reply(False, "entered", "wrong_station", _view(t))
        s.update(state="used", exited_at=time.time())  # exit is final: exited and used are one step
        COUNTS["exits"] += 1
        return _reply(True, "used", None, _view(t))


@router.get("/api/tickets/{tid}")
def get_ticket(tid: str):
    t = metro.TICKETS.get(tid)
    if not t:
        raise HTTPException(404, "no such ticket")
    with LOCK:
        return _view(t)
