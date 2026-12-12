# Raise candidates (DOCS ONLY: not a variable, not approved)

Source: VENUE_EVIDENCE.md (2ea91135 deploy, walk 2026-12-12T05:41Z, feed_complete eof).
Nothing here is applied. Every entry needs the owner's approval in their own words,
for an exact SHA, and an `evidence_sha256` read from the deployed walk (see
RECON_RELEASE.md, "Hash-pin procedure"). `<EVIDENCE_SHA256>` is a placeholder.

## List 1 (priority, +10.70)

```json
[
 {"id": "raise-utr-gaskan-hanbra-2026-11-17",
  "market": "aec-utr-gaskan-hanbra-2026-11-17",
  "from_booked_usd": "0.00", "to_venue_usd": "5.00",
  "evidence_sha256": "<EVIDENCE_SHA256>",
  "who": "<owner, own words, date>", "why": "venue basis: DOWN round trip incl. sale, UP 5 held to settlement yes=1",
  "when_utc": "<ISO time>"},
 {"id": "raise-valorant-xjg-ur-2026-11-18",
  "market": "aec-valorant-xjg-ur-2026-11-18",
  "from_booked_usd": "-5.45", "to_venue_usd": "0.25",
  "evidence_sha256": "<EVIDENCE_SHA256>",
  "who": "<owner, own words, date>", "why": "venue basis: ledger took a phantom net UP 5; settlement yes=0",
  "when_utc": "<ISO time>"}
]
```

| market | from | to | delta |
|---|---|---|---|
| aec-utr-gaskan-hanbra-2026-11-17 | 0.00 | +5.00 | +5.00 |
| aec-valorant-xjg-ur-2026-11-18 | -5.45 | +0.25 | +5.70 |

Caveats: Valorant is "NOT VERIFIED" at intent level in RECON_FINAL (DOWN fill timing vs UP sale
not logged); the raise path checks venue-basis arithmetic, settlement and booked figure only.

## List 2 (optional, the other 30 venue-verified upward items, +6.6671)

| # | market | from | to | delta | note |
|---|---|---|---|---|---|
| 1 | cpc-btc-updown-5m-2026-11-16-0210z | UNBOOKED | +1.68 | +1.68 | |
| 2 | cpc-btc-updown-5m-2026-11-16-0340z | UNBOOKED | +0.34 | +0.34 | |
| 3 | cpc-btc-updown-5m-2026-11-16-0415z | UNBOOKED | +0.34 | +0.34 | |
| 4 | cpc-btc-updown-5m-2026-11-16-0435z | UNBOOKED | +0.34 | +0.34 | |
| 5 | cpc-btc-updown-5m-2026-11-16-0445z | UNBOOKED | +0.34 | +0.34 | |
| 6 | cpcsol-sol-updown-5m-2026-11-16-1215z | UNBOOKED | +0.34 | +0.34 | |
| 7 | cpcsol-sol-updown-5m-2026-11-16-1230z | UNBOOKED | +0.34 | +0.34 | |
| 8 | cpausp-gold-updown-15m-2026-12-03-0145z | -5.30 | -4.23 | +1.07 | also eligible for the existing superset-correction path; use one, not both |
| 9 | cpc-btc-updown-5m-2026-12-05-2250z | booked | venue | +0.0001 | precision; exact figures not in the evidence |
| 10 | veg-edm (full slug not in the evidence) | booked | 6.56 venue realized | +0.002 | rounding |
| 11-29 | 19 aec-* UNBOOKED winners (slugs not logged) | UNBOOKED | per market | +1.8050 total | need a DETAIL walk to name |
| 30 | unattributed (possibly cpc-btc-updown-5m-2026-11-16-1145z; inference) | ? | ? | +0.070 | not named in any log |

Sum of 1-10: +4.7921; with 11-30: +6.6671. List 1 + List 2 = +17.3671 (the snapshot's upward_pending).

Items 1-7 are unbooked: the raise path only accepts them if the market is settled by its rule (ledger
retired it, or the venue shows a resolution row / 0/1 value). The 11-16 class showed venue_resolution
ABSENT for the sibling 0335z; such an item will be REFUSED (RAISE_MARKET_NOT_SETTLED) by design.
Items 9-30 cannot be listed until their slugs and from/to figures are captured.
