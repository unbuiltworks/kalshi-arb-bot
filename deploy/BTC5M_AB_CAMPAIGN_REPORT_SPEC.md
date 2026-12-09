# BTC5m BASELINE vs ACCUMULATION campaign report: pre-registered spec

Status: **pre-registered before any accumulation-campaign data exists**
(written 2026-12-09, against release candidate `b9c7c6e5` on
`dev/l5-btc5m-accumulation-campaign`). The tool that implements it is
`tools/btc5m_ab_campaign_report.py`. Nothing in this spec may be changed
after the first ACCUMULATION window has been logged without a dated
amendment note below that says what changed and why. Offline only: the
tool reads exported logs and files, calls no venue, and changes nothing.

## 1. Inputs

- Exported lane logs (any platform prefix before the tag is ignored):
  `L5_BTC5M_STEP`, `L5_BTC5M_SUBMIT_EVIDENCE`, `L5_BTC5M_SESSION_REPORT`,
  `L5_BTC5M_CLOSE`, and every line carrying `settlement.settled[]`
  (`L5_BTC5M_MIDWINDOW_SETTLEMENT`, `L5_BTC5M_PERSISTENT_WINDOW`,
  `L5_BTC5M_SETTLEMENT_RECOVERY`).
- Optional ledger export (`--ledger`): the executor ledger
  (`{"orders": {coid: row}}`) or a list of order rows. Used only for
  per-order `strategy`, `reason` and `mode`.
- Optional settlement export (`--settlement`): rows
  `{market, up_won | settlement_px, credited}`. Only this file can make a
  result **realized**.
- The campaign window list: `--first SLUG --count N`, or `--windows`.
  Arms follow the campaign document: index 0 BASELINE, then alternating
  (`ALTERNATE_BASELINE_FIRST`). `--baseline-only` labels every window
  BASELINE (used for pre-campaign logs).

## 2. Lifecycle labels (strict)

`submitted -> filled -> settled -> realized`. Per window:

- **submitted**: orders with a venue order id (STEP `placed`).
- **filled**: venue-confirmed fills (STEP `fills`, SESSION_REPORT order rows).
- **settled**: a venue settlement for the market was logged
  (`settlement_pnl`), with no unresolved order. Settled P&L is settlement
  arithmetic on booked fills, minus venue fees (only when the fee set is
  complete; otherwise net is null).
- **realized**: settled AND the settlement export says the redemption was
  credited. Without that export realized is null for every window.
- No reward or rebate is assumed or added anywhere. Mark-to-market,
  shadow and modeled figures are never reported as P&L.

## 3. Per window, per arm

1. Settled P&L, split into **matched** (`matched_qty * (1 - avg_up - avg_down)`)
   and **residual** (`residual_qty * (won - avg_residual_side)`), gross;
   fees separately; net = gross - fees. The outcome is the settlement
   export's, else inferred from `settlement_pnl + cost` equalling one side's
   quantity (ambiguous when matched; the split is then outcome-independent).
2. **Strategy attribution**: ACCUMULATE vs STRADDLE (and any other tag)
   kept separate, from the ledger per order, else SESSION_REPORT
   `by_strategy` quantities and cost, settled against the outcome.
3. **Accumulation adds** (strategy ACCUMULATE or reason ACCUMULATE_EXTEND):
   placed, filled, cancelled, refused (with reasons, from STEP
   `refused_detail` / `accumulation_eval` when logged), and
   decision-to-fill-detection latency (STEP utc of first fill minus STEP utc
   of placement; bounded below by the step cadence) plus submit-ack latency
   from evidence lines.
4. **Worst-case floor**: after every fill, `min(payoff_if_up, payoff_if_down)`
   over inventory net of fees. Reported: the lowest floor reached, the floor
   held at close, and whether Win-Win (floor > 0) was reached / held.
5. **Fees** (venue `venue_fees.total_usd`, with completeness).
6. **Maker/taker mix** per order (`sent_post_only`, ledger `mode`,
   evidence `post_only`). Must be all maker.
7. **Refusal / reject / exception counts**: STEP `refused` reasons,
   evidence outcomes (GUARD_REFUSED, VENUE_REJECTED, EXCEPTION, TIMEOUT),
   CONTROLLER_ERROR actions, halts.
8. **Log continuity**: `tools/check_btc5m_log_continuity.py` on the same
   lines. When no line carries `step_seq`/`seq` (evidence log off) the
   result is UNAVAILABLE, never OK.

## 4. Arm comparison (primary endpoint)

- **Endpoint**: settled net P&L per window (USD), ACCUMULATION minus
  BASELINE.
- **Pairing**: adjacent windows in schedule order, pair k = (window 2k
  BASELINE, window 2k+1 ACCUMULATION). A pair is used only if both windows
  are settled with complete fees. 24 windows give at most 12 pairs.
- **Statistics**: mean paired difference; 95% percentile bootstrap CI
  (10,000 resamples of pairs, seed 20261209); exact two-sided sign test
  (ties dropped).
- **Power caveat (stated in every report)**: 12 vs 12 windows has low
  power. Minimum detectable effect (two-sided alpha 0.05, power 0.80)
  `MDE = 2.80 * sd(diff) / sqrt(n_pairs)`; when fewer than 2 pairs exist the
  baseline adjacent-window difference sd is used. A difference inside the
  MDE is reported as "not distinguishable from noise"; no result of this
  campaign alone may promote accumulation.
- Secondary (descriptive only): ACCUMULATE-strategy settled net summed over
  ACCUMULATION windows; floor statistics; fill counts.

## 5. Fail-closed safety assertions

Each is PASS, FAIL or UNVERIFIED. The report verdict is PASS only when all
are PASS; exit status 0 PASS, 1 any FAIL, 2 otherwise.

1. `no_taker_order`: no order sent non-post-only / TAKER.
2. `no_cap_breach`: per window the lowest floor >= -window loss cap
   (default 0.20); cumulative settled net >= -campaign loss cap (default
   0.60); optional side-cost and unmatched-cost caps.
3. `no_non_accumulate_cancel_by_accumulation`: no non-ACCUMULATE order
   cancelled with an `ACCUM*` cancel reason, or cancelled in the same step
   that placed an ACCUMULATE order.
4. `no_accumulation_resting_final_45s`: no ACCUMULATE order open after a
   step at `t_in_window_s >= 255`, nor cancelled only at CLOSE.
5. `no_accumulate_in_baseline`: no ACCUMULATE order, `by_strategy`
   ACCUMULATE row, or evidence/STEP arm ACCUMULATION in a BASELINE window.

An order whose strategy cannot be established from the inputs makes the
assertions that depend on it UNVERIFIED, never PASS.

## 6. Known input gap at b9c7c6e5

The runner's STEP line does not currently include `accumulation_arm` or
`accumulation_eval` (the executor report has them; the runner's STEP dict
does not copy them), and submit-evidence lines carry the arm but not the
order's `reason`/`strategy`. Per-order ACCUMULATE attribution therefore
needs the ledger export (`--ledger`). The tool uses the arm from STEP or
evidence lines when present and the schedule otherwise, and flags any
disagreement.
