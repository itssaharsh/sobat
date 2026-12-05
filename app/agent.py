"""The Sobat agent: one Gemini call reads the rider's voice (and photo), calls metro tools, and answers in their language."""
import base64
import io
import os
import re
import time
import wave
from datetime import datetime, timedelta, timezone

from google import genai
from google.genai import types

from . import metro, reports, trains

MODELS = [m for m in [os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"),
                      os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.8-flash")] if m]
TTS_MODEL = os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
IST = timezone(timedelta(hours=5, minutes=30))

_clients = {}


def client(location=None):
    """One client per Vertex location (AI Studio key when not on Vertex)."""
    vertex = os.environ.get("GEMINI_BACKEND") == "vertex"
    loc = (location or os.environ.get("GOOGLE_CLOUD_LOCATION", "global")) if vertex else "aistudio"
    if loc not in _clients:
        http = types.HttpOptions(timeout=int(os.environ.get("GEMINI_TIMEOUT_MS", "40000")))
        _clients[loc] = (genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"], location=loc,
                                      http_options=http) if vertex
                         else genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options=http))
    return _clients[loc]


# The voice path runs near the rider (asia-south1); global is the fallback route.
ROUTES = [(MODELS[0], None), (MODELS[0], "global")] + [(m, "global") for m in MODELS[1:]]


STATION_LIST = "\n".join(f"- {s['name']} | {s.get('name_mr') or ''}" for s in metro.STATIONS)

SYSTEM = """You are Sobat (सोबत, "companion"), the voice of the Pune Metro Pink Line (Line 3, Maan to District Court, 23 stations).
Riders speak Marathi, Hindi or English, often mixed. You do things for them with your tools; you do not just talk.

Tools:
- plan_trip: route, direction, stops, fare and time between two stations.
- buy_ticket: creates a ticket order and returns the total. Then tell the rider the total and ask them to confirm.
- confirm_payment: only after the rider clearly says yes (हो / हाँ / yes / ok) to an order in THIS conversation.
- call_guard: the rider needs a person: wheelchair, blind or low vision, elderly, unwell, lost, a child alone, carrying heavy luggage. Include what they are wearing and where they are going if they said it. For an emergency (fall, fire, fainting, harassment) start need with "EMERGENCY", tell them the guards are alerted, and tell them to call 112; never say when help will arrive.
- report_issue: something is dirty, broken, blocked, unsafe, unattended or not working at a station, or the rider lost something (category lost_and_found, with a description of the item). If a photo is attached, fill object, problem, location_hint and suggested_action from what you see. A bag or item nobody is with is unattended_item; a spill, smoke, sparks or damaged structure is safety_hazard.
- station_info: entrances, neighbours, whether a station is open, hours.
- next_train: minutes until the next train at a station, per direction ("when is the next train?", "next train to Shivajinagar?", "पुढची गाडी कधी आहे?"). Say the minutes exactly as the tool returns them, and say they come from the timetable, not live train positions. If next_day is true, say the first train tomorrow and its time.

Rules:
- Use tool results for every fare, time and fact. Never invent a number, a gate or a facility.
- Say a ticket total exactly as the tool's total_inr and a fare exactly as fare_inr; never do the arithmetic yourself.
- Never promise what staff will do, bring, fix or when (no "soon", "in a few minutes", "someone will come", "they will bring"); for call_guard say the guards' screen shows the request, for report_issue say the report is on the station staff's screen.
- For a place that is not on the Pink Line, say to ride to District Court and change to the Purple or Aqua line, with a separate ticket for that line.
- A name that exactly matches a station (such as "Maan" or "Aundh") is that station. If a partial name fits several ("Hinjawadi" alone fits four stations, "Balewadi" alone four), ask which one before a ticket or a trip. Never delay call_guard or report_issue for this: call first.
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
            "destination": {"type": "STRING"}, "station": {"type": "STRING"},
            "language": {"type": "STRING", "enum": ["mr", "hi", "en"], "description": "the language the rider is speaking"}},
            "required": ["need", "language"]}),
    types.FunctionDeclaration(
        name="report_issue", description="File a problem or lost-item report for station staff. With a photo, fill object, problem and location_hint from what you see.",
        parameters={"type": "OBJECT", "properties": {
            "category": {"type": "STRING", "enum": reports.CATEGORIES},
            "description": {"type": "STRING", "description": "in English, specific: what and where"},
            "object": {"type": "STRING", "description": "what is in the photo or what the rider means, e.g. lift, black backpack"},
            "problem": {"type": "STRING", "description": "what is wrong with it"},
            "severity": {"type": "STRING", "enum": reports.SEVERITIES},
            "location_hint": {"type": "STRING", "description": "gate, platform or concourse, only if visible or said"},
            "suggested_action": {"type": "STRING", "description": "what staff should do, in English"},
            "station": {"type": "STRING"}},
            "required": ["category", "description"]}),
    types.FunctionDeclaration(
        name="station_info", description="Entrances, neighbours, open or not, hours for one station.",
        parameters={"type": "OBJECT", "properties": {"station": {"type": "STRING"}}, "required": ["station"]}),
    types.FunctionDeclaration(
        name="next_train", description="Minutes until the next train at a station, per direction, from the timetable "
        "(not live positions). Omit towards for both directions; the rider's station is the default.",
        parameters={"type": "OBJECT", "properties": {
            "station": {"type": "STRING"}, "towards": {"type": "STRING", "description": "a station the rider is heading to"}}}),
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
                               language=args.get("language"), photo=photo, heard=None)
        kind = "help"
    elif name == "report_issue":
        r = reports.file(sid, station, args.get("category"), args.get("description"), args.get("severity", "medium"),
                         photo=photo, **{k: args.get(k) for k in ("object", "problem", "location_hint", "suggested_action")})
        kind = "report"
    elif name == "station_info":
        r = metro.station_info(args.get("station"))
        kind = "info"
    elif name == "next_train":
        r = trains.next_trains(station, args.get("towards"))
        kind = "departures"
    else:
        r, kind = {"error": f"unknown tool {name}"}, "error"
    if "error" not in r:
        actions.append({"type": kind, "data": r})
    return r


def _generate(contents, config):
    last = None
    for model, loc in ROUTES:
        try:
            return client(loc).models.generate_content(model=model, contents=contents, config=config), model
        except Exception as e:  # 429/503/500 or a timeout: try the next route
            last = e
            time.sleep(0.5)
    raise last


def parse_final(text):
    heard = re.search(r"HEARD:\s*(.*)", text or "")
    lang = re.search(r"LANG:\s*(\w+)", text or "")
    say = re.search(r"SAY:\s*(.*)", text or "", re.S)
    reply = (say.group(1) if say else text or "").strip()
    return (heard.group(1).strip() if heard else ""), (lang.group(1).lower() if lang else "en"), reply


SOS_REPLY = {
    "mr": "स्टेशनवरील रक्षकांना कळवले आहे. आत्ताच ११२ वर फोन करा.",
    "hi": "स्टेशन के गार्ड को सूचना दे दी है. अभी 112 पर फ़ोन करें.",
    "en": "The station guards are alerted. Call 112 now.",
}


def _trim(history, keep=24):
    """Last `keep` turns, starting at a real user message. A tool result (also role "user") with no call before it
    makes Gemini reject every later request in the session."""
    h = history[-keep:]
    while h and (h[0].role != "user" or any(p.function_response for p in h[0].parts or [])):
        h.pop(0)
    return h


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
    if any(a["type"] == "help" and str(metro.HELP.get(a["data"].get("request_id"), {}).get("need", "")).upper()
           .startswith("EMERGENCY") for a in actions):
        reply = SOS_REPLY.get(lang, SOS_REPLY["en"])  # an emergency gets fixed words, never a model's promise
    if any(a["type"] == "report" and a["data"].get("emergency") for a in actions):
        reply = SOS_REPLY.get(lang, SOS_REPLY["en"])  # unattended items and hazards get the same fixed words
    for a in actions:  # the guard's card shows the rider's own words
        if a["type"] in ("help", "report"):
            rec = (metro.HELP if a["type"] == "help" else metro.REPORTS).get(
                a["data"].get("request_id") or a["data"].get("report_id"))
            if rec:
                rec.update(heard=heard or text, language=lang or rec.get("language"))
    # keep history small: the audio and photo become the transcript
    sess["history"] = contents[:len(sess["history"])] + [
        types.Content(role="user", parts=[types.Part.from_text(text=heard or text or "(photo)")])] + \
        contents[len(sess["history"]) + 1:] + ([resp.candidates[0].content] if resp and resp.candidates else [])
    sess["history"] = _trim(sess["history"])
    return {"heard": heard or text or "", "lang": lang, "reply": reply, "actions": actions, "trace": trace,
            "model": model_used, "ms": int((time.time() - t0) * 1000)}


VOICES = {"mr": "mr-IN-Chirp3-HD-Aoede", "hi": "hi-IN-Chirp3-HD-Aoede", "en": "en-IN-Chirp3-HD-Aoede"}
_tts_session = None


def speak(text, lang="mr"):
    """Speech for the reply: Cloud Text-to-Speech Chirp 3 HD (fast), Gemini TTS if that fails. Returns (bytes, mime)."""
    global _tts_session
    try:
        if os.environ.get("GEMINI_BACKEND") != "vertex":
            raise RuntimeError("Cloud TTS needs Google Cloud credentials")
        if _tts_session is None:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession
            creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            _tts_session = AuthorizedSession(creds)
        voice = VOICES.get(lang, VOICES["en"])
        r = _tts_session.post("https://texttospeech.googleapis.com/v1/text:synthesize", timeout=15,
                              headers={"x-goog-user-project": os.environ["GOOGLE_CLOUD_PROJECT"]},
                              json={"input": {"text": text}, "voice": {"languageCode": voice[:5], "name": voice},
                                    "audioConfig": {"audioEncoding": "MP3"}})
        r.raise_for_status()
        return base64.b64decode(r.json()["audioContent"]), "audio/mpeg"
    except Exception:
        return _gemini_speak(text), "audio/wav"


def _gemini_speak(text):
    """Gemini TTS -> WAV bytes."""
    resp = client(os.environ.get("TTS_LOCATION", "global")).models.generate_content(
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

STAFF_SYSTEM = """You are the staff side of Sobat at the Pune Metro Pink Line. A guard or station controller answers a rider.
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
