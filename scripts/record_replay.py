"""Record the first screen's example from a real run against a running server.

Usage: python3 scripts/record_replay.py http://127.0.0.1:8090 > static/replay.json
"""
import base64, json, sys, urllib.request, uuid
from datetime import datetime, timedelta, timezone

BASE = sys.argv[1].rstrip("/")
# The story the first screen tells: a rider asks for help for someone else, a guard answers in Marathi
# from the staff screen (typed here, as a guard would type or say it), then the ticket.
TURNS = ["मेरी दादी व्हीलचेयर पर हैं, नीली साड़ी, उन्हें औंध जाना है",
         {"guard": "मी गेट एकजवळच्या लिफ्टपाशी व्हीलचेअर घेऊन येतोय, आजींना तिथेच थांबायला सांगा"},
         "और उनका एक टिकट भी दे दो", "हाँ"]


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
    if isinstance(text, dict):
        rid = next(a["data"]["request_id"] for t in turns if "actions" in t for a in t["actions"] if a["type"] == "help")
        h = post(f"/api/help/{rid}/reply", {"text": text["guard"]})
        turns.append({"guard": {k: h[k] for k in ("id", "reply", "reply_heard", "language")}})
        continue
    r = post("/api/talk", {"session": sid, "text": text, "station": "District Court (Pink Line)"})
    turns.append({k: r[k] for k in ("heard", "lang", "reply", "trace", "actions", "ms", "model")})
    for a in r["actions"]:
        for t in a["data"].get("tickets", []) if a["type"] == "tickets" else []:
            svg = urllib.request.urlopen(f"{BASE}/api/tickets/{t['id']}/qr.svg", timeout=30).read()
            qr[t["id"]] = "data:image/svg+xml;base64," + base64.b64encode(svg).decode()
now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
print(json.dumps({"note": f"Replay of a real Gemini run recorded {now:%a %-d %b, %H:%M} IST. Speak or type to run it live.",
                  "turns": turns, "qr": qr}, ensure_ascii=False, indent=1))
