# Sobat: say it once, the Pune Metro does the rest

**Sobat** (सोबत, Marathi for "together", "a companion") is the Pune Metro Pink Line (Line 3, Maan to District Court, 23 stations) as one voice agent. A rider speaks or types in Marathi, Hindi or English, mixed is fine, and can add a photo. Gemini does the thing: plans the trip, quotes and issues the ticket, calls a guard, files a report with the photo, answers about the station. The reply is spoken back in the rider's own language, and a staff screen shows the guards what the rider needs. Built solo, on 5 Dec 2026, on a moving Pink Line train, for GDG Pune "Build with Gemini: Pune Metro Edition".

Tap **Live** for a hands-free conversation: Gemini Live streams audio both ways and calls the same tools mid-sentence (first spoken audio about 1 s after a request, measured on Cloud Run on 5 Dec).

## Try it

- Rider: https://sobat-1063976633663.asia-south1.run.app
- Staff screen: https://sobat-1063976633663.asia-south1.run.app/staff
- Code: https://github.com/itssaharsh/sobat

Open the rider page on a phone, hold the mic and say anything. Keep /staff open on a second screen to watch requests land.

## The problem

A first-time rider, an elderly rider, a rider who reads only Marathi, or a rider in a wheelchair meets a ticket counter, a vending screen and a station map that all expect one language, one tap path and one fluent reader. The rider's real sentence is "two tickets to Hinjawadi Phase 1", or "my grandmother is in a wheelchair, she must get to Wakad Chowk". Today that sentence has to be broken into screens, or shouted at a guard who may be a platform away. The people who are failed first are exactly the ones who need the metro most.

## What it does

One sentence in, the right action out. Gemini chooses among five actions plus one lookup:

| Action | What happens |
|---|---|
| `plan_trip` | Route, direction, stops, fare and minutes between two stations |
| `buy_ticket` | Quotes first. The rider says "हो" (yes). `confirm_payment` then issues HMAC-signed QR tickets (sandbox payment) |
| `call_guard` | Need, clothing and destination appear on the guards' screen at the rider's station |
| `report_issue` | A report with category and severity; if a photo is attached, Gemini describes what it sees |
| `station_info` | Entrances, neighbouring stations, open or closed, hours |

Examples, typed or spoken:

- "मला हिंजवडी फेज १ ला दोन तिकीट पाहिजेत" becomes a quote for two tickets to Hinjawadi Phase 1. The rider says "हो", and two QR tickets appear.
- "मेरी दादी व्हीलचेयर पर हैं, नीली साड़ी, उन्हें वाकड चौक जाना है" becomes a guard call: need wheelchair, wearing a blue saree, going to Wakad Chowk. The guard's card shows it, and the rider gets a spoken Hindi reply.

For anything urgent (fall, fire, fainting, harassment) the agent starts the need with EMERGENCY and tells the rider to call 112. It never promises what staff will bring or when they will arrive.

The staff screen (`/staff`) shows the Pink Line map with live help requests and reports, plus tickets sold by voice. A guard can reply by voice in Marathi; a second Gemini agent turns that into the rider's language.

## How it works

```mermaid
flowchart LR
  R["Rider phone<br/>voice, text, photo"] --> C["FastAPI on Cloud Run<br/>asia-south1"]
  C --> G["Gemini 3.5 Flash on Vertex AI<br/>audio + photo in, function calling"]
  G -->|tool calls| M["Metro state<br/>stations, fares, orders,<br/>tickets, help, reports"]
  M --> G
  G -->|reply text + language| C
  C --> T["Cloud Text-to-Speech<br/>Chirp 3 HD mr / hi / en"]
  T --> R
  M --> S["Staff screen /staff<br/>Pink Line map, live requests"]
  S -->|guard voice reply, Marathi| A["Staff agent (Gemini)"]
  A -->|rider's language| R
```

How each Gemini capability is used:

- **Audio, directly.** One call hears the rider's recording. There is no separate speech-to-text step, so mixed Marathi, Hindi and English reaches the model as spoken.
- **Vision.** A photo travels in the same call. `report_issue` and `call_guard` attach it to the staff card, and Gemini describes what it sees in the report.
- **Reasoning and tools.** Gemini picks among six tools by function calling, with thinking level low. Every fare, time and fact in the reply comes from a tool result, not the model's memory. A purchase is two steps: `buy_ticket` quotes, and `confirm_payment` runs only after the rider clearly says yes in the same conversation.
- **Context.** Session history is kept (the audio and photo are replaced by the transcript Gemini heard), so "हो" after a quote means that quote.
- **Speech.** Replies are spoken with Google Cloud Text-to-Speech Chirp 3 HD voices (mr-IN, hi-IN, en-IN). Gemini TTS is the fallback.
- **Second agent.** The staff agent takes the guard's Marathi voice or typed reply and rewrites it for the rider in the rider's language, keeping every fact.
- **Fallback routes.** Vertex asia-south1, then Vertex global, then Gemini 3.8 Flash.

Measured latency on Vertex asia-south1: one agent turn takes about 3 to 9 s (two model calls when a tool runs); speech about 0.9 s once warm.

## What's real and what's sandbox

| Part | Status |
|---|---|
| 23 Pink Line stations with Marathi names | Real. From OpenStreetMap (ODbL), fetched by `scripts/fetch_stations.py` on 5 Dec |
| Distances | Computed from coordinates, scaled to the official 23.2 km route length |
| Fares | Published slabs (up to 2 km ₹12; 2 to 4 km ₹25; 4 to 8 km ₹37; 8 to 12 km ₹43; full line ₹62). The slabs between 12 and 18 km are being confirmed from the station fare chart |
| Hours and frequency | From 6 AM, about every 6 minutes at peak and 12 off-peak (Swarajya, Nov 2026) |
| Gemini, Cloud TTS, Cloud Run | Real, live |
| Tickets | HMAC-signed QR codes (segno) issued by this app. Not valid for travel |
| Payment | Sandbox. No Pink Line ticketing API is public. A button can open the metro's official WhatsApp ticket bot |
| Trip minutes | An estimate by stops, not a timetable |
| Live train positions | Not used |
| State | In memory on one instance; it resets on restart |

## Eval

`eval/run_eval.py` sends labelled requests to the agent and passes a case when the first tool and every expected field match. On 5 Dec at 11:45 IST, 12 of 12 typed requests (Marathi, Hindi, English, mixed) chose the right tool and fields.

```
python3 eval/run_eval.py http://127.0.0.1:8090
```

Cases are in `eval/cases.json`; results are written to `eval/results.json`.

## Run locally

```
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# Vertex AI
export GEMINI_BACKEND=vertex GOOGLE_CLOUD_PROJECT=<project> GOOGLE_CLOUD_LOCATION=asia-south1
# or AI Studio
export GEMINI_API_KEY=<key>

uvicorn app.main:app --port 8090
```

Cloud Text-to-Speech needs Google Cloud credentials (the Vertex setup); with an AI Studio key, speech falls back to Gemini TTS.

## Deploy

```
gcloud run deploy sobat --source . --region asia-south1 \
  --set-env-vars GEMINI_BACKEND=vertex,GOOGLE_CLOUD_PROJECT=<project>,GOOGLE_CLOUD_LOCATION=asia-south1 \
  --max-instances 1 --allow-unauthenticated
```

State is in memory, so keep a single instance.

## What's next

| Next | Why it is not built today |
|---|---|
| Real payment through the operator's ticketing API or ONDC | No Pink Line ticketing API is public, so payment is a sandbox |
| WhatsApp Business handoff to the official bot | The official bot's number is pending |
| Live train positions and next-train times | Needs the operator's feed |
| Seat- and coach-level crowding | Needs coach sensors or CCTV |
| Purple and Aqua lines | This build covers the Pink Line only; other lines need their own station and fare data |
| Kiosk mode and guard handsets | Built for a phone and a staff screen first; the agent and tools are the same |
| A station "prop hunt" exploration game for first-time riders | Out of scope for a one-day build |

## Data and credits

Station names, positions and entrances: © OpenStreetMap contributors, ODbL. Route length and fares: Swarajya and Pune Metro Line 3 fare reports, Nov 2026. Voices: Google Cloud Text-to-Speech Chirp 3 HD. Model: Gemini on Vertex AI.

## Built on 5 Dec 2026

Planned before 5 Dec (the idea and data checks). All code was written on 5 Dec 2026, after the build window opened, solo, on a moving Pink Line train. The first commit is `7502f97`.
