"""The One Stop agent: one Gemini call reads the rider's voice (and photo), calls metro tools, and answers in their language."""
import base64
import io
import os
import re
import time
import wave
from datetime import datetime, timedelta, timezone

from google import genai
from google.genai import types

from . import metro

MODELS = [m for m in [os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"),
                      os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.8-flash")] if m]
TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
IST = timezone(timedelta(hours=5, minutes=30))

_client = None


def client():
    global _client
    if _client is None:
        http = types.HttpOptions(timeout=int(os.environ.get("GEMINI_TIMEOUT_MS", "40000")))
        if os.environ.get("GEMINI_BACKEND") == "vertex":
            _client = genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"],
                                   location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"), http_options=http)
        else:
            _client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=http)
    return _client


STATION_LIST = "\n".join(f"- {s['name']} | {s.get('name_mr') or ''}" for s in metro.STATIONS)

SYSTEM = """You are One Stop, the voice of the Pune Metro Pink Line (Line 3, Maan to District Court, 23 stations).
Riders speak Marathi, Hindi or English, often mixed. You do things for them with your tools; you do not just talk.

Tools:
- plan_trip: route, direction, stops, fare and time between two stations.
- buy_ticket: creates a ticket order and returns the total. Then tell the rider the total and ask them to confirm.
- confirm_payment: only after the rider clearly says yes (हो / हाँ / yes / ok) to an order in THIS conversation.
- call_guard: the rider needs a person: wheelchair, blind or low vision, elderly, unwell, lost, a child alone, carrying heavy luggage. Include what they are wearing and where they are going if they said it. For an emergency (fall, fire, fainting, harassment) start need with "EMERGENCY" and also tell them to call 112.
- report_issue: something is dirty, broken, blocked, unsafe or not working at a station. If a photo is attached, describe what you see in it.
- station_info: entrances, neighbours, whether a station is open, hours.

Rules:
- Use tool results for every fare, time and fact. Never invent a number, a gate or a facility.
- Never promise what staff will bring or when they arrive; say their screen shows the request and someone will come to the rider.
- If a station name is unclear, pick the closest from the list below; if two fit, ask which one.
- Reply in the rider's language, in that language's script, in one or two short spoken sentences.
- The rider is at: {station}. Time now: {now} IST.

Pink Line stations, Maan (west) to District Court (east), English | Marathi:
{stations}

Your final answer is exactly three lines:
HEARD: <what the rider said, word for word, in their script>
LANG: <mr, hi or en>
SAY: <your reply>"""

TOOLS = [types.Tool(function_declarations=[
    types.FunctionDeclaration(
        name="plan_trip", description="Route, direction, stops, fare (INR) and minutes between two Pink Line stations.",
        parameters={"type": "OBJECT", "properties": {
            "from_station": {"type": "STRING"}, "to_station": {"type": "STRING"}},
            "required": ["from_station", "to_station"]}),
    types.FunctionDeclaration(
        name="buy_ticket", description="Create a ticket order (a quote). Returns order_id and total; the rider must confirm.",
        parameters={"type": "OBJECT", "properties": {
            "from_station": {"type": "STRING"}, "to_station": {"type": "STRING"},
            "passengers": {"type": "INTEGER", "description": "1 to 6"}},
            "required": ["from_station", "to_station"]}),
    types.FunctionDeclaration(
        name="confirm_payment", description="Pay an order the rider has just confirmed and issue the QR tickets.",
        parameters={"type": "OBJECT", "properties": {"order_id": {"type": "STRING"}}, "required": ["order_id"]}),
    types.FunctionDeclaration(
        name="call_guard", description="Alert the guards at the rider's station that this rider needs a person.",
        parameters={"type": "OBJECT", "properties": {
            "need": {"type": "STRING", "description": "short, in English"},
            "wearing": {"type": "STRING", "description": "what the rider is wearing or carrying, in English"},
            "destination": {"type": "STRING"}, "station": {"type": "STRING"}},
            "required": ["need"]}),
    types.FunctionDeclaration(
        name="report_issue", description="File a problem report for station staff.",
        parameters={"type": "OBJECT", "properties": {
            "category": {"type": "STRING", "enum": ["cleanliness", "broken", "blocked", "safety", "lift_escalator", "other"]},
            "description": {"type": "STRING", "description": "in English, specific: what and where"},
            "severity": {"type": "STRING", "enum": ["low", "medium", "high"]},
            "station": {"type": "STRING"}},
            "required": ["category", "description"]}),
    types.FunctionDeclaration(
        name="station_info", description="Entrances, neighbours, open or not, hours for one station.",
        parameters={"type": "OBJECT", "properties": {"station": {"type": "STRING"}}, "required": ["station"]}),
])]

SESSIONS = {}


def _session(sid, station):
    s = SESSIONS.setdefault(sid, {"history": [], "station": station or "District Court (Pink Line)", "t": time.time()})
    if station:
        s["station"] = station
    s["t"] = time.time()
    if len(SESSIONS) > 500:  # shortcut: in-memory sessions, drop the oldest; fine for one instance
        for k in sorted(SESSIONS, key=lambda k: SESSIONS[k]["t"])[:100]:
            SESSIONS.pop(k, None)
    return s


def _run_tool(name, args, sid, sess, photo, actions):
    station = args.get("station") or sess["station"]
    if name == "plan_trip":
        r = metro.plan_trip(args.get("from_station"), args.get("to_station"))
        kind = "trip"
    elif name == "buy_ticket":
        r = metro.quote_ticket(sid, args.get("from_station") or sess["station"], args.get("to_station"),
                               args.get("passengers", 1))
        kind = "quote"
    elif name == "confirm_payment":
        r = metro.pay_order(args.get("order_id"), session=sid)
        kind = "tickets"
    elif name == "call_guard":
        r = metro.request_help(sid, station, args.get("need"), args.get("wearing"), args.get("destination"),
                               photo=photo, heard=None)
        kind = "help"
    elif name == "report_issue":
        r = metro.report_issue(sid, station, args.get("category"), args.get("description"),
                               args.get("severity", "medium"), photo=photo)
        kind = "report"
    elif name == "station_info":
        r = metro.station_info(args.get("station"))
        kind = "info"
    else:
        r, kind = {"error": f"unknown tool {name}"}, "error"
    if "error" not in r:
        actions.append({"type": kind, "data": r})
    return r


def _generate(contents, config):
    last = None
    for model in MODELS:
        for attempt in range(2):
            try:
                return client().models.generate_content(model=model, contents=contents, config=config), model
            except Exception as e:  # 429/503/500 from the free tier: retry once, then the fallback model
                last = e
                time.sleep(1.5 * (attempt + 1))
    raise last


def parse_final(text):
    heard = re.search(r"HEARD:\s*(.*)", text or "")
    lang = re.search(r"LANG:\s*(\w+)", text or "")
    say = re.search(r"SAY:\s*(.*)", text or "", re.S)
    reply = (say.group(1) if say else text or "").strip()
    return (heard.group(1).strip() if heard else ""), (lang.group(1).lower() if lang else "en"), reply


def talk(sid, *, audio=None, audio_mime=None, text=None, photo_bytes=None, photo_mime=None, photo_data_url=None,
         station=None):
    sess = _session(sid, station)
    parts = []
    if audio:
        parts.append(types.Part.from_bytes(data=audio, mime_type=(audio_mime or "audio/webm").split(";")[0]))
    if photo_bytes:
        parts.append(types.Part.from_bytes(data=photo_bytes, mime_type=photo_mime or "image/jpeg"))
    parts.append(types.Part.from_text(text=text or ("(The rider spoke; the audio is attached.)" if audio else "(photo)")))
    user_msg = types.Content(role="user", parts=parts)
    contents = sess["history"] + [user_msg]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM.format(station=sess["station"], now=datetime.now(IST).strftime("%a %d %b %H:%M"),
                                         stations=STATION_LIST),
        tools=TOOLS,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        thinking_config=types.ThinkingConfig(thinking_level=os.environ.get("THINKING_LEVEL", "low")),
        temperature=0.3)
    actions, trace, model_used = [], [], None
    t0 = time.time()
    resp = None
    for _ in range(5):
        resp, model_used = _generate(contents, config)
        calls = resp.function_calls or []
        if not calls:
            break
        contents.append(resp.candidates[0].content)
        out = []
        for c in calls:
            args = dict(c.args or {})
            r = _run_tool(c.name, args, sid, sess, photo_data_url, actions)
            trace.append({"tool": c.name, "args": args, "ok": "error" not in r})
            out.append(types.Part.from_function_response(name=c.name, response={"result": r}))
        contents.append(types.Content(role="user", parts=out))
    heard, lang, reply = parse_final(resp.text if resp else "")
    for a in actions:  # the guard's card shows the rider's own words
        if a["type"] in ("help", "report"):
            rec = (metro.HELP if a["type"] == "help" else metro.REPORTS).get(
                a["data"].get("request_id") or a["data"].get("report_id"))
            if rec:
                rec.update(heard=heard or text, language=lang)
    # keep history small: the audio and photo become the transcript
    sess["history"] = contents[:len(sess["history"])] + [
        types.Content(role="user", parts=[types.Part.from_text(text=heard or text or "(photo)")])] + \
        contents[len(sess["history"]) + 1:] + ([resp.candidates[0].content] if resp and resp.candidates else [])
    sess["history"] = sess["history"][-24:]
    while sess["history"] and sess["history"][0].role != "user":
        sess["history"].pop(0)
    return {"heard": heard or text or "", "lang": lang, "reply": reply, "actions": actions, "trace": trace,
            "model": model_used, "ms": int((time.time() - t0) * 1000)}


def speak(text):
    """Gemini TTS -> WAV bytes."""
    resp = client().models.generate_content(
        model=TTS_MODEL, contents=text,
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=os.environ.get("TTS_VOICE", "Kore"))))))
    pcm = resp.candidates[0].content.parts[0].inline_data.data
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm)
    return buf.getvalue()


def b64(data):
    return base64.b64encode(data).decode()


LANG_NAMES = {"mr": "Marathi", "hi": "Hindi", "en": "English"}

STAFF_SYSTEM = """You are the staff side of One Stop at the Pune Metro Pink Line. A guard or station controller answers a rider.
Their reply may be spoken (audio attached) or typed, in Marathi, Hindi or English.
Rewrite it for the rider in {lang}, in that language's script, in one or two short, warm spoken sentences. Keep every
fact (gate, platform, minutes, name) exactly; add nothing. The rider's request was: {request}

Answer exactly two lines:
HEARD: <what the staff member said, word for word>
SAY: <the reply for the rider in {lang}>"""


def staff_reply(request, *, audio=None, audio_mime=None, text=None):
    """Second agent: turns a guard's Marathi voice reply into the rider's language."""
    lang = LANG_NAMES.get(request.get("language") or "en", "English")
    parts = []
    if audio:
        parts.append(types.Part.from_bytes(data=audio, mime_type=(audio_mime or "audio/webm").split(";")[0]))
    parts.append(types.Part.from_text(text=text or "(The staff member spoke; the audio is attached.)"))
    config = types.GenerateContentConfig(
        system_instruction=STAFF_SYSTEM.format(lang=lang, request=json_request(request)),
        thinking_config=types.ThinkingConfig(thinking_level=os.environ.get("THINKING_LEVEL", "low")),
        temperature=0.2)
    resp, model = _generate([types.Content(role="user", parts=parts)], config)
    heard = re.search(r"HEARD:\s*(.*)", resp.text or "")
    say = re.search(r"SAY:\s*(.*)", resp.text or "", re.S)
    return {"heard": heard.group(1).strip() if heard else (text or ""),
            "reply": (say.group(1) if say else resp.text or "").strip(), "lang": request.get("language") or "en",
            "model": model}


def json_request(r):
    keep = {k: r.get(k) for k in ("heard", "need", "wearing", "destination", "station")}
    return ", ".join(f"{k}: {v}" for k, v in keep.items() if v)
