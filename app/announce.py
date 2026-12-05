"""Station announcements: staff speak or type once, every rider gets it in Marathi, Hindi and English."""
import json
import os
import re
import time

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from google.genai import types

from . import agent, metro

router = APIRouter()
MAX = 50  # shortcut: in-memory like metro.HELP, lost on restart; use a table when more than one instance runs
MAX_AUDIO = 4 * 1024 * 1024
KINDS = ("info", "delay", "emergency")
ITEMS = []
_next = [1]

# Emergency: the staff's own words (translated) plus these fixed lines. Never a model's promise.
EMERGENCY_FIXED = {
    "mr": "कर्मचाऱ्यांच्या सूचनांचे पालन करा. धोका असल्यास ११२ वर फोन करा.",
    "hi": "स्टाफ के निर्देशों का पालन करें. खतरा हो तो 112 पर फ़ोन करें.",
    "en": "Follow the instructions of station staff. If you are in danger, call 112.",
}

SYSTEM = """You turn a Pune Metro station staff member's announcement into the same announcement in three languages.
The staff member speaks or types Marathi, Hindi or English (the audio may be attached).
Translate faithfully. Add nothing: no times, apologies, promises, advice or facts that were not said.
Answer only with JSON: {"heard": "<their words, word for word, in their script>", "mr": "<Marathi>", "hi": "<Hindi>", "en": "<English>"}
Each version is one or two short sentences that read well aloud."""


def _parse(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    out = {k: str(j.get(k) or "").strip() for k in ("heard", "mr", "hi", "en")}
    if not all(out[k] for k in ("mr", "hi", "en")):
        raise ValueError("incomplete translation")
    return out


def translate(text=None, audio=None, audio_mime=None):
    parts = []
    if audio:
        parts.append(types.Part.from_bytes(data=audio, mime_type=(audio_mime or "audio/webm").split(";")[0]))
    parts.append(types.Part.from_text(text=text or "(The staff member spoke; the audio is attached.)"))
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM, response_mime_type="application/json", temperature=0.2,
        thinking_config=types.ThinkingConfig(thinking_level=os.environ.get("THINKING_LEVEL", "low")))
    resp, _ = agent._generate([types.Content(role="user", parts=parts)], config)
    return _parse(resp.text)


def _station(s):
    s = (s or "all").strip()
    if s.lower() == "all":
        return "all"
    for st in metro.STATIONS:
        if st["name"].lower() == s.lower():
            return st["name"]
    raise HTTPException(400, "unknown station")


@router.post("/api/announce")
async def announce(text: str = Form(None), audio: UploadFile = File(None), station: str = Form("all"),
                   kind: str = Form("info")):
    if kind not in KINDS:
        raise HTTPException(400, "bad kind")
    st = _station(station)
    a = await audio.read() if audio else None
    if a and len(a) > MAX_AUDIO:
        raise HTTPException(413, "too large")
    text = (text or "").strip()[:400]
    if not a and not text:
        raise HTTPException(400, "say or type an announcement")
    try:
        t = translate(text or None, a, audio.content_type if audio else None)
    except Exception as e:  # Gemini down, or JSON we cannot trust: send nothing rather than guess
        return JSONResponse({"error": "gemini_unavailable", "detail": type(e).__name__}, status_code=503)
    texts = {k: t[k] for k in ("mr", "hi", "en")}
    if kind == "emergency":
        texts = {k: f"{v} {EMERGENCY_FIXED[k]}" for k, v in texts.items()}
    item = {"id": _next[0], "ts": time.time(), "station": st, "kind": kind, "original": text or t["heard"],
            "texts": texts}
    _next[0] += 1
    ITEMS.append(item)
    del ITEMS[:-MAX]
    return item


@router.get("/api/announcements")
def announcements(station: str = None, since: int = 0):
    s = (station or "").strip().lower()
    return {"items": [i for i in ITEMS if i["id"] > since and (not s or i["station"].lower() in ("all", s))]}
