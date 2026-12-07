# L5 BTC5m hybrid shadow — input audit

Scope: every input the shared hybrid engine (`src/l5_hybrid_shadow.py`, ported
unchanged in its maths from `release/pmus-sports-hybrid-shadow-rc2` c2f19f1c8)
consumes when it is called from the BTC5m decision hook. The hook is in
`Btc5mExecutor.step` (`src/l5_btc5m_execution.py:4308`), immediately after
`C.decide` — the straddle controller's one decision point. `step` runs once per
runner pass (every book update, `src/l5_btc5m_runner.py:3181`); the fills the
step's poll found (`src/l5_btc5m_execution.py:4199`) make that same pass the
first decision after a fill, and the record's `cause` is then `fill`.
The adapter is `src/l5_btc5m_hybrid_shadow.py` (`evaluate_step`, line 221).

Flag: `L5_BTC5M_HYBRID_SHADOW` (`src/l5_btc5m_execution.py:310`). Unset = one
`os.environ.get`, no import, no report key, no log line (pinned by
`tests/test_l5_btc5m_hybrid_shadow_e2e.py::test_flag_unset_*`). Set = the
record goes in `report["hybrid_shadow"]` and the runner logs it as
`L5_BTC5M_HYBRID_SHADOW` (`src/l5_btc5m_runner.py:3192`). Nothing reads it back.

Typing rule (engine `evaluate_market`, `src/l5_hybrid_shadow.py:623`; recorded
per evaluation in `rec["inputs"]`): **present** / **missing** (None + reason) /
**zero** (a legitimate 0). A missing value is never coerced to 0. A missing
market-data input rejects every alternative but HOLD as
`missing_input:<name>` and the record says `hold_kind="missing_input"`. A missing
size or cap rejects the entry alternatives only (`missing_input:<cap>`).

All inputs are in memory at the hook. The hook makes no venue, socket or HTTP
call (`test_the_hook_makes_no_network_io` patches socket / urllib / httpx to
raise while stepping the real executor).

| Input | Supplied by (file:line) | Adapter mapping | present / missing / zero |
|---|---|---|---|
| UP bid / ask (price) | runner: verified authenticated quote `SAFE.verified_auth_quote` → `auth_priced_book` (`src/l5_btc5m_runner.py:3174-3180`) → `step_book` (`:618`); executor `step(book=...)` | `book["bid"/"ask"]` → engine YES bbo; DOWN derived as `1 - px` (`book_from_yes`) (`src/l5_btc5m_hybrid_shadow.py:236`) | missing when the auth quote did not verify (runner sets bid/ask None) → all non-HOLD `missing_input:bbo` |
| Book age | `aq["stream_age_s"]` via `auth_priced_book` (`src/l5_btc5m_runner.py:~668`) | `book["age_s"]` → `bbo_age_s` (`:240`); limit = controller's `Params.stale_book_s` (3 s) (`:251`) | missing → typed `source_has_no_timestamp`; older than 3 s → `missing_input:fresh_bbo` |
| Executable depth (top-of-book shares, both sides) | authenticated socket `book_depth()` (`src/l5_btc5m_runner.py:3168`) sized by `SAFE.depth_for_pricing`, carried as `bid_shares`/`ask_shares` by `step_book` (`:639`) | `depth={"bid_qty","ask_qty"}` (`:238`); DOWN depth = the opposite YES side's size | missing when the socket is unreadable / unverified → `missing_input:depth`; 0 is a legitimate zero |
| Reference price (fair) | `est = self.p_fn(...)`, `p_up` only when `est["ok"]` (`src/l5_btc5m_runner.py:3139-3140`); passed to `step(p_up=)` | `prob_yes` (`:261`); outside (0,1) treated as missing | missing → typed `no_reference_estimate`; engine falls back to the book mid (`context.fair_source="book_mid"`) |
| Reference age | `est["index_age_s"]` (`src/l5_btc5m_runner.py:3188`) | recorded in `inputs.reference_p_age_s` | informational |
| Time to close | `t_in_window_s = now - ws` (`src/l5_btc5m_runner.py:3184`); `Params.window_s` 300 (`src/l5_btc5m_controller.py:181`) | `time_to_close_s = window_s - t` (`:257`) | missing → `missing_input:time_to_close` (all non-HOLD); ≤ 0 → every non-HOLD rejected `risk:window_over` |
| Inventory per side (qty, cost incl. fees paid) | `Btc5mExecutor.inventory` from the ledger's own fills (`src/l5_btc5m_execution.py:2541-2556`; fees added at `:2555` under payoff sizing) — the SAME object `C.decide` received (`_inv_now`, `:4265`) | UP→YES, DOWN→NO `pos`/`cost` (`:232-234`) | 0 is a legitimate zero; avg cost typed missing `no_position` when qty 0 |
| Resting / pending own orders | `Btc5mExecutor._resting` (`src/l5_btc5m_execution.py:2703-2722`): every OPEN or UNCERTAIN order with qty left, including cancel-pending ones (they can still fill) | engine `orders` {side, px, qty, open, BUY} (`:241`) → every fill subset of them is a worst-case scenario | none = legitimate zero |
| Fill events (cause) | `report["fills"]` from this step's poll (`src/l5_btc5m_execution.py:4199`) | `cause=["fill"]` else `["book_update"]` (`:266`) | — |
| Base order size | controller `Params.clip_shares` if set, else `Params.clip_usd` / min(mid, 1-mid) on the `min_qty` grid (`src/l5_btc5m_controller.py:98-106`; adapter `_sizing` `:175-195`); engine size grid `qty_step=min_qty` | `sizing.base_qty` | missing (no bbo / clip 0) → entries `missing_input:base_qty` |
| Cap: exposure ceiling | `step(exposure_ceiling_usd=g["binding_exposure_usd"])` (`src/l5_btc5m_runner.py:3190`), else `Params.max_exposure_usd` | room = ceiling − filled cost − resting notional (`:203`) | — |
| Cap: unmatched | `Params.straddle_max_unmatched_usd` (`src/l5_btc5m_controller.py:270`), only when > 0 | room = cap − heavy-side unmatched cost (`:213`) | — |
| Cap: loss room | `step(loss_room_usd=g["loss_room_usd"])` (`src/l5_btc5m_runner.py:3189`) | `usd_loss` cap (`:216`) | missing (no account-risk read) → entries `missing_input:loss_room` |
| Taker fee coefficient (crypto) | (1) venue per-market `feeCoefficient` on the step book (`fee_coefficient`, `step_book` `src/l5_btc5m_runner.py:641`); (2) `L5_BTC5M_TAKER_FEE_COEF_FLOOR` (`src/l5_btc5m_execution.py` `taker_fee_coef_floor`, 0.095..0.25); (3) default **0.11** = the executor's own floor for filled crossing orders (`src/l5_btc5m_execution.py:2595`), matching the live market objects' 0.11 quoted 2026-12-03 (`:1467`); schedule Tier-1 is 0.095 (`src/pmus_fees.py:53-55`, controller `taker_fee_coef` `src/l5_btc5m_controller.py:191`) | `fee_theta` (`src/l5_btc5m_hybrid_shadow.py:81`): the HIGHER of (1) and (2), else 0.11; fee per fill = theta·q·p·(1−p), banker's rounding to the cent (`pmus_fees.taker_fee_order`, `src/pmus_fees.py:248`) | always present; source recorded in `inputs.fee_theta.source` |
| Maker fee / rebate | maker fee 0; account below maker Tier 1 → no rebate (`src/pmus_fees.py:53-58`) | engine: maker fills fee 0, rebate 0 | — |
| Rewards | none verified for BTC5m | `reward_state="none_verified"`, `reward_verified=False` → every reward term exactly 0 (`src/l5_hybrid_shadow.py:225`) | present (value none) |
| Adverse selection | no learned BTC5m markouts in executor memory | engine configured allowance `PMUS_L5_HYBRID_ADVERSE` 0.01/contract (`src/l5_hybrid_shadow.py:83`), charged to maker fills; `adverse_source` recorded | — |
| Maker fill probability | engine config `PMUS_L5_HYBRID_MAKER_FILL_P` 0.3 (`src/l5_hybrid_shadow.py:84`); each leg independent, every subset in the worst case | — | — |
| Market status | always `open` at the hook (window over is handled by time-to-close) | — | — |

Alternatives and BTC classes (`btc_alternatives`, every class always has rows
or a named not-applicable reason; `classify`, `src/l5_btc5m_hybrid_shadow.py`):

| BTC class | engine alternative(s) |
|---|---|
| MAKER_INITIATION_UP / _DOWN | ENTER_YES / ENTER_NO when flat |
| TAKER_INITIATION (shadow only) | TAKER_ENTER_YES / TAKER_ENTER_NO (engine opt-in `taker_entry`, same `compare_actions` TAKE path as TAKER_COMPLETE) |
| BOTH_SIDED_OPEN | OPEN_PAIR |
| SAME_SIDE_ACCUMULATION | ENTER_<side> when that side is already the heavier (or equal, non-flat) |
| MAKER_REPLENISHMENT | GROW_ASYMMETRIC; ENTER_<short side> when not locked |
| MAKER_COMPLETION / TAKER_COMPLETION | MAKER_COMPLETE / TAKER_COMPLETE |
| REDUCTION_SELL | SELL |
| HOLD | HOLD (with `hold_why` for every other alternative; asserted) |
| LOCK_AND_GROW | GROW_LOCKED; ENTER_<short side> when locked |

Engine changes for this lane (all default-off, sports records unchanged):
`taker_entry` (TAKER_ENTER_*), `qty_step` (0.01-share entry grid; default whole
contracts), `prob_yes`/`risk_block`/`extra_missing` pass-through in
`evaluate_market`. Payoff helpers (`pmus_l5_payoff` `_as_buy` …
`compare_actions`) and `pmus_fees.taker_fee_order` are ported verbatim and
additively; nothing that existed on the release branch changed.
