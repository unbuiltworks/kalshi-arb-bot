# BTC5m selective selling within the patient strategy: offline study

Base: `dd6c287d3` (branch `dev/l5-btc5m-sell-study`). Offline only. No live changes. Every P&L figure here is a
**modeled counterfactual**. None of it is realized. Replay parity with live execution has **not** been shown for this lane.

## 1. Data actually available

| wanted | in repo? |
|---|---|
| Books and fills for `btc5m-wwpatient-20261216-1910z` | **No.** There are no recorded books and no fill dumps |
| Books for `btc5m-p1x6-20261217-0145z` | **No.** Only the per-window figures in the task brief are available |
| Recorded top-of-book tape, 2 s REST, 2026-11-17..20 | Yes: `evidence/recorder_2s_quotes_rest_20261117_20261120.jsonl.gz`. It has bid and ask only, **no depth** |
| Earlier tape-based exit studies | `UNMATCHED_EXIT_RESULT.txt` (226 windows), `RESIDUAL_EXIT_TIMING_RESULT.txt` (302 windows) |

The per-window evaluation on the recent patient campaigns that was asked for **cannot be done** from repo data.
No books are invented here. What follows is (a) arithmetic on the one 0145z window with quoted prices and (b) a
tape counterfactual on the November recorder data.

## 2. Window 0145z (1 contract, UP 1.00 @0.32, stranded, DOWN won, venue-settled −0.3200)

| alternative | modeled net | basis |
|---|---|---|
| 1 hold (actual) | **−0.3200** | venue-settled |
| 2 chase DOWN taker at ~0.78 (17.7 s) | −0.10 − fee 0.02 = **−0.12** | quoted ask. The ask was above 0.83 afterwards, so −0.17 or worse with ~2 s latency |
| 4 sell UP at 17.7 s bid ≈0.22 | 0.22 − 1 tick = 0.21, fee ceil(0.11·0.21·0.79)=0.02 → **−0.13** | quoted bid. The bid after the latency is not recorded |

In that one window either action beats holding by about 0.19–0.20, because DOWN won. Had UP won, holding would
have made +0.68, and selling would have given up roughly 0.81 against it. One window is an anecdote, not evidence.
Windows 0150z/0205z/0210z were paired or near-paired. For 0150z, the 0.22 excess DOWN cannot be priced without a book.

## 3. Tape counterfactual (`sell_tape_study.py`, output `SELL_TAPE_RESULT.txt`)

The model uses one contract. The opening is a maker buy at the side's own bid at t≥3 s, counted only when a later
quote trades through it before 60 s. Sells execute against the **next** recorded quote (about 2 s of latency) at
bid − 1 tick, with the taker fee `coef·p·(1−p)` rounded up to the cent. coef = 0.11 is the cost-check floor in
`l5_btc5m_taker_open.py:52-54,175`. The account's tier-1 coef is 0.095 (`pmus_fees.py:53-58`). Results are almost
identical at both coefficients. Below is n = 91 openings (UP and DOWN of the same window overlap, so about 46
independent windows), at coef 0.11:

| policy (alternative) | mean/contract | Δ vs HOLD (± s.e.) |
|---|---|---|
| 1 HOLD | −0.0031 | — |
| 2 COMPLETE (maker, pair ≤0.96) | +0.0581 (79 paired +0.071, 12 stranded −0.026) | +0.061 ± 0.049 |
| 4 SELL_STRANDED at fill+15 s | −0.0898 | **−0.087 ± 0.051** |
| 3/4 COMPLETE, else SELL at 120 s | −0.0621 | **−0.059 ± 0.053** |
| 5 SELL_UP 0.10, re-buy on decline | +0.0712 (re-bought 70/91) | +0.074 ± 0.013 |
| 5 SELL_UP 0.20, re-buy on decline | +0.0875 (re-bought 48/91) | +0.091 ± 0.018 |

The earlier 226/302-window studies point the same way for alternatives 3 and 4. CUT_NOW cuts the residual loss
(−0.07 vs −0.44 per residual) but gives up the pair P&L, and the window mean is about the same (−0.07 vs −0.10).

## 4. Verdict

- **Selling a stranded opening (alternative 4) or excess inventory (alternative 3):** no improvement in expected
  settled net. Selling does shrink the worst case and the residual loss: the worst window goes from −0.67 to −0.38,
  and the capital is released at once. It also gives up the opening's settlement upside and pays spread plus fee.
  Expected net is lower, by −0.06 to −0.09 per contract, and that is at most about 1.7 s.e. Selling improves **risk
  and capital turnover**, not expected P&L.
- **Completion (alternative 2)** stays the best of these alternatives on expected value, but its edge is not
  significant (1.2 s.e.).
- **Sell appreciated, re-buy on decline (alternative 5):** the only positive signal, at about 4–5 s.e. against HOLD.
  Treat it as a **hypothesis, not evidence**:
  - The tape has no depth.
  - It is November data, before the patient release.
  - The re-buy hits a 2 s REST ask that may be stale.
  - The re-bought contract is an unhedged directional holding.
  - It needs sell support that does not exist (§5).
  - Replay parity is unproven, and a 0.01–0.02 latency or staleness error per leg would remove most of it.
- **Freed capital:** a sell releases the position's capital before settlement, about 0.2–0.3 per contract in these
  windows. Nothing here shows that re-deploying it adds settled profit.

## 5. Code support (dd6c287d3)

- **The lane cannot submit a SELL.**
  - The venue body hard-codes `"action": "ORDER_ACTION_BUY"` (`src/l5_order_body.py:175`). The side only chooses
    `outcomeSide` (`:158`, `:171`), so DOWN is a *buy* of NO (`src/l5_live_execution.py:1784-1788`).
  - The controller does emit `intent="SELL"` on its EXIT_OR_FLIP path (`src/l5_btc5m_controller.py:4428-4432`, with
    the decision at `:4334-4342`). The execution gate refuses any non-BUY order with `ONLY_MAKER_BUY_SENT`
    (`src/l5_btc5m_execution.py:4959-4960`, called at `:5338`). Other paths also filter to BUY: `:1392`, and
    `l5_btc5m_controller.py:1632,1689,3922,4019`.
  - So selling is unsupported end to end, by design.
- **Ownership / no-short protection does not exist for sells,** because sells cannot be sent at all.
  - No reduce-only or position-bound check exists. A grep for `SELL_LONG|SELL_SHORT|reduceOnly` finds nothing in
    `src/`.
  - The only venue intents the code maps are `ORDER_INTENT_BUY_LONG/BUY_SHORT` (`l5_live_execution.py:1802`, `:9218`).
  - Any sell support would need a new guard: qty ≤ venue-confirmed held qty of that outcome, minus resting sells.
- **The ledger and reconciliation would mis-book a sell.**
  - Per-strategy inventory adds every fill's qty and cost to its side (`src/l5_btc5m_execution.py:4130-4131`). A
    sell fill would be counted as a buy.
  - Daily P&L is read only from settlement records (`day_settled_pnl`, `:3864-3884`), so pre-settlement sale
    proceeds would not count as realized.
  - Settle reconciliation (`src/l5_btc5m_settle_recon.py:65`) compares outcome and strike only.
  - Exposure reservations release a lane's own key (`src/l5_shared_reservation.py:244`), but nothing ties a release
    to a sale.
  - Fees: `pmus_fees.taker_fee` / `leg_fee` would price a taker sell. Maker sells earn no rebate at tier 1
    (`pmus_fees.py:53-58`).

## 6. Limits

- The recent patient campaigns have no books in the repo. The sample is n = 91 overlapping openings (about 46
  windows) from November.
- The tape has top-of-book only, with no depth haircut possible. At one contract depth is unlikely to bind, but
  five contracts are untested.
- Maker sells were not modeled, because no realistic maker fill can be shown on this tape.
- Nothing here is promotable. To test alternative 5 properly needs recorded depth books for patient-campaign windows
  and owner approval for any sell-path code. No short selling and no separate controller are proposed.
