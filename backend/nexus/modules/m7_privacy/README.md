# M7 Privacy Firewall

**Owner:** Tajammul Iqbal (secondary: Hussain Gillani)
**Status:** v0 (Phase 5). Regex detectors with Luhn for cards, a per-request placeholder map,
redact / rehydrate, a sensitivity threshold that refuses escalation, leak counting on every
outbound payload, and stats. **Missing for v1 (P8):** NER-based detection (Presidio or spaCy)
replacing the weak name heuristic, a leakage evaluation on a labelled corpus, and the
"quality impact of redaction" measurement.
**Proposal section:** "M7 - Privacy Firewall"

## What this module does

1. `detectors.py` finds spans: EMAIL, PHONE, URL, IBAN, CARD (Luhn-checked), API_KEY and NAME
   (two capitalised words, *weak by design and labelled so*). Each kind has a weight.
2. `redact(texts)` replaces every span with `<KIND_n>`; the same value always gets the same
   placeholder inside a request, across all messages, so the cloud model can refer to
   `<EMAIL_1>` consistently.
3. `escalation_allowed(redaction, threshold)`: the sum of weights is the sensitivity score;
   above the threshold (`sensitivity_threshold` setting, default 6) escalation is refused and
   the request is answered locally with `escalation_refused=true, refusal_reason="sensitivity"`.
4. Just before a cloud call M6 runs `leaks_in(outbound texts)` and stores the count on the
   request; `GET /api/v1/privacy/stats` reports `leakage_rate` over escalated requests.
5. `rehydrate(answer, placeholders)` puts the originals back, tolerating `EMAIL_1` without the
   angle brackets.

## Files

| File | Role |
|---|---|
| `detectors.py` | `detect_all`, `scrub`, `luhn_ok`, `sensitivity_score`, `WEIGHTS` |
| `service.py` | `PlaceholderMap`, `redact`, `rehydrate`, `leaks_in`, `escalation_allowed`, `PrivacyService.stats` |
| `schemas.py` | `RedactIn/Out`, `PrivacyStatsOut` |
| `router.py` | `POST /api/v1/privacy/redact`, `GET /api/v1/privacy/stats` |
| `tests/` | Detectors, consistent placeholders, rehydration, refusal, the "raw email never reaches the cloud client" proof lives in M6's tests |

## Learning notes

- **Why placeholders instead of deletion.** The cloud model still needs to know *that* there
  is an email address to answer well ("reply to <EMAIL_1> with the invoice"); it does not need
  to know *which*. Rehydration restores it locally.
- **Why a score and a threshold.** One phone number is a small disclosure; a card number plus
  an API key is not. Weights let an institution set a line; above it nothing leaves.
- **Why measure leakage.** The claim "raw sensitive data never leaves the machine" is only as
  good as the detectors. Counting what a detector still finds in the outbound text is a cheap
  lower bound on leaks and is reported, not assumed.
