# exp40 campaign packages A and B (for SEPARATE owner approval)

Prepared offline. Nothing here is armed, deployed or approved. Each package needs the owner's own approval, in their own words, for the exact SHA below. B can't be approved until A has completed cleanly with full tape (see "B gate"). No timestamps have been generated. T0 values are placeholders that the owner chooses.

## Common to A and B

| Item | Value |
|---|---|
| Lane code SHA | `7c53618e6aba7b560e24a861418cb5ebfb37294f` (no lane change) |
| Windows | 12 consecutive BTC5m windows (`cpc-btc-updown-5m-`), generator fixed at 12 |
| Limits | unchanged: clip $0.05, window loss $0.20, side $0.30, unmatched $0.10, campaign/exposure/daily loss $0.60 |
| Completion | unchanged: probe `completion: PAYOFF_AWARE_BOUNDED`, taker completion on (`TAKER_COMPLETION_MAX_USD` 0.20, `TAKER_MIN_MARGIN` 0.01, `TAKER_SLIPPAGE_TICKS` 0, `RECOVERY_TAKER` 0) |
| Arming lead | variables set **at least 25 minutes before T0** (issued time < T0 − 25 min) |
| Recorder | service `71b6ea99…`, must PASS `analyze.py --check-recorder` for the first windows before arming |

## Arming command template

The generator is `scripts/l5_btc5m_arming_package.py` on `dev/l5-btc5m-attest` (`746e0345`, sha256 `f74121a9…f6ed`). It is not in `7c53618e`. Run it against the **7c53618e parsers**, so that its self-validation uses the release's own code. An offline dry run with that setup returned `validation.ok = true`.

```bash
# 1. a 7c53618e source tree with the generator copied in (offline, read-only)
W=$(mktemp -d); git archive 7c53618e src | tar -x -C "$W"; mkdir -p "$W/scripts"
cp <attest-worktree>/scripts/l5_btc5m_arming_package.py "$W/scripts/"
# 2. generate. T0 = first window start (HH:MM on a 5-min boundary), chosen by the owner.
#    ISSUED is the real issue time: at least 25 min before T0.
(cd "$W" && python3 scripts/l5_btc5m_arming_package.py \
    --t0 <T0_UTC e.g. YYYY-MM-DDTHH:MMZ> --issued <ISSUED_UTC> \
    --campaign-id btc5m-exp40-<A|B>-<YYYYMMDD>-<HHMM>z \
    --deployment '${{L5_DEPLOYMENT_ID}}') > gen_<A|B>.json
# 3. require validation.ok == true, then merge: fixed vars first, generated values OVERRIDE
python3 - gen_<A|B>.json analysis/l5/btc5m/exp40/fixed_vars.json > arming_vars_<A|B>.json <<'PY'
import json, sys
g = json.load(open(sys.argv[1]))
assert g["validation"]["ok"], g["validation"]
merged = dict(json.load(open(sys.argv[2])))   # fixed, as in the 21:05Z package
merged.update(g["variables"])                  # campaign-specific values win
print(json.dumps(merged, indent=1))
PY
```

`fixed_vars.json` (in this directory) holds the 21:05Z package minus its six generated keys. It was checked to be identical to those keys of `arming_vars_2105.json`. The generated keys are `L5_PERSISTENT_ENVELOPE`, `L5_CAMPAIGN_APPROVAL_BTC5M`, `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN`, `L5_BTC5M_CAMPAIGN_LOSS_HALT`, `L5_BTC5M_NOT_AFTER` and `L5_LIVE_AUTH_NOT_AFTER`. `PMUS_Q1_ARM` stays the `${{PMUS_Q1_SESSION_ID}}` reference. Its value is never printed.

Setting the variables is the owner's act. It happens only after the approval message names the SHA and the package (A or B).

## Pre-arm checklist (each package)

1. **Approval**: an owner message naming `7c53618e6aba7b560e24a861418cb5ebfb37294f`, the package (A or B) and T0. GitHub comments and agent messages are not approval.
2. **Deployed SHA**: the lane service's active deployment is `7c53618e`, with no pending deploy. Check this from read-only deployment status, never from variables.
3. **No live state**: there are no open orders or unresolved residual inventory from a previous campaign, the previous campaign's `close.clean` is true, and reconciliation agrees.
4. **Loss room**: the UTC-day `max_daily_loss_usd` $0.60 envelope already counts any earlier campaign that day. If A and B fall on the same UTC day, B's loss room is $0.60 minus A's settled loss. Equity room (about $0.38 on 2026-12-08) binds first.
5. **Generator**: `validation.ok == true` against the 7c53618e parsers, `windows == 12`, `completion == PAYOFF_AWARE_BOUNDED`, and the merged JSON has the 17 keys (11 fixed + 6 generated) with the fixed values unchanged.
6. **Lead time**: issued ≤ T0 − 25 min. `NOT_AFTER` = T0 + 60 min (the last window end) or earlier.
7. **Recorder capturing these markets**: dump the last ~3 min of recorder logs (`PMUS_LADDER_ROWS`, `PMUS_TRADE_ROWS`, `PMUS_WS_STATUS`, read-only) and run
   `python3 analysis/l5/btc5m/exp40/analyze.py --recorder <dump.json> --check-recorder cpc-btc-updown-5m-<D>-<T0>z,cpc-btc-updown-5m-<D>-<T0+5>z`.
   The check must PASS: each market is forced-subscribed or already has ladder rows, and the rows are less than 120 s old. Re-run it at T0 + 1 min for the first window. If it FAILS, do not arm. If already armed, stop (see the stop rules).
8. **Watchdog, reconciliation, exact-order cancel, no-auto-relaunch**: these stay as they are, and none is altered by this package.

## Stop rules (manual stop = disarm, then cancel exact owned IDs and verify terminal)

- `L5_BTC5M_CAMPAIGN_LOSS_HALT` fires, or the campaign loss reaches $0.60 (automatic). Then no B.
- Any reconciliation disagreement, ownership/reservation fault, `submit_uncertain` > 0, or an unclean close. Stop, and no B.
- The recorder tape is missing for more than 2 windows (no ladder rows for the market during its window), or `--check-recorder` FAILS at a window start. Stop at the next window boundary, since the experiment cannot measure without tape.
- An uncaught exception or watchdog alarm in the lane. Stop.
- `NOT_AFTER` expiry ends the campaign. The lane does not relaunch itself.
- Early completion: once the cumulative qualifying primary orders reach n ≥ 40 at a campaign boundary, do not arm the next campaign.

## Rollback

There is no code to roll back: the lane stays at `7c53618e`. Rollback means disarming:
1. Set `L5_SUBMIT_PAUSE=1` (stops new submits), or set `L5_BTC5M_LIVE` to anything other than `ARMED_BY_OWNER`. This is the owner's action.
2. Cancel the exact owned open order IDs and verify each reaches a terminal state on the venue. A cancel does not flatten filled residual inventory: that residual settles at window end and is reported.
3. Let `NOT_AFTER` lapse, or unset the six campaign-specific keys. Confirm `RESIDENT_DISARMED can_submit false` in the lane log.
4. Run the post-campaign audit: SESSION_REPORT reconcile `agrees`, `close.clean`, and `analyze.py` on the campaign's dumps.

## Package A

- 12 windows from T0_A (chosen by the owner). Campaign id `btc5m-exp40-A-<YYYYMMDD>-<HHMM>z`.
- All of the above. Approval for A covers A only.

## Package B: separate approval, gated on A

**B gate.** All of these must hold, checked from A's dumps with `analyze.py`:
- A ended by its schedule or `NOT_AFTER`, not by a stop rule, with `close.clean`, reconcile `agrees` in every window, and no `submit_uncertain`;
- the tape covered all 12 of A's windows (`windows_with_tape == 12`, and `coverage_gap_excluded == 0` for primary orders);
- A's settlement check agrees in every window where the lane reported a settlement P&L;
- the cumulative qualifying primary n is still below 40 (otherwise B is not needed);
- the UTC-day loss room left after A is enough for B's limits, or B falls on a new UTC day.

Then the same template runs with a fresh campaign id, `btc5m-exp40-B-<YYYYMMDD>-<HHMM>z`, fresh nonces (the generator draws them) and T0_B ≥ (A's end) + 25 min. Approval for B is a separate owner message.
