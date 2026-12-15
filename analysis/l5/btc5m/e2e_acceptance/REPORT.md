# BTC5m maker-hybrid: end-to-end acceptance (OFFLINE)

Branch `dev/l5-btc5m-e2e-acceptance`, built on these commits:

- 64a31756 (F1–F4 + pre-decision account read);
- a merge of `dev/l5-btc5m-completion-priority` f950652c3;
- this harness and one default-OFF fix.

This is a simulated venue: mechanism only, not venue evidence. Nothing here is realized P&L. Every payoff below
is MODELED settlement on simulated fills.

## 1. What was run

`tests/l5_btc5m_e2e_acceptance_harness.py` (driver and checks) and `tests/test_l5_btc5m_e2e_acceptance.py`
(24 runs).

Each scenario runs as ONE continuous 5-minute window, using:

- the production runner, controller, executor, maker-hybrid CYCLE step, MH fallback, F3 cycle taker and F4 recovery;
- the fix2 simulated venue, armed from the package generated with `--maker-hybrid --mh-fallback`;
- the go26/C101_1530 lane switches. Keys only, taken from `lv.min.json`: PRESEND_BOOK_REFRESH, OPEN_PAIR_OR_SKIP,
  OPEN_PAIR_PREVALIDATE, PRESEND_TOUCH_TOL_TICKS=1,2, MH_INIT_PAIR_PREVALIDATE, OPEN_SIBLING_RESYNC, F2
  STALE_REFUSAL_RECOMPUTE, F3 MAKER_CYCLE_TAKER_FALLBACK, F4 MH_INIT_PARTIAL_RECOVERY and PREDECISION_ACCOUNT_READ;
- MH params `CYCLE, ld_max_adds 1, pair_ceiling 0.96, completion_ceiling 0.98, rung_margins 0.04/0.06/0.12,
  ld_dynamic true`;
- size 0.50.

How the simulation behaves:

- Books are scripted per scenario. A resting maker bid fills when the scripted book trades through it, at its
  limit price.
- Scenarios (b) to (g) also script one-sided or partial fills.
- The venue reports a cancelled order NEW for one more read before it confirms the cancellation. This lets
  requirement 6 be checked on every step.

Arms:

- **OFF**: every new switch unset. This is 64a31756 behaviour: the parity tests below show identical sends, cancels
  and open orders against 64a31756 extracted with `git archive`.
- **ON (release arm)**: `L5_BTC5M_COMPLETION_BUDGET_PRIORITY=ON`, `L5_BTC5M_EXTEND_PROFIT_GUARD=ON`
  (RETAIN default 0), `L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM=ON`, and `L5_BTC5M_MH_OPEN_REF_BID=ON`.

How each requirement is judged (automatically, from the trace):

- **R1**: both opening legs are post-only and priced at each side's best bid minus 2 ticks, on the book the opening
  was priced on.
- **R2**: from the first one-sided or partial opening until it is balanced, a completion order is working on the
  light side on every step (2 steps of cancel/replace slack allowed). No light-side completion is refused for
  budget or claim. Any taker stays inside the fallback's own terms.
- **R3**: once balanced with matched inventory before the 285 s cutoff, new acquisition orders are placed.
- **R4**: after each completed pair, a new cycle is started.
- **R5**: fails if either happens while matched profit is locked:
  - a same-side extend is placed that cuts the worst-case floor below 0;
  - a completion is refused for budget or claim.
- **R6**:
  - no order's reservation hold ever falls below its unfilled notional while the venue still reports it open;
  - no completion is cap-refused while other orders rest.

Payoff = settlement value per outcome − all filled cost − fees. Maker fees are 0. A crossing fill is charged
0.11 × q × p × (1 − p).

## 2. Matrix

| scenario | arm | R1 | R2 | R3 | R4 | R5 | R6 | final UP / DOWN qty | payoff if UP / if DOWN (net of fees) |
|---|---|---|---|---|---|---|---|---|---|
| (a) quiet balanced open | OFF | FAIL | PASS | PASS | PASS | FAIL | PASS | 1.25/1.75 | -0.2157/0.2843 |
| (a) quiet balanced open | ON | PASS | PASS | PASS | PASS | PASS | PASS | 1.50/2.00 | -0.2100/0.2900 |
| (b) one-sided open fill | OFF | FAIL | PASS | PASS | PASS | N/A | PASS | 0.50/0.50 | 0.0200/0.0200 |
| (b) one-sided open fill | ON | PASS | PASS | PASS | PASS | N/A | PASS | 0.50/0.50 | 0.0300/0.0300 |
| (c) partial fill on one leg | OFF | FAIL | PASS | PASS | PASS | FAIL | PASS | 1.00/1.00 | 0.0450/0.0450 |
| (c) partial fill on one leg | ON | PASS | PASS | PASS | PASS | PASS | PASS | 0.50/0.50 | 0.0300/0.0300 |
| (d) one-way against the unfilled leg | OFF | FAIL | PASS | N/A | N/A | N/A | PASS | 0.75/0 | 0.3975/-0.3525 |
| (d) one-way against the unfilled leg | ON | PASS | PASS | N/A | N/A | N/A | PASS | 0.75/0 | 0.4050/-0.3450 |
| (e) reversal mid-window | OFF | FAIL | PASS | PASS | PASS | FAIL | PASS | 0.75/1.25 | -0.1725/0.3275 |
| (e) reversal mid-window | ON | PASS | PASS | PASS | PASS | PASS | PASS | 0.75/1.25 | -0.1625/0.3375 |
| (f) falling complementary prices | OFF | FAIL | PASS | PASS | PASS | FAIL | PASS | 1.62/1.62 | 0.0577/0.0577 |
| (f) falling complementary prices | ON | PASS | PASS | PASS | PASS | PASS | PASS | 2.00/2.00 | 0.0600/0.0600 |
| (g) late-window completion | OFF | FAIL | PASS | N/A | N/A | N/A | PASS | 0.75/0 | 0.3975/-0.3525 |
| (g) late-window completion | ON | PASS | PASS | N/A | N/A | N/A | PASS | 0.75/0 | 0.4050/-0.3450 |
| (h) 1425z cap reproduction | OFF | FAIL | PASS | PASS | PASS | FAIL | PASS | 1.00/0.50 | 0.2550/-0.2450 |
| (h) 1425z cap reproduction | ON | PASS | PASS | PASS | PASS | PASS | PASS | 1.00/1.00 | 0.0400/0.0400 |
| (i) touch moves during the gap, PDA off | OFF | PASS | N/A | N/A | N/A | N/A | PASS | 0/0 | 0/0 |
| (i) touch moves during the gap, PDA off | ON | PASS | N/A | N/A | N/A | N/A | PASS | 0/0 | 0/0 |
| (i) touch moves during the gap, PDA on | OFF | FAIL | PASS | N/A | N/A | N/A | PASS | 0/0.50 | -0.2600/0.2400 |
| (i) touch moves during the gap, PDA on | ON | PASS | PASS | N/A | N/A | N/A | PASS | 0/0.50 | -0.2550/0.2450 |
| (i) book already moved at the pre-send read, PDA off | OFF | PASS | N/A | N/A | N/A | N/A | PASS | 0/0 | 0/0 |
| (i) book already moved at the pre-send read, PDA off | ON | PASS | N/A | N/A | N/A | N/A | PASS | 0/0 | 0/0 |
| (i) book already moved at the pre-send read, PDA on | OFF | PASS | N/A | N/A | N/A | N/A | PASS | 0/0 | 0/0 |
| (i) book already moved at the pre-send read, PDA on | ON | PASS | N/A | N/A | N/A | N/A | PASS | 0/0 | 0/0 |

N/A means the scripted path never produced the state the requirement is about. For example, (d) and (g) never
complete a pair, because the light side runs away above the 0.96 all-in ceiling. Full per-action traces (side,
price, qty, post-only, class, worst before and after, outcome or refusal reason), cancels, pre-send aborts and
verdict evidence are in `TRACES.md`. They are generated by `render_traces.py` from the test's `L5_E2E_OUT` JSON.

## 3. Requirements NOT met by 64a31756 as-is (OFF arm)

### R1: initial acquisition at best bid − 2 (FAIL)

The MH_OPEN reference is the side's MID, and the best bid only when the spread is one tick
(`MH.opening_prices`, `ref = bid if one_tick else mid`). On a 0.49/0.51 book both legs go to 0.48, which is
bid − 1. No existing parameter selects the bid, so a fix was added (§4).

The (i) rows pass R1 even on OFF. There the opening that was actually sent came from the F2 recompute, priced on
the fresh 0.57/0.58 book. That spread is one tick, where mid and bid references agree.

### R5: profit protection (FAIL on a, c, e, f, h)

Two failures, both in the OFF arm:

- **Same-side extends cut the floor while matched profit is locked.** Ladder-down EXTENDs and, under OFF, adds on
  the heavy side are placed with locked matched profit and take the worst case below 0:
  - (a) t=70 s, UP 0.48: worst −0.235 → −0.355;
  - (f) t=55 s, DOWN 0.33: −0.175 → −0.34;
  - (c) t=80 s, DOWN 0.45: −0.11 → −0.335.
- **Completions are starved.** In (h) the 1425z cap model reproduces the live failure exactly. The first DOWN
  completion (0.45) is refused `SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP`. Every later step's
  same-price rebuild is then refused `AUTHORIZATION:AUTHORIZATION_ALREADY_USED` (36 times), followed by further
  cap refusals at 0.44/0.43/0.42. The window ends 1.00 UP / 0.50 DOWN, with payoff −0.245 if DOWN.

The 1425z cap model works as follows:

- The binding cap is the campaign loss room: 2.00 minus the 1420z GROSS_LOSSES of 0.3815, which is 1.6185,
  against 1.57 committed. That leaves $0.0485.
- It is modeled as `cap = filled cost at the first post-pair imbalance + 0.0485`, so the same inequality binds.
  The absolute level is smaller (0.79) because the sim window is smaller.

### R2, R3, R4, R6

- **R2: met.** The light side always has a working completion: the kept opening leg, MH rungs, or the fallback's
  managed leg. Coverage was 0 uncovered steps in every scenario.
- **R3 and R4: met mechanically.** CYCLE initiation follows every completed pair. See §6 for the pair-cost
  economics.
- **R6: met for release-after-confirmation** (no early release in any run). The "unneeded resting order blocks a
  completion" case did not arise on these paths: in every cap refusal no other order was resting, as at 1425z
  live.

## 4. Fix added (default OFF, exact `ON`)

`L5_BTC5M_MH_OPEN_REF_BID` (src/l5_btc5m_maker_hybrid.py):

- **ON**: the opening rests `open_ticks_below` (2) under each side's BEST BID on every spread.
- **Unchanged under ON**: the band, open_by, never-at-the-ask, the pair-ceiling shading and every risk check. The
  STEP plan's `opening.reference` reads `BEST_BID`.
- **OFF**: the `config()` dict is byte-identical (the key is added only when ON). `opening()` dispatches through
  `opening_prices_for`, which calls the release's `opening_prices`. That function's code is untouched: its
  bytecode is checked against the base in `test_off_mode_parity_with_the_base_commit_on_randomized_states`. The
  ON rule is a separate function, `opening_prices_bid`.
- Tests: `tests/test_l5_btc5m_mh_open_ref_bid.py` (10 tests).
  - Exact-ON switch handling.
  - Config identity.
  - Opening at bid − 2 on 1-, 2-, 3- and 4-tick books, and on the 1405z decision book.
  - OFF unchanged on 3000 random books.
  - ON never above OFF, and the pair stays ≤ 0.96.
  - All-off and non-enabling (`on`, `YES`, `1`) **parity against base 64a31756**: identical sends, cancels and
    per-step open-order sets on the seven maker-hybrid sim scenarios. This uses the completion-priority parity
    driver and its `git archive` base run.

Packaging fix (no behaviour): `deploy/l5_btc5m_live/Dockerfile` now copies `src/l5_btc5m_completion_priority.py`.
The executor imports it lazily, and the image would otherwise fail on import. This was caught on 2e575b4a by
`test_l5_btc5m_dockerfile_import_closure` and `test_l5_btc5m_image_deps`, which now pass. The OPEN_REF_BID fix adds
no module.

No other code change was made. The three completion-priority switches are used as merged from f950652c3.

## 5. Opening recovery (R2): what covers it

- **F4 (`MH_INIT_PARTIAL_RECOVERY`) does not cover the OPENING.** It handles only an MH_INIT (cycle-initiating)
  pair whose SEND outcome is asymmetric (one leg refused, rejected or UNCERTAIN). It never fired in these runs:
  `mh_init_recovery` was empty everywhere, because no send was refused one-sided.
- **F3 (cycle taker) does not cover the OPENING either.** It reports `CT_REFUSED:OPENING_PHASE` on every opening
  step.
- **What does cover it is the existing maker-hybrid machinery:**
  - the opening light leg is kept by the MH fallback (`--mh-fallback`);
  - CYCLE completion rungs work the light side;
  - the bounded marketable fallback only crosses inside its approved terms. In every run it refused with
    `NO_CROSS:PAIR_ABOVE_CEILING_ALL_IN` or `NO_CROSS:LIGHT_ABOVE_CAP` (light ask above 0.96 − heavy average,
    fees included), so no taker was ever sent.
  - In the partial case (c), the opening remainder keeps resting and completes the balance at t=210 s.
- **So R2 is met without a new switch.** The opening fallback's ceiling is the 0.96 all-in pair ceiling. It is
  not a separate "initial acquisition allowance". The MH opening itself is priced by its own band and ticks rule
  and is only shaded if a pair would exceed 0.96. Under OPEN_REF_BID a pair costs 0.96 − spread, so it is never
  shaded.
- **Observation, not a failure:** one ladder-down EXTEND (0.25 at bid − 3) is placed on the heavy side during the
  opening imbalance (approved `ld_max_adds 1`). With no locked profit, the guard does not apply to it.

## 6. Economics observations (MODELED)

- **(f), owner illustration 49/51 → 49/35 → 49/25 → 49/20:** the ON arm completes 4 cycles at all-in
  0.94 / 0.98 / 0.98 / 0.98, not at the falling complement.
  - The CYCLE rung is `min(light best bid, 1 − avg − fee − margin)` and is re-priced every step, so it follows
    the light bid down and fills on the first trade-through, near the top of the move. The sim fills at the
    touch, which favours this.
  - Capturing 0.84 / 0.74 / 0.69 would need a patient completion (a resting deeper rung that is not re-priced
    up to the bid). That is a strategy change. It is not implemented and not claimed.
- **Pair costs at 0.98** come from the configured `completion_ceiling 0.98` relief on the top rung.
- **(a) ON ends with an abandoned cycle** (1.50 UP / 2.00 DOWN, −0.21 if UP). The CYCLE initiates a new pair late
  and one leg fills. The extend guard is not involved, since the residual came from an initiating pair.

## 7. Safety proof for COMPLETION_BUDGET_PRIORITY

`tests/test_l5_btc5m_completion_priority_property.py`: 8 seeds × 4000 random states, plus an OFF check.

Each state combines:

- partial fills (fractional quantities);
- taker fills charged 0.11 × q × p × (1 − p), and maker 0;
- 0–4 outstanding orders on both sides;
- a candidate that is a maker rung or a taker-fallback completion;
- prior-window losses consumed from the campaign room (0–1.90);
- the daily room (0.50–5.00);
- other pending windows' worst cases (0–0.60) and other markets' holds (0–1.20).

Admission is exactly the executor's: `priority_cap(classify(...))` then `held + notional ≤ cap`. For every
admitted order:

- total reserved ≤ $2.00 gross;
- this market's gross commitment ≤ the $2.00 per-market ceiling;
- the window's worst case, brute-forced over every outcome and every fill fraction (0, ½, 1) of every outstanding
  order and the candidate, satisfies `other holds + loss ≤ loss-derived cap` (min of daily room, campaign room
  after prior losses, and campaign room minus pending windows);
- a lifted completion never lowers the floor;
- an ADD's cap is never above base.

**No counterexample for the switch.** One pre-existing base property surfaced. `RESV.reserve` charges
`price × qty` only, so a taker candidate's fee (≤ 0.11 × q × p × (1 − p), ≤ $0.014 per 0.5 share) is outside the
gross reservation in the base, un-lifted path. This is identical with the switch OFF, is not introduced here and
is not changed. The lifted path includes fees in its loss test.

## 8. Tests

Targeted run, with `--basetemp` under the session scratchpad. All passed:

- `test_l5_btc5m_e2e_acceptance` (24)
- `test_l5_btc5m_mh_open_ref_bid` (10)
- `test_l5_btc5m_completion_priority_property` (9)
- `test_l5_btc5m_completion_priority` (and `_parity`)
- `maker_hybrid`, `mh_init_recovery`, `maker_hybrid_cycle_taker`, `predecision_account_read`, `shared_reservation`
  and `hold_release`
- `dockerfile_import_closure` and `image_deps`

The full suite is run by the coordinator, compared against base `sr2/base.txt`.
