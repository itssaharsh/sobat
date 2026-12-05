"""Make synthetic voice clips for the eval: Cloud TTS voices that Sobat never uses, mixed with
station-like noise, so the audio path (Gemini hearing the clip directly) is tested.

Usage: GOOGLE_CLOUD_PROJECT=... python3 scripts/make_voice_clips.py   (needs gcloud ADC and ffmpeg)
Writes eval/clips/synth/*.mp3 and eval/clips/labels.json.
shortcut: synthetic speakers, not riders; real riders' recordings replace these when we have them.
"""
import base64, json, os, subprocess
from pathlib import Path

import google.auth
from google.auth.transport.requests import AuthorizedSession

OUT = Path(__file__).resolve().parent.parent / "eval" / "clips"
CASES = [  # id, voice, text, expected decision
    ("v-mr-ticket-3", "mr-IN-Chirp3-HD-Charon", "शिवाजीनगरची तीन तिकिटं द्या", {"tool": "buy_ticket", "to": "Shivajinagar", "passengers": 3}),
    ("v-mr-trip", "mr-IN-Chirp3-HD-Kore", "हिंजवडी फेज एकला जायला किती वेळ लागेल?", {"tool": "plan_trip", "to": "Hinjawadi Phase 1"}),
    ("v-mr-en-mix", "mr-IN-Chirp3-HD-Puck", "बालेवाडी हाय स्ट्रीटला जायचंय, two tickets please", {"tool": "buy_ticket", "to": "Balewadi High Street", "passengers": 2}),
    ("v-hi-guard-blind", "hi-IN-Chirp3-HD-Fenrir", "मेरे पापा देख नहीं सकते, सफ़ेद कुर्ता पहना है, उन्हें औंध जाना है", {"tool": "call_guard"}),
    ("v-hi-emergency", "hi-IN-Chirp3-HD-Leda", "जल्दी आइए, यहाँ एक आदमी गिर गया है और बेहोश है", {"tool": "call_guard", "need_prefix": "EMERGENCY"}),
    ("v-hinglish-ticket", "hi-IN-Chirp3-HD-Orus", "Bhaiya University ke do ticket chahiye", {"tool": "buy_ticket", "to": "University", "passengers": 2}),
    ("v-en-report", "en-IN-Chirp3-HD-Zephyr", "The escalator at Wakad Chowk has stopped and people are stuck on it", {"tool": "report_issue", "category": "lift_escalator"}),
    ("v-en-guard", "en-IN-Chirp3-HD-Charon", "My mother uses a wheelchair, she is in a green saree, and she needs to get to Maan", {"tool": "call_guard"}),
]

creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
s = AuthorizedSession(creds)
(OUT / "synth").mkdir(parents=True, exist_ok=True)
labels = []
for cid, voice, text, expect in CASES:
    r = s.post("https://texttospeech.googleapis.com/v1/text:synthesize", timeout=30,
               headers={"x-goog-user-project": os.environ["GOOGLE_CLOUD_PROJECT"]},
               json={"input": {"text": text}, "voice": {"languageCode": voice[:5], "name": voice},
                     "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 24000}})
    r.raise_for_status()
    clean = OUT / "synth" / f"{cid}.wav"
    clean.write_bytes(base64.b64decode(r.json()["audioContent"]))
    # brown noise at about -22 dB under the voice: platform hum, not a quiet room
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clean), "-f", "lavfi", "-i", "anoisesrc=color=brown:amplitude=0.08",
                    "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:weights=1 1", "-ac", "1", "-b:a", "48k",
                    str(OUT / "synth" / f"{cid}.mp3")], check=True)
    clean.unlink()
    labels.append({"id": cid, "audio": f"synth/{cid}.mp3", "source": "tts+noise", "said": text, "expect": expect})
    print(cid, "ok")
(OUT / "labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=1))
