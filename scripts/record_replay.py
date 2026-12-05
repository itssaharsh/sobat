"""Record the first screen's example from a real run against a running server.

Usage: python3 scripts/record_replay.py http://127.0.0.1:8090 > static/replay.json
"""
import base64, json, sys, urllib.request, uuid
from datetime import datetime, timedelta, timezone

BASE = sys.argv[1].rstrip("/")
TURNS = ["मला हिंजवडी फेज १ ला दोन तिकीट पाहिजेत", "हो"]


def post(path, fields):
    b = uuid.uuid4().hex
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
    body += f"--{b}--\r\n".encode()
    req = urllib.request.Request(BASE + path, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


sid = "replay-" + uuid.uuid4().hex[:8]
turns, qr = [], {}
for text in TURNS:
    r = post("/api/talk", {"session": sid, "text": text, "station": "District Court (Pink Line)"})
    turns.append({k: r[k] for k in ("heard", "lang", "reply", "trace", "actions", "ms", "model")})
    for a in r["actions"]:
        for t in a["data"].get("tickets", []) if a["type"] == "tickets" else []:
            svg = urllib.request.urlopen(f"{BASE}/api/tickets/{t['id']}/qr.svg", timeout=30).read()
            qr[t["id"]] = "data:image/svg+xml;base64," + base64.b64encode(svg).decode()
now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
print(json.dumps({"note": f"A real Gemini run, recorded {now:%a %d %b %H:%M} IST. Tap the mic to make your own.",
                  "turns": turns, "qr": qr}, ensure_ascii=False, indent=1))
