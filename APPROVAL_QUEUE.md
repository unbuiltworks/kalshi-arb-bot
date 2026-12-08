# Owner approval queue (consolidated) — updated 2026-12-08 05:45Z

Nothing below has been applied. Each item needs explicit owner approval in your own words.

## 1. BTC5m capital share (Publisher l5-pmus-live)
- Change: `L5_ACCOUNT_LANE_SHARES=BTC5M=1` (currently `pmus-sports-two-sided=1`).
- Precondition met: Sports locked 05:35:02Z, 0 open orders, $0 resting, $0 inventory, no fills 04:30–05:37Z.
- Effect: the first full publisher check takes about 26 min. After that, BTC5m's venue state reads OK.

## 2. BTC5m dashboard attestation (owner action)
Variables on l5-btc5m-live: WINWIN_DECIDE=`ON`, TAKER_SLIPPAGE_TICKS=`0`,
TAKER_COMPLETION_MAX_USD=`0.20`, TAKER_MIN_MARGIN=`0.01`, RECOVERY_TAKER not `YES`.
(In progress, dev/l5-btc5m-attest: a logging-only release that prints these at boot. It would need approval for a disarmed deploy, plus a new SHA in the live approval.)

## 3. BTC5m live arming — release 5f547e46, config B, 12 windows
Exact documents are generated and parser-validated by `scripts/l5_btc5m_arming_package.py`
(branch dev/l5-btc5m-attest) once T0 is chosen; they are attached when ready.
Requires: items 1–2 done, fresh preflight, arm at least 10 min before T0.

## 4. Sports (development; approval only to deploy)
Branches: dev/sports-recorder-coverage, dev/sports-candidate-breadth, dev/sports-winwin-controller.
Results and deploy proposals are added here as they complete.
