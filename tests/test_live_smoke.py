"""Live smoke test against a running server: LIVE_URL=ws://127.0.0.1:8091 python tests/test_live_smoke.py [clip.wav]  (default: tests/mr-trip.wav, a synthetic Marathi trip request)"""
import asyncio
import json
import os
import sys
import time
import wave

import array
import websockets

URL = os.environ.get("LIVE_URL", "ws://127.0.0.1:8091")


def pcm16k(path):
    w = wave.open(path)
    x = array.array("h", w.readframes(w.getnframes()))
    r = w.getframerate() / 16000
    out = array.array("h", (x[min(int(i * r), len(x) - 1)] for i in range(int(len(x) / r))))  # nearest-sample resample
    return out.tobytes()


async def turn(ws, ev, until_complete=True, timeout=40):
    t0, audio, first = time.time(), 0, None
    while time.time() - t0 < timeout:
        m = await asyncio.wait_for(ws.recv(), timeout)
        if isinstance(m, bytes):
            first = first or time.time() - t0
            audio += len(m)
            continue
        j = json.loads(m)
        ev.append(j)
        if j["type"] == "error" or (j["type"] == "turn_complete" and audio):
            break
    return audio, first


async def main(wav):
    async with websockets.connect(f"{URL}/api/live?session=smoke{int(time.time())}&station=Shivajinagar") as ws:
        pcm, ev = pcm16k(wav), []
        t_send = time.time()
        for i in range(0, len(pcm), 3200):  # 100 ms chunks, real time
            await ws.send(pcm[i:i + 3200])
            await asyncio.sleep(0.1)
        await ws.send(pcm[:0] or b"\0" * 3200 * 12)  # trailing silence so VAD ends the turn
        audio, first = await turn(ws, ev)
        print("AUDIO turn: bytes", audio, "first-audio s after end of speech", first)
        print([e for e in ev if e["type"] in ("heard", "said")][-2:], [e["text"] for e in ev if e["type"]=="heard"][-1:])
        assert audio > 0 and any(e["type"] == "heard" for e in ev) and any(e["type"] == "said" for e in ev)
        ev2 = []
        await ws.send(json.dumps({"type": "text", "text": "मला वाकड चौकला दोन तिकीट पाहिजेत"}))
        a2, f2 = await turn(ws, ev2)
        print("TEXT turn: bytes", a2, "first audio", f2, [e for e in ev2 if e["type"] in ("action", "said")])
        assert any(e["type"] == "action" and e["action"]["type"] == "quote" for e in ev2)
        await ws.send(json.dumps({"type": "stop"}))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "mr-trip.wav")))
