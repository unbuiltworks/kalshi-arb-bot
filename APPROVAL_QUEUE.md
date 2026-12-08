# Owner approval queue (consolidated) — updated 2026-12-08 23:50Z

Nothing below is applied unless marked done. Every item needs explicit owner approval, in your own words, for an exact SHA.
Account figures are kept out of this public file.

## Current state (23:50Z)
- BTC5m lane is locked (L5_SUBMIT_PAUSE=1, L5_SHADOW_ONLY=1), disarmed, on c4565cbc, with no open orders.
- Completion logic is FROZEN (owner, 2026-12-08). PATIENT_094_FLOOR60 is registered as prospective offline only (dev/l5-btc5m-completion-opt 66909a52).
- Primary BTC5m objective: opening quality (analysis in progress).

## A. BTC5m 40-order experiment, package A: 7c53618e (logging only), 12 windows
- Package: dev/l5-btc5m-exp40 e0f8d6b1, analysis/l5/btc5m/exp40/CAMPAIGN_PACKAGES.md. Limits and completion are unchanged.
- Arming must be issued at least 25 min before T0. Fresh preflight plus the recorder check (analyze.py --check-recorder).
## B. BTC5m experiment, package B: same SHA. Separate approval, only after A ends cleanly with full tape.

## C. Recorder book-cap: dev/l5-recorder-book-cap 8e34412e (based on deployed 071697c8)
- After deploy, set PMUS_WS_LADDER_LOG_CAP=80, PMUS_WS_TRADES_LOG=500, PMUS_WS_TRADES_LOG_MARKETS_PER_DOC=2. Unset variables keep output identical to today.
- Ladder rows lost fall from 12.8% to 0.18%. About +50 MB/day of logs; no disk impact.
- Precondition: owner confirms PMUS_WS_LADDER_HISTORY >= 80. Rollback: unset the variables or redeploy 071697c8. 124 focused tests pass; full suite pending.

## D. Resident arming: dev/l5-btc5m-resident-arming df7f0a83. Full suite shows no new failures vs baseline. Approval package in preparation.
## E. Runtime configuration attestation: in preparation (dev/l5-btc5m-runtime-attest).

## Not proposed (research concluded)
- Sports fixed two-tick maker (dev/l5-sports-two-tick 0920484f): loses on holdout. Do not advance.
- BTC5m completion variants (4345c4b5): no robust candidate.

---
## Earlier queue (06:45Z; items may be superseded)

Nothing below is applied unless marked done. Every item needs explicit owner approval, in your own words, for an exact SHA.
Account figures are kept out of this public file and are in the private session package.

## Done (owner-approved)
- Publisher lane share Sports -> BTC5M=1 (05:45Z). VA OK since 06:16Z.

## 1. BTC5m live arming — release 5f547e46, config B, 12 windows
- Needs: owner dashboard read of the five values (TAKER_SLIPPAGE_TICKS must be set explicitly to 0; the release defaults to 1), a fresh preflight (VA OK, gate mode ENFORCE, disarmed, no open orders) and arming at least 10 min before T0.
- Documents generated and parser-validated by scripts/l5_btc5m_arming_package.py (dev/l5-btc5m-attest 746e0345).
- Owner-only: PMUS_Q1_LIVE=YES, PMUS_Q1_ARM = existing PMUS_Q1_SESSION_ID.
- Optional instead of the dashboard read: disarmed deploy of logging-only attestation release 746e0345.

## 2. Publisher RC1 — dev/l5-publisher-rc1 3a78890a (do this BEFORE BTC5m arming)
- VA cash-freshness fix (2c972ab4): VA was REFUSED ~19% of the time (CASH_STALE / CASH_NOT_READ) because cash was paired with a long pass. Balance reads were fine. Bounds and ceiling unchanged.
- Fast restart resume (L5_ACCOUNT_JOURNAL_RESUME=1) + shared allocation (0b5d3734; gate stays off unless L5_LANE_ALLOCATION_PATH is set).
- Full test_l5_* suite: RC 19 fail / c63f051e 20 fail; no new failures.
- The BTC5m 5f547e46 image reads the RC's VA block unchanged (same schema). The BTC5m-side lane gate is ported to dev/l5-btc5m-lane-gate cbe18af9 (3131 pass, 0 fail; off unless the allocation path is set). Not needed for the next campaign.
- Proposed: deploy 3a78890a to l5-pmus-live with L5_ACCOUNT_JOURNAL_RESUME=1, no allocation path, lane shares unchanged (BTC5M=1).

## 3. Accounting corrections (not required for BTC5m)
- Correction list sha c9e068ba (verified dry run).
- Nov-16 11:45Z market: unreadable fills.

## 4. Sports shadow RC: dev/sports-shadow-rc1 35ce335e (full suite 9117 pass, 0 fail). Proposed log-only flags: PMUS_L5_HYBRID_SHADOW=1, PMUS_SPORTS_WINWIN_CONTROLLER=1, SPORTS_WINWIN_SHADOW=1. Order-affecting flags (PMUS_FAIR_SPREAD_AWARE*, PMUS_RACKET_LINES) and recorder/tape settings excluded. Contains:
- 26f76795: unified Win-Win + pre-existing test fixes.
- 7031e298 + recorder ba8a18b2: recording coverage.
- 3fb96694: candidate breadth.
- 3c23d5de: two-tick maker shadow.
- Replay does not yet support a live Sports probe.

## 5. Owner inputs
- Kalshi export: fills, orders incl. cancelled, settlements, credited rewards.
