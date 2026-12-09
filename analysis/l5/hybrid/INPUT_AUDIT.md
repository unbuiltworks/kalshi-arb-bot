# L5 hybrid shadow — input audit (RC2)

Scope: every input `src/l5_hybrid_shadow.evaluate()` consumes, reached only
through `HS.evaluate_market()` (the one input path for the live hook
`Engine._hybrid_shadow` and the tape replay). Line numbers are
`src/pmus_sports_two_sided.py` on the RC2 branch unless another file is named.

Typing rule (enforced in `evaluate_market`, recorded per evaluation in
`rec["inputs"]`): **present** / **missing** (None + reason) / **zero** (a
legitimate 0). A missing value is never coerced to 0. A missing market-data
input (bbo, fresh bbo, depth) rejects every alternative except HOLD as
`missing_input:<name>` and the record says `hold_kind="missing_input"`
(not economic). A missing size/cap rejects the entry alternatives only
(`missing_input:base_qty` / `missing_input:<cap>`). Skipped alternatives
are listed in `not_considered` with a reason; when HOLD is chosen,
`hold_why` names a rejection or `score_not_higher` for every other
alternative (asserted in `evaluate`).

Production evidence: this session is offline (no Railway/log access). The
"populated in production?" column uses the coordinator's live-shadow report
for deployment a372f385c / e3b67654 (00:59–01:12Z: `executable_depth`
always null, reward context null, only selected markets evaluated) and the
code paths below. Rows marked *code* are inferred from code, not from logs.

| Input | Production source (file:line) | Value at the hook | Populated in prod? | Type when absent |
|---|---|---|---|---|
| YES bid / ask (price) | `Venue.bbo` 5033 (WS `fresh_bbo`, `src/pmus_two_sided_ws.py:231`, else REST `/bbo`); read by `step_market` 20687; recovery passes its own bbo (7080); fill path uses the engine's last read (cached with its time in `_hs_bbo_t`) | `{"bid","ask"}` Decimals | yes (step path every loop) — logs show bid/ask present | missing `no_bbo` → all non-HOLD `missing_input:bbo` |
| bbo age / freshness | hook: 0 on the step/decision path (read this step); `monotonic - cached_at` on the fill path | seconds | yes (computed in memory) — *code* | age > `PMUS_L5_HYBRID_MAX_BBO_AGE_S` (30) → `missing_input:fresh_bbo`; replay has no age → typed missing `source_has_no_timestamp` (informational only) |
| Executable depth per side (top-of-book qty) | RC2: `TwoSidedWs` keeps first-level qty from level lists (`_top_qty`, `pmus_two_sided_ws.py:334`, `fresh_depth` 265); fallback `Venue.top_depth` cache `_depth` 5048-5072 (<60 s old); hook `_hybrid_depth` 20171 | `{"bid_qty","ask_qty","source"}` | **a372f385c: NO** — `_depth` is filled only when `depth_block` runs before an opening (`MIN_TOUCH_QTY>0`), and with the lock on nothing opens, so `executable_depth` was always null (live evidence). RC2 socket source: *code* — populated when WS frames carry `bids`/`offers` lists (the tape recorder's `book_levels` already relies on the same shape) | missing `no_depth_source` → `missing_input:depth`; a venue qty of 0 is a legitimate zero |
| Order size (base qty) | `rn1_pregame_qty` 3968 / `rn1_live_qty` 3972 by `RN1_PHASE` (6434); `_hybrid_sizing` 20224 | Decimal | yes — *code* (module constants) | missing → `missing_input:base_qty` (entries) |
| Caps: order clip | `rn1_max_clip` 3976 | qty | yes — *code* | — |
| Caps: per-market spend | `RN1.PER_MARKET_USD` (`src/pmus_rn1_replica.py:78`) − mk cost − resting notional | USD room | yes — *code* | unreadable book → `book_caps` room None → `missing_input:book_caps` |
| Caps: per-market / campaign unpaired | `RN1.RESIDUAL_CAP_USD` (rn1_replica:77), `RN1.TOTAL_UNMATCHED_USD` (:178), `RN1.unmatched_usd` (:708) | USD room | yes — *code* | as above |
| Caps: campaign loss capacity | `Engine.risk_report` 10791 (`campaign_loss_capacity_usd`), only when `PILOT_LOSS_USD>0` | USD room | *code*; omitted when the stop is off | None → `missing_input:campaign_loss_capacity` |
| Caps: account capacity | cached `Engine._acct_risk` written by `account_risk` 8764 (no fetch from the hook); only when `ACCOUNT_RISK_ON` | USD room | *code*: present after the loop's first account-risk read | None → `missing_input:account_capacity` |
| Pair cap | `pair_cap(slug)` 102 | Decimal | yes | — |
| Inventory per side | `Book.m` 4766 `mk["pos"]`, updated by `_record_fill` 7200 | Decimal strings | yes (logs show pos) | 0 = legitimate zero |
| Average cost per side | `mk["cost"]/mk["pos"]` | Decimal | yes when held | missing `no_position` when pos 0 (not 0) |
| Outstanding / resting own orders | `mk["orders"]` (open, qty−filled, side, px, action) | pending list | yes | none open = legitimate zero |
| Fees | `PMUS_L5_HYBRID_THETA` 0.0695 (taker, banker's rounding via `src/pmus_fees`); maker 0 | Decimal | yes (config) | — |
| Rewards | `mk["reward"]` set by reward discovery 6472; `rewards_on` 4232; hook `_hybrid_reward_state` 20189 | `programme` / `no_programme` / `rewards_off` / `missing_input:reward` | a372f385c logged `reward: null` for both "no programme" and "not discovered"; RC2 distinguishes them | `missing_input:reward` when discovery never ran (rewards stay 0 in EV unless verified) |
| Game state | `RN1_PHASE` 6434 + `is_late(v.states[slug])` 4554 | `(phase, late)` | yes when the market has been stepped | typed missing when phase unknown (informational) |
| Market status | memory: `mk["done"]`, book `safety_latch` | `open` / `done` / `latched` | yes — *code* | non-open → every non-HOLD rejected `risk:market_<status>` |
| Learned adverse selection | `mk["markouts"]` (`_markout_open` 7266) via `HS.learned_adverse` | per-contract | when ≥ `PMUS_L5_HYBRID_MARKOUT_MIN_N` decided fills | else the configured allowance (labelled `adverse_source`) |
| Fair / prob YES | mid of the YES bbo (no model fair input) | Decimal | as bbo | missing with bbo → `missing_input:fair` |
| Watched candidates | `_rot_watch` (22152) + `_rank_watch`; `_hybrid_shadow_watched` called once per service pass (23698) | flat pseudo-market, socket bbo/depth only | a372f385c: not evaluated (live evidence); RC2: evaluated, debounced | no socket bbo → `missing_input:bbo` |

Network: the hook reads memory only (no `gget`/`bbo`/`top_depth`/`status`);
`tests/test_l5_hybrid_shadow_e2e.py::test_hook_makes_no_network_io` patches
socket/httpx and the venue's read methods to raise.

## RC3 (live evidence 2026-12-07 02:55-03:14Z, 120 records)

- Watched candidates: `_rank_watch` / `_rot_watch` are only written inside a
  selection pass; with every slot claimed (max_markets=1, free=0) `select()`
  returns before scoring, so they stayed empty (heartbeat
  `slot_rotate.watched: []`). The watched shadow now falls back to the reward
  discovery caches (reward-led `Discovery.prog`, then `Engine._prog`),
  bounded by `PMUS_RN1_RANK_WATCH_MAX`, skipping done/excluded/late markets.
  bbo/depth come from socket memory only; an unsubscribed market is evaluated
  with `missing_why.bbo = ws:not_subscribed`. `context.watch_source` names the list.
- Reward: `mk["reward"]` is only written when a paying period is applied, so a
  missing key never meant "not discovered" (discovery logged queried=1
  rewarded=1). States now: programme / programme_discovered_not_applied /
  no_programme:not_paying_now / no_programme /
  missing_input:reward:not_discovered / rewards_off, from memory.
- Latency: the hook walked the whole book per record (`risk_report`, campaign
  unpaired) and took the socket lock for depth. Whole-book caps are cached
  (`PMUS_L5_HYBRID_RISK_TTL_S`, 2 s, dropped on a fill, logged with `age_s`);
  depth uses a lock-free `TwoSidedWs.depth_probe`. Records carry eval_ms,
  eval_cpu_ms, eval_inputs_ms, eval_engine_ms.
- Missing inputs carry `missing_why`: depth (`ws:no_depth_seen`,
  `ws:stale_other_connection`, `ws:stale_disconnected`, `ws:empty_levels`,
  `ws:one_side_empty`), account_capacity (`account_risk_not_evaluated_yet`,
  `account_risk:<reason>`). A quiet book on the still-open socket is current.
