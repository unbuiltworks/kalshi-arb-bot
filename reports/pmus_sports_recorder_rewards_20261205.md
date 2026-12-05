# Sports: recorder expansion and reward economics (2026-12-05)

**Status:** the recorder change is prepared and tested. **Nothing on Railway was changed.** No service, variable or deployment was touched. No money-capable service was touched, and no live trading is proposed.

## Decision needed before applying the recorder expansion

The expansion is authorized subject to cost and BTC preservation. Two of those conditions need the owner's call, and the deploy path needs one permission.

1. **BTC tape retention falls.**
   - The raw tape has a fixed 12 GiB budget, enforced by hourly deletion. It currently holds about 63 h of BTC.
   - Sports adds about +0.3–0.7 GB/h. That is an upper bound scaled from the September full-slate run; tennis and table tennis are thinner.
   - Retention would therefore fall to about **14–26 h**. Live BTC coverage itself is unchanged.
   - Raising the budget to 20 GiB (`PMUS_WS_RAW_MAX_BYTES=21474836480`) gives about 24–43 h, and the volume goes to about 41/50 GB.
   - Keeping 63 h at the full rate would need about 44 GB of tape. That does not fit.
2. **Cost:** roughly **+$10–40/month**, mostly memory (page cache). It is uncertain whether Railway bills page cache. CPU goes up by 0.02–0.1 vCPU.
3. **Deploy path.**
   - The recorder service builds from `claude/l5-shadow-mode-deployment-epkz1i` (deployed commit `5acdc18e0`), and a push there auto-deploys.
   - This session may only push to `claude/l5-dynamic-inventory-payoff-bh8snk`. Pushing that branch needs explicit permission.
   - Re-pointing the service at the research branch is not an option. The research branch's recorder is a different line of history and lacks the book, ladder and trade exports.

**Options**

- **(a) Approve as proposed.** Push the patch to the recorder branch, then set:
  - `PMUS_WS_ADDON_LEAGUES=atp,wta,atpdb,wtadb,atpcq,itfme,itfwo,utr,setkameua,setkamecz,setkamemd,setkawoua,wtt`
  - `PMUS_WS_ADDON_MAX=64`

  BTC retention drops to about 14–26 h.
- **(b)** Same as (a), plus the 20 GiB budget. Retention is about 24–43 h, and the volume goes to about 41/50 GB.
- **(c)** Same as (a) or (b), but tennis only (`atp,wta,…,utr`). This is roughly half the tape. It loses table tennis, which is where the props are.
- **(d) Defer.**

**Rollback:** unset `PMUS_WS_ADDON_LEAGUES`, which turns the add-on off. Or roll back to deployment `ce53d90d`.

## What the change does

The patch is in `reports/evidence/sports_recorder_addon_20261205/recorder_addon_on_5acdc18e0.patch`, made against the deployed commit.

**Today:**
- All BTC coverage comes from clock-based slug forcing.
- The `PMUS_WS_SERIES` discovery path is broken:
  - the venue lists a series' events oldest first, so the 40-page cap ends in early November;
  - the result is `discovery.universe = 0`;
  - about 50 gateway GETs per cycle are wasted;
  - inferred from the request count: an approximately 20 s window with no socket between 45 s sessions.

**The add-on is off unless `PMUS_WS_ADDON_LEAGUES` is set.** When it is set:
- it records only markets on those leagues' live events that have an **active liquidity programme**;
- the cap is `PMUS_WS_ADDON_MAX`, moneylines first;
- gateway reads are cached for 300 s and paced at ≤ 2/s.

**Also changed:** `closed=false` on the series query. This changes existing behaviour. The series path's universe goes from 0 to the 1 open window, the slot count is unchanged, and about 40 GETs per cycle go away. It should remove the BTC socket gap, but that is unmeasured until deployed.

**Limits and interference:**
- **API limits.** No WebSocket subscription limit is documented. 160 markets on one connection ran without errors in September. REST is capped at 25 requests/s per IP. The recorder's REST load **falls** from about 0.77 to about 0.2 GET/s. The money services show no 429 responses.
- **Interference.**
  - The recorder sends only subscribe, unsubscribe and heartbeat frames (`guard_outbound`).
  - It has none of the arming variables.
  - It holds a PMUS API key, but places no signed requests.
  - Neither `l5-pmus-live` nor the spring probe (two-sided mode) reads its status. If the spring probe is ever switched back to the evidence-watch mode, sports rows would appear in `spring_watch`.

**Live dry run, 17:45Z:** 26 events → 52 eligible markets:
- 18 tennis moneylines;
- 8 table-tennis moneylines;
- 26 table-tennis set or total props.

That took 9 GETs in 5.1 s. Together with the 2 BTC windows that is 54 markets, under the 160 cap.

**Tests, on the deployed commit:**
- Recorder suites: **101 passed with the patch and 83 without**. The difference is the 18 new tests, re-run independently.
- The sub-agent's wider run gave the same 8 failures and 14 errors with and without the patch. Those are pre-existing.

## Reward and accumulation economics (existing evidence; no new trading)

| Question | Answer |
|---|---|
| **Qualification vs quote size** | Score = DF^(ticks from best) × size. The book is walked from the best price to the programme's target size. There is no per-trader minimum, so 1 contract at the touch qualifies, but our share is about 1/6,565 of the median ATP touch. In practice the limit is our **$1 one-sided imbalance cap**, not the venue's rules. The programme targets (19,000 ATP/WTA; 500 UTR) make UTR the only programme where a small quote can hold a non-trivial share. |
| **Paid vs modeled** | **$25.10 paid** in total ($18.06 bot-era), and **nothing since 26 Nov**. The calibrated model for 22–30 Nov predicted R1 $0.075 and RC $0.33. The uncalibrated model predicted $8.16 / $56.64. On 146 of 177 eligible markets the model said $3.58 and the venue paid $0. The uncalibrated reward model should not be used for decisions. |
| **Maker accumulation** | Live markouts over 231 fills: −0.37 c at 30 s and −1.10 c at 300 s. Maker fills are adversely selected, the same pattern as the BTC residual. |
| **Whole-position floor** | R1+KP −$32.99 against random thinning −$33.38 (P = 0.45). The improvement comes from trading less, not from the floor. |
| **Continuous asymmetric acquisition** | Profit-funded extra buys while locked: 0 contracts at leg-EV funding. The fixed-fraction variant costs $0.40 of guarantee for no gain. |
| **Reward-adjusted settled profitability** | **Negative for every policy:** R1 −$40.37, RC −$45.32. Rewards actually paid ($25.10 lifetime) do not cover the replayed settled losses. |

## Actionable improvements

1. **Run `_payoff_whole_guard` on each fill**, not only on the 15 s pass. This closes about 32 floor-at-risk steps in Phase 4. It reduces losses only; it does not add profit. It is a code change in the sports lane and is not yet implemented here.
2. **Carry the BTC no-averaging-down rule over to sports accumulation.** BTC shows a buy below our last same-side fill is worth −3.5 c/contract (`reports/l5_btc5m_residual_paths_20261205.md`). The sports markouts show the same adverse selection. It should be tested on the sports settled replay before any use.
3. **Record the tape (above).** It allows:
   - full-depth target-size and max-spread qualification for tennis and table tennis;
   - queue-position maker fills from trade prints, instead of the pessimistic trade-through bound;
   - the first table-tennis settled replay;
   - an ITF reward calibration.

   Without the tape, the reward-share questions cannot be answered beyond the bounds above.

Until reward-adjusted settled replay is positive on recorded data, sports stays research-only.
