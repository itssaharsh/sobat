# Sobat: say it once, and the Pune Metro answers in your language

**Sobat** (सोबत, Marathi for "together", "a companion") is the Pune Metro Pink Line (Line 3, Maan to District Court, 23 stations) as one voice agent. A rider speaks or types in Marathi, Hindi or English, mixed is fine, and can add a photo. Say "my grandmother is in a wheelchair, blue saree, going to Aundh" in Hindi: the guards' screen shows the need, the clothing and the destination, a guard answers in Marathi, and the rider hears the answer in Hindi. The same sentence-in, action-out loop buys the ticket, plans the trip, files a photo report and answers about the station, and every reply is spoken in the rider's own language. Built solo on 5 Dec 2026 for GDG Pune "Build with Gemini: Pune Metro Edition", begun on a moving Pink Line train.

![Sobat: a Hindi request for a grandmother in a wheelchair reached the guards; the guard answered in Marathi and the rider reads and hears it in Hindi](docs/sobat-rider.png)

Tap **Live** for a hands-free conversation: Gemini Live streams audio both ways and calls the same tools mid-sentence (first spoken audio about 1 s after a request, measured on Cloud Run on 5 Dec).

## Try it

- Rider: https://sobat-1063976633663.asia-south1.run.app
- Staff screen: https://sobat-1063976633663.asia-south1.run.app/staff (every station), or one station's guards: https://sobat-1063976633663.asia-south1.run.app/staff?station=Aundh
- Both at once (rider phone beside the guards' screen, for one person on a laptop): https://sobat-1063976633663.asia-south1.run.app/both
- Code: https://github.com/itssaharsh/sobat

Open the rider page on a phone, hold the mic and say anything. Keep /staff open on a second screen to watch requests land.

## For judges

| Criterion | Where to see it |
|---|---|
| Impact (40) | A rider who today must find a counter to ask for help says one sentence in their own language, and the guard's answer comes back in that language (`/both` shows both sides). The same sentence-in, action-out loop covers tickets, trips, reports and station questions |
| Technical depth and execution (30) | One Gemini call hears the audio itself (no speech-to-text), reads a photo and picks tools by function calling; a second Gemini agent translates the guard; Gemini Live streams both ways. Eval on the live service: 13/13 typed, 8/8 spoken (see Eval) |
| Creativity (20) | Two people, two languages, one sentence each: rider and guard never share a language and never need to |
| Presentation (10) | The page opens on a replay of a real run; `/both` lets one person play rider and guard; slides at `/static/slides.html` |
| WhatsApp (no app to install) | `/wa` is a chat simulator that posts to the same Twilio-format webhook as a real phone: ask for a ticket, open the sandbox pay link (`/pay/<order>`, no money moves) and the QR tickets come back on the thread. Real phone: Twilio WhatsApp Sandbox at `/api/whatsapp/webhook` |

## The problem

> "Currently, we need to go to the ticket counter to request assistance, which can be challenging, especially at unfamiliar stations." (a Pune college student, AccessIndia mailing list, Jan 2025)

> "Passengers also faced some initial confusion over ticket scanning and interchange arrangements." (Free Press Journal, on the Pink Line's first day, 4 Nov 2026)

A rider's real need is one sentence: "my grandmother is in a wheelchair, she must get to Aundh", or "two tickets to Balewadi High Street". Today that sentence has to be carried to a counter, broken into screens, or said to a guard who may be a platform away and may not speak the rider's language. The people who are failed first are the ones who need the metro most.

## What it does

One sentence in, the right action out. Gemini chooses among five actions plus one lookup:

| Action | What happens |
|---|---|
| `plan_trip` | Route, direction, stops, fare and minutes between two stations |
| `buy_ticket` | Quotes first. The rider says "हो" (yes). `confirm_payment` then issues HMAC-signed QR tickets (sandbox payment) |
| `call_guard` | Need, clothing and destination appear on the staff screen; the guard's Marathi reply comes back in the rider's language |
| `report_issue` | A report with category and severity; if a photo is attached, Gemini describes what it sees |
| `station_info` | Entrances, neighbouring stations, open or closed, hours |

Examples, typed or spoken:

- "मेरी दादी व्हीलचेयर पर हैं, नीली साड़ी, उन्हें औंध जाना है" becomes a guard call: need wheelchair, wearing a blue saree, going to Aundh. The guard's card shows it. The guard says "मी गेट एकजवळच्या लिफ्टपाशी व्हीलचेअर घेऊन येतोय" in Marathi, and the rider hears it in Hindi.
- "मला बालेवाडी हाय स्ट्रीटला दोन तिकीट पाहिजेत" becomes a quote for two tickets. The rider says "हो", and two QR tickets appear.
- "Swargate la kasa jaycha?" (not on this line): ride to District Court, change to the Purple line, with a separate ticket for that line.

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

Measured latency on Vertex asia-south1: in the eval below, run against the live service, the median turn took 2.4 s typed and 3.7 s from audio, timed on the server (two model calls when a tool runs); speech about 0.9 s once warm.

## What's real and what's sandbox

| Part | Status |
|---|---|
| 23 Pink Line stations with Marathi names | Real. From OpenStreetMap (ODbL), fetched by `scripts/fetch_stations.py` on 5 Dec |
| Distances | Computed from coordinates, scaled to the official 23.2 km route length |
| Fares | Reported slabs (up to 2 km ₹12; 2 to 4 km ₹25; 4 to 8 km ₹37; 8 to 12 km ₹43; full line ₹62). The reports give no slab between 12 km and the full line, so trips over 12 km are charged the full-line ₹62. Set `FARE_SLABS` to the station fare chart |
| Hours and frequency | From 6 AM, about every 6 minutes at peak and 12 off-peak (Swarajya, Nov 2026) |
| Gemini, Cloud TTS, Cloud Run | Real, live |
| Tickets | HMAC-signed QR codes (segno) issued by this app. Not valid for travel |
| Payment | Sandbox. No Pink Line ticketing API is public |
| Trip minutes | An estimate by stops, not a timetable |
| Live train positions | Not used |
| State | In memory on one instance; it resets on restart |

## Eval

`eval/run_eval.py` sends labelled requests to the agent and passes a case when the first tool and every expected field match, and, for a guard call, when the reply promises no time or action ("soon", "लवकर", "जल्द" and others). On 5 Dec 2026, against the live Cloud Run service:

| Kind | Cases | Correct | Median time |
|---|---|---|---|
| Typed (Marathi, Hindi, English, mixed, plus one that must ask which station first) | 13 | 13 | 2.4 s |
| Spoken, synthetic: Cloud TTS voices Sobat never uses, with brown noise mixed under the voice (`scripts/make_voice_clips.py`) | 8 | 8 | 3.7 s |

The spoken cases go to Gemini as audio, with no transcript. They are synthetic speakers, not riders; recordings from real riders are the next cases to add.

```
python3 eval/run_eval.py http://127.0.0.1:8090
```

Typed cases are in `eval/cases.json`, audio cases in `eval/clips/labels.json`; results are written to `eval/results.json`.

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

## Payments: sandbox or Razorpay test mode

`PAYMENTS=sandbox` (default) keeps the fake Pay button: no money moves. `PAYMENTS=razorpay` makes every quote carry a Razorpay Payment Link, and tickets are issued only after the server verifies Razorpay's signature (the Pay button and the spoken "हो" can no longer pay). WhatsApp delivers the link and the tickets (`send_whatsapp`); Twilio does no payment.

1. Razorpay dashboard: switch to **Test mode** (top bar), then Account & Settings → **API keys** → Generate. Set `RAZORPAY_KEY_ID` (`rzp_test_...`) and `RAZORPAY_KEY_SECRET`.
2. Dashboard → Account & Settings → **Webhooks** → Add: URL `https://<your-host>/api/payments/razorpay/webhook`, a secret of your choice (set it as `RAZORPAY_WEBHOOK_SECRET`), events **payment_link.paid** and **payment.captured**.
3. Set `PAYMENTS=razorpay` and `PUBLIC_BASE_URL=https://<your-host>` (Razorpay needs a public https callback; use a tunnel on a laptop).
4. Ask for a ticket on WhatsApp, open the link, choose UPI and enter the test UPI id `success@razorpay` (`failure@razorpay` tests a failed payment). Pages are labelled "TEST MODE: no real money" while the key starts with `rzp_test_`.
5. A `rzp_live_` key makes the app refuse to start unless `PAYMENTS_LIVE=1`.

Note: the rider web page's quote card (`app.js`) still shows the sandbox Pay button; in razorpay mode it gets an error, so riders pay through the WhatsApp link or `/pay/<order>`.

## Reports and the hand-off to Maha-Metro

Reports go open, triaged, sent_to_authority, acknowledged, assigned, fixed (forward only). Nothing is sent to the authority by default: the rider's and the staff card get "Send to Maha-Metro", which opens a prefilled mailto (official customer-care email) or wa.me link that a person sends. Official channels and sources are in `AUTHORITY` in `app/reports.py` (checked 2026-12-05); no official complaint WhatsApp was found, so none is assumed.

### Call + email authority (real sending, staff-confirmed)

The staff card's "Call + email authority" button (`app/authority.py`) sends one email (Gmail SMTP, photo attached, English + Marathi body written by Gemini with a code fallback, subject `[Sobat] <severity> <category> at <station> · <id>`) and places one Twilio voice call (Gemini script, spoken in English then Marathi with Chirp 3 HD, `<Gather>`: press 1 acknowledges, 2 repeats). The timeline shows Email sent, Call placed, Answered, Pressed 1.

Env: `AUTHORITY_CALL_TO`, `AUTHORITY_EMAIL_TO`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_VOICE_FROM`, `SMTP_HOST` (smtp.gmail.com), `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD` (a Gmail app password), `SMTP_FROM`, `PUBLIC_BASE_URL` (a public https URL; Twilio fetches the audio and posts the key press there).

Safety rules, enforced in code:
- Destinations are `AUTHORITY_CALL_TO` and `AUTHORITY_EMAIL_TO` only. No default. Official contacts (1800 270 5501, which is also the emergency control room, and any @mahametro.org address) are refused even if set; they stay in `AUTHORITY` for display.
- A send happens only when staff confirm on that one report, after the dialog shows the exact destinations. Filing a report never sends.
- One call and one email per report, at most 10 sends per hour overall.
- The photo is attached only if the rider consented.
- In tests and demos, use your own phone number and email.

Twilio console: sign up, then Phone Numbers > Manage > Buy a number with Voice capability (or on a trial account use the trial number), and set it as `TWILIO_VOICE_FROM`. A trial account can call only Verified Caller IDs: Phone Numbers > Manage > Verified Caller IDs > Add, enter your phone, enter the code Twilio calls you with. Trial calls begin with a Twilio notice and need a key press first. Check Voice > Settings > Geo permissions allows India.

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
| Staff sign-in, and photos kept only until a request is closed | Today `/staff` is an open demo board (filter it to one station with `?station=`), so judges can watch requests land |
| Recordings from real riders in the eval | Today's spoken cases are synthetic voices with noise |
| Kiosk mode and guard handsets | Built for a phone and a staff screen first; the agent and tools are the same |
| A station "prop hunt" exploration game for first-time riders | Out of scope for a one-day build |

## Data and credits

Station names, positions and entrances: © OpenStreetMap contributors, ODbL. Route length and fares: Swarajya and Pune Metro Line 3 fare reports, Nov 2026. Voices: Google Cloud Text-to-Speech Chirp 3 HD. Model: Gemini on Vertex AI. Licence: MIT (see `LICENSE`).

## Built on 5 Dec 2026

Planned before 5 Dec (the idea and data checks). All code was written on 5 Dec 2026, after the build window opened, solo, beginning on a moving Pink Line train. The first commit is `7502f97`.

The registered stage-1 idea was the guard-assistance request alone; on 5 Dec the organisers on site confirmed that widening it to the whole line, and writing the code with an AI coding assistant (Claude Code), were allowed. Inside the product, every model call is Gemini, through the Gemini API (google-genai SDK) on Vertex AI with the event's cloud credits; the same code runs on a Google AI Studio key (see Run locally).

## API (what each screen calls)

| Who | Method and path | What it does |
|---|---|---|
| Rider | `POST /api/talk` (form: session, station, text or audio, photo) | One Gemini turn: hears, picks a tool, acts, answers in the rider's language |
| Rider | `POST /api/orders/{id}/pay` | Sandbox payment; issues HMAC-signed QR tickets |
| Rider | `GET /api/me/{session}` | The rider's own requests and reports, with the guard's reply |
| Rider | `GET /api/departures?station=` | Next trains both ways (scheduled timetable) |
| Rider | `GET /api/announcements?station=&since=` | Staff announcements in mr/hi/en |
| Guard handset `/guard` and staff screen `/staff` | `GET /api/board` | Open help requests, reports, ticket counts |
| Guard | `POST /api/help/{id}` `{status: "accepted"\|"done", guard}` | Claim a request by name (409 if another guard has it), or close it |
| Guard | `POST /api/help/{id}/reply` (form: audio or text) | The guard's Marathi reply, turned into the rider's language by Gemini |
| Staff | `POST /api/reports/{id}` `{status}` | Acknowledge or fix a problem report |
| Staff | `POST /api/announce` (form: text or audio, station, kind) | Announcement to riders, translated to mr/hi/en |
| Gate `/gate` | `POST /api/tickets/scan` `{code, station, direction}` | Entry or exit check of a signed ticket |
| WhatsApp | `POST /api/whatsapp/webhook` | Twilio or Meta WhatsApp messages into the same agent; `/wa` simulates it |
| Anyone | `GET /api/health`, `GET /api/health/gemini` | Liveness and a real Gemini round trip |
