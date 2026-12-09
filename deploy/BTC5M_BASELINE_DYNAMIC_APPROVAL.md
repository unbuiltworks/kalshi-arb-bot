# BTC5m baseline-only campaign, dynamic sizing ON: approval package

Nothing here is applied. Every step needs the owner's explicit approval, in their own words, for the exact SHAs below.

## Release
- **Lane:** `7f56c1deef9dda23477d47be75303830a09ea94b` on `dev/l5-btc5m-integrated`. It contains:
  - 7c066b19: bidirectional dynamic sizing, the recorder gate client, the exact window budget, and selective taker (built, off);
  - 4a420fe1: pending settlement fails closed on an unreadable ledger;
  - 6b36a730: the lane refuses whenever the recorder reports a market not fresh;
  - 7f56c1de: the package's `--maker-only` and `--recorder-url` options.
- **Recorder:** `8b9ce170f88adab11fb66e4c6638c866b981481d` on `dev/l5-recorder-freshness-endpoint`. It is built on e3e31a5b, the already-approved recorder change; that approval's precondition `PMUS_WS_MAX_MARKETS >= 64` still applies. It adds the real-time `/freshness` endpoint and is off unless `PMUS_WS_FRESHNESS_HTTP=ON`.

## Acceptance criteria
| Requirement | Evidence |
|---|---|
| Previous campaign | All 12 windows are venue-settled (`MARKET_STATE_EXPIRED`) and booked once. Settled net −0.1217: BASELINE −0.0120, ACCUMULATION −0.1097. Fees 0. Account exposure 0. Per-market redemption cash and rewards are UNREADABLE. |
| Dynamic sizing | Offline executor at 0.2566 room, fixed clip 0.17: robust edge 0.34 (larger), thin edge 0.11 (smaller), zero with no edge. Re-quotes after partial or full fills, never overcommits, exact parity with the flag off. 53 tests. |
| Recorder | Per-market in-memory freshness computed at request time. Fails closed on disconnect, missing book, stale book (>120 s) or write failure. Optional bearer token, GET-only, private network. 17 tests (recorder suite 262 vs 245 at the base, no new failures). End-to-end test against the lane client. |
| Regression | Full suite on exactly 7f56c1de: 27 failed, 14 errors, 25,635 passed. The failure and error ids are identical to the current release 27407d98 (27 failed, 14 errors, 25,531 passed), so there are no new failures. |
| Campaign configuration | 12 windows: approval `max_windows`, `window_starts`, probe markets and `L5_LIVE_AUTH_MAX_WINDOWS` are all 12, with `L5_WINDOW_BUDGET_EXACT=ON`. The package validates against the release's own parsers. |
| Risk | Publisher heartbeat 17:36Z: lane equity-baseline room $0.2566 (drawdown $0.3434 of $0.60), day realized −$0.1217 of a $50 limit, halt latch CLEAR, operator halt off. Watchdog 17:37Z: cancel enabled, all three registries OK (BTC5m included), 0 open, 0 exempt, no emergency. |
| Economics | See below. |

## Configuration (maker-only)
Generate the package immediately before arming, so the issue time is fresh:
```
python scripts/l5_btc5m_arming_package.py --t0 <T0> --campaign-id btc5m-baseline-dyn-<date>-<hhmm>z \
  --deployment btc5m-c202612070300-3f22db --windows 12 --live-max-windows 12 \
  --campaign-loss-usd <fresh room, ≤0.2566> --maker-only \
  --recorder-url http://pmus-ws-evidence-recorder.railway.internal:8080/freshness
```
It emits:
- envelope with strategies `["STRADDLE"]` and **taker_allowed false**; aggregate and per-market exposure 0.60; daily loss = room;
- campaign loss cap = room, per-window cap $0.20;
- `L5_LIVE_AUTH_MAX_WINDOWS=12`, `L5_WINDOW_BUDGET_EXACT=ON`, `L5_BTC5M_DYNAMIC_SIZING=ON`, `L5_BTC5M_TAKER_COMPLETION=NO`;
- `L5_BTC5M_RECORDER_GATE=ON` with the URL above.

The following stay as they are: `L5_BTC5M_CAMPAIGN=ON`, `L5_BTC5M_RECOVERY_TAKER=0`, `PMUS_Q1_ARM` and `L5_BTC5M_WINWIN_DECIDE`. Set `L5_BTC5M_ACCUMULATION` to `OFF` (or delete it). Clear `L5_SUBMIT_PAUSE` only at arming.

The non-accumulation package is fixed at 12 windows. A 24-window baseline would need a code change and a fresh approval.

## Economics: why this should help, and how uncertain that is
- The losses came from **unmatched residual inventory**. ACCUMULATION matched +0.2352 and residual −0.3449. BASELINE's only loss was one unmatched leg (1455z, −0.0288).
- Turning accumulation off removes the arm that carried 92% of the campaign's residual loss.
- Dynamic sizing applied counterfactually to the baseline arm's actual fills: −0.0120 becomes +0.0403. Capital falls from $0.432 to $0.290, winners kept 4 / cut 1, losers avoided 1 / kept 4 / enlarged 1.
- This rests on **6 windows** and is weak evidence, not a proven edge. On held-out data, neither accumulation nor dynamic selection is profitable per contract, and the p_up edge over price is not shown positive out of sample. The campaign tests whether baseline plus sizing holds a non-negative settled net with residual losses contained; it is not expected to prove profitability.
- Rewards and rebates are not counted.

## Rollout order (each step needs approval)
1. **Recorder:** deploy 8b9ce170 with `PMUS_WS_FRESHNESS_HTTP=ON` (precondition `PMUS_WS_MAX_MARKETS >= 64`). Verify `/freshness` from the lane network shows the current BTC5m window `fresh: true`. Rollback: deployment f3ceecd3.
2. **Lane:** deploy 7f56c1de **disarmed** (`L5_SUBMIT_PAUSE=1` kept). Verify the boot, the effective config and `RECORDER_GATE` evaluation lines. Rollback: 27407d98.
3. **Arm:** at least 25 min before T0, with fresh room, a healthy watchdog and the scripted recorder check passing.

**Earliest feasible T0:** about 45 min after approval (recorder deploy and verify ~15 min, lane disarmed deploy and verify ~10 min, arming lead 25 min, overlapping), rounded up to a 5-minute boundary. The campaign then runs 12 windows (60 min).
