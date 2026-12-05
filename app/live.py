"""Live conversation: browser mic <-> Gemini Live API over one WebSocket, reusing the agent's tools."""
import asyncio
import contextlib
import json
import os
from datetime import datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from . import agent, metro

router = APIRouter()
_clients = {}


def _backend():
    return os.environ.get("LIVE_BACKEND") or ("vertex" if os.environ.get("GEMINI_BACKEND") == "vertex" else "aistudio")


def live_model():
    return os.environ.get("LIVE_MODEL", "gemini-3.8-live")


def _client():
    b = _backend()
    if b not in _clients:
        if b == "vertex":  # gemini-3.8-live is served from asia-south1 (and us-central1), not global
            _clients[b] = genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"],
                                       location=os.environ.get("LIVE_LOCATION", "asia-south1"))
        else:
            key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            _clients[b] = genai.Client(api_key=key, http_options=types.HttpOptions(
                api_version=os.environ.get("LIVE_API_VERSION", "v1alpha")))
    return _clients[b]


# Same rules and station list as the text agent, minus the three-line HEARD/LANG/SAY format.
LIVE_SYSTEM = agent.SYSTEM.split("\nYour final answer is exactly")[0].replace(
    "- Reply in the rider's language, in that language's script, in one or two short spoken sentences.",
    "- You are in a live voice call. Reply in the language the rider is speaking, in one or two short, natural spoken "
    "sentences, like a helpful person at the station. Do not read out lists, ids or symbols.\n"
    "- Call the tool as soon as you have what it needs; do not announce that you are about to.") + \
    "\nSpeak only your reply; never print labels such as HEARD, LANG or SAY."


def build_config(station):
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=LIVE_SYSTEM.format(station=station, now=datetime.now(agent.IST).strftime("%a %d %b %H:%M"),
                                              stations=agent.STATION_LIST),
        tools=agent.TOOLS,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=os.environ.get("LIVE_VOICE", "Kore")))))


@router.websocket("/api/live")
async def live(ws: WebSocket, session: str = "", station: str = ""):
    await ws.accept()
    if not session or len(session) > 64:
        await ws.send_json({"type": "error", "message": "bad session"})
        return await ws.close()
    sess = agent._session(session, station or None)
    send_lock = asyncio.Lock()

    async def emit(obj):
        async with send_lock:
            await ws.send_json(obj)

    try:
        async with _client().aio.live.connect(model=live_model(), config=build_config(sess["station"])) as gs:
            up = asyncio.create_task(_browser_to_model(ws, gs))
            down = asyncio.create_task(_model_to_browser(ws, gs, emit, session, sess, send_lock))
            done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for t in done:
                if t.exception() and not isinstance(t.exception(), (WebSocketDisconnect, asyncio.CancelledError)):
                    raise t.exception()
    except WebSocketDisconnect:
        return
    except Exception as e:
        with contextlib.suppress(Exception):
            await emit({"type": "error", "message": f"{type(e).__name__}: {str(e)[:200]}"})
    with contextlib.suppress(Exception):
        await ws.close()


async def _browser_to_model(ws, gs):
    while True:
        m = await ws.receive()
        if m["type"] == "websocket.disconnect":
            return
        if m.get("bytes"):
            await gs.send_realtime_input(audio=types.Blob(data=m["bytes"], mime_type="audio/pcm;rate=16000"))
        elif m.get("text"):
            try:
                j = json.loads(m["text"])
            except ValueError:
                continue
            if j.get("type") == "stop":
                with contextlib.suppress(Exception):
                    await gs.send_realtime_input(audio_stream_end=True)
                return
            if j.get("type") == "text" and str(j.get("text") or "").strip():
                await gs.send_realtime_input(text=str(j["text"])[:500])


async def _model_to_browser(ws, gs, emit, sid, sess, lock):
    heard = said = ""
    sent_actions = 0
    actions = []
    while True:  # receive() ends after each turn_complete; keep listening
        async for msg in gs.receive():
            if msg.data:
                async with lock:
                    await ws.send_bytes(msg.data)
            if msg.tool_call:
                out = []
                for fc in msg.tool_call.function_calls or []:
                    r = await asyncio.to_thread(agent._run_tool, fc.name, dict(fc.args or {}), sid, sess, None, actions)
                    out.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": r}))
                for a in actions[sent_actions:]:
                    if a["type"] in ("help", "report") and heard:  # the guard's card shows the rider's own words
                        rec = (metro.HELP if a["type"] == "help" else metro.REPORTS).get(
                            a["data"].get("request_id") or a["data"].get("report_id"))
                        if rec:
                            rec["heard"] = heard
                    await emit({"type": "action", "action": a})
                sent_actions = len(actions)
                await gs.send_tool_response(function_responses=out)
            sc = msg.server_content
            if not sc:
                continue
            if sc.input_transcription and sc.input_transcription.text:
                heard += sc.input_transcription.text
                await emit({"type": "heard", "text": heard})  # cumulative for the turn
            if sc.output_transcription and sc.output_transcription.text:
                said += sc.output_transcription.text
                await emit({"type": "said", "text": said})
            if sc.interrupted:
                heard = said = ""
                await emit({"type": "interrupted"})
            if sc.turn_complete:
                heard = said = ""
                await emit({"type": "turn_complete"})
