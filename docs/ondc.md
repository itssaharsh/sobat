# Going live on ONDC (Pune Metro tickets)

Sobat is a **buyer app (BAP)**. Pune Metro's seller app (BPP) issues the gate QR. Code: `app/ondc.py` (adapter), `app/ondc_mock_bpp.py` (MOCK seller). Spec followed: `ONDC-Official/mobility-specification` branch `draft-TRV11-2.1.0`, commit `8882ee7` (domain `ONDC:TRV11`, version 2.1.0); signing per `ONDC-Official/developer-docs` `registry/signing-verification.md`. Details and inferences are in the `app/ondc.py` docstring.

## Switches

| Env | Default | Meaning |
|---|---|---|
| `TICKETING` | `sandbox` | `ondc` sends metro quote/pay through the adapter |
| `ONDC_MODE` | `mock` | `mock` mounts the MOCK seller and signs with a throwaway key; anything else is live |
| `ONDC_SUBSCRIBER_ID` | `sobat.example.com` | your FQDN, the registry subscriber_id |
| `ONDC_UNIQUE_KEY_ID` | `dev-key-1` | key id sent at subscribe |
| `ONDC_SIGNING_PRIVATE_KEY` | none | base64 Ed25519 key (required when live) |
| `ONDC_GATEWAY_URL` | `https://staging.gateway.proteantech.in` | search goes here; other calls go to the seller's `bpp_uri` |
| `ONDC_BPP_PUBLIC_KEYS` | `{}` | JSON `{seller_subscriber_id: public_key}` used to verify callbacks |
| `ONDC_BAP_URI` | `https://<subscriber_id>/ondc` | where sellers call back (`/ondc/on_search` etc.) |
| `ONDC_FINDER_FEE_PCT`, `ONDC_TIMEOUT_S` | `1`, `20` | finder fee offered in BAP_TERMS; callback wait |

Dev key: `python3 scripts/gen_ondc_key.py` writes to git-ignored `.ondc-keys/`. Never commit keys.

## 1. Register as a BAP

Per ONDC `registry/Onboarding of Participants.md`:
1. Own a domain (the subscriber_id, e.g. `buyer.yourdomain.in`) with a valid SSL certificate (OCSP checked).
2. Sign up at portal.ondc.org, complete the profile, raise an "environment access request" for whitelisting (6 to 48 hours).
3. Generate an Ed25519 signing pair (our script) and an X25519 encryption pair (ONDC reference utility; not built here).
4. Sign a `request_id` with the signing key (no hashing) and host `https://<subscriber_id>/ondc-site-verification.html` containing it.
5. Host `/on_subscribe`: decrypt the registry's challenge with the X25519 shared key (AES) and return `{"answer": ...}`. Not built here; ONDC provides an on_subscribe utility.
6. POST `/subscribe` with `ops_no: 1` (buyer app), domain `ONDC:TRV11`, city `std:020`, your keys and `unique_key_id`.
7. Confirm with `/v2.0/lookup`.

Note: the ONDC doc marks the **staging registry as decommissioned**. The registry steps now run against pre-prod (`preprod.registry.ondc.org/ondc/subscribe`, gateway `https://preprod.gateway.ondc.org/`). The staging gateway URL is only our default because ONDC's own config still lists it; set `ONDC_GATEWAY_URL` to pre-prod. Ask ONDC support which environment Maha-Metro is on.

## 2. Pre-prod testing and logs

ONDC reviews logs, not code. For TRV11 metro, submit request and response payloads for all enabled APIs by pull request to `ONDC-Official/verification-logs` (folder `TRV11/<your entity>`, files named `search_1.json`, `on_search.json` ...). Required flows: METRO_STATION_CODE, METRO_GPS, METRO_USER_CANCEL, METRO_TECHNICAL_CANCEL. Check them first with `https://log-validation.ondc.org/api/validate/trv`. IGM (grievance) logs go in the same PR; RSF (settlement) logs in a separate PR. Gaps: we do not yet do GPS search, cancel, update or IGM, so a full submission needs those built.

## 3. Payment collection and settlement

The mock flow has the BAP collect payment (`collected_by: BAP`) between on_init and confirm; the rider's "yes" is the only payment today. Going live needs:
- A real payment gateway collecting the on_init amount before we call confirm (and refunds on cancel).
- The BAP-collects model means we settle with the seller: BAP_TERMS/BPP_TERMS carry `BUYER_FINDER_FEES_PERCENTAGE`, `SETTLEMENT_AMOUNT` (amount owed to the seller after our finder fee), `SETTLEMENT_WINDOW`, `SETTLEMENT_BASIS`, `SETTLEMENT_TYPE`. Our current values are placeholders (fee 1%, `SETTLEMENT_AMOUNT` = full total, which is wrong: it must be total minus finder fee). Agree the real numbers with Maha-Metro and the ONDC settlement rules (RSF) with finance.
- A collector entity (the legal owner of the subscriber_id) with a bank account for settlement, and reconciliation reports.

## 4. What Maha-Metro or its seller app must provide

- Confirmation they are live on ONDC TRV11 for Pune, their subscriber_id and which environment to test on (pre-prod).
- Their real station codes, provider/item ids and fare products (we infer codes from names), and whether their catalog matches the spec's station-code search.
- Their QR format and how gates validate it (the spec example is a base64 PNG token; we show it as an image). The gate must validate the seller's QR, not ours.
- Settlement terms, finder-fee agreement, cancellation and refund terms, and a test account on their side.
- Registry presence so we can look up their public key.

## 5. What is mock today

- The whole seller side (`app/ondc_mock_bpp.py`): stations and fares come from `app/metro.py`, the QR is `MOCK-ONDC|...`. No gate accepts it.
- In mock mode the adapter calls the mock in-process and signs with a throwaway key; HTTP to a real gateway is written but untested against any real endpoint.
- Not built: registry lookup of seller keys (we pin keys via env), `/subscribe` and `/on_subscribe`, site-verification page, payment gateway, billing details from the rider (placeholder name/email/phone are sent), cancel/update/support, GPS search, multi-seller catalogs and fan-out (we take the first provider and item), persistence (state is in memory like the rest of Sobat), IGM, RSF.
- Not verified: our JSON against the ONDC log validator, and the exact Authorization header spacing in `headers=` (the docs show `(created) (expires) digest` in one place and without spaces in another; we follow the reference code).
- Gate scanning: `verify_ticket` accepts QRs we were issued in ondc mode. Real gates must call the seller.
