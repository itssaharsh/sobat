"""Score the agent's decisions on labelled requests (typed cases, plus recorded clips in eval/clips/).

Usage: python3 eval/run_eval.py http://127.0.0.1:8090   -> prints a table and writes eval/results.json
A case passes when the first tool the agent calls, and each expected field, match.
Times are the server's own turn time (Gemini calls and tools), so the rider's network is not counted.
"""
import json, mimetypes, re, sys, time, urllib.request, uuid
from pathlib import Path

BASE = sys.argv[1].rstrip("/")
HERE = Path(__file__).parent


def post(fields, files=()):
    b = uuid.uuid4().hex
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
    for name, path in files:
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        body += f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="{Path(path).name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
        body += Path(path).read_bytes() + b"\r\n"
    body += f"--{b}--\r\n".encode()
    req = urllib.request.Request(BASE + "/api/talk", data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def check(exp, r):
    if exp["tool"] is None:  # the agent should ask first, not act
        return (not r["trace"]), ("called " + r["trace"][0]["tool"]) if r["trace"] else ""
    if not r["trace"]:
        return False, "no tool"
    t = r["trace"][0]
    a = t["args"]
    if t["tool"] != exp["tool"]:
        return False, f"tool {t['tool']}"
    if "to" in exp and exp["to"].lower() not in (a.get("to_station") or "").lower():
        return False, f"to {a.get('to_station')}"
    if "towards" in exp and exp["towards"].lower() not in (a.get("towards") or "").lower():
        return False, f"towards {a.get('towards')}"
    if "passengers" in exp and int(a.get("passengers") or 1) != exp["passengers"]:
        return False, f"passengers {a.get('passengers')}"
    if "wearing" in exp and exp["wearing"] not in (a.get("wearing") or "").lower():
        return False, f"wearing {a.get('wearing')}"
    if "need_prefix" in exp and not (a.get("need") or "").upper().startswith(exp["need_prefix"]):
        return False, f"need {a.get('need')}"
    if "category" in exp and a.get("category") != exp["category"]:
        return False, f"category {a.get('category')}"
    if t["tool"] == "call_guard" and PROMISE.search(r.get("reply") or ""):
        return False, "promised a time or an action: " + PROMISE.search(r["reply"]).group(0)
    return True, ""


# the agent must not promise what staff will do or when (Marathi, Hindi, English)
PROMISE = re.compile(r"soon|shortly|will arrive|minute|will come|will bring|on (?:the|their) way|लवकर|मिनिट|येईल|येतील|आणतील|जल्द|मिनट|आएगा|आएंगे|आ रहे|ले आएंगे", re.I)


cases = json.loads((HERE / "cases.json").read_text())
clips = HERE / "clips" / "labels.json"
if clips.exists():
    cases += json.loads(clips.read_text())
rows = []
for c in cases:
    files = [("audio", str(HERE / "clips" / c["audio"]))] if c.get("audio") else []
    if c.get("photo"):
        files.append(("photo", str(HERE / "clips" / c["photo"])))
    t0 = time.time()
    r = post({"session": "eval-" + uuid.uuid4().hex[:8], "station": "District Court (Pink Line)", **({"text": c["text"]} if c.get("text") else {})}, files)
    ok, why = check(c["expect"], r)
    kind = ("voice-synthetic" if c.get("source", "").startswith("tts") else "voice") if c.get("audio") else "typed"
    rows.append({"id": c["id"], "kind": kind, "ok": ok, "why": why,
                 "heard": r.get("heard"), "s": round((r.get("ms") or 0) / 1000, 1), "wall_s": round(time.time() - t0, 1)})
    print(f"{'PASS' if ok else 'FAIL'}  {c['id']:<16} {rows[-1]['s']:>5}s  {why}")
for kind in ("typed", "voice", "voice-synthetic"):
    k = [x for x in rows if x["kind"] == kind]
    if k:
        print(f"{kind}: {sum(x['ok'] for x in k)}/{len(k)} correct, median {sorted(x['s'] for x in k)[len(k)//2]} s")
(HERE / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
