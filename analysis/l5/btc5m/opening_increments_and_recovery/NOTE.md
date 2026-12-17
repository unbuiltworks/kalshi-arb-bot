# Opening increments and inventory-aware recovery (offline study, 2026-12-17)

Offline and read-only. No src/ change, no live change, separate from the current partial-recovery
release. Nothing here is a profitability claim. Scripts (stdlib): `increments.py` (schedule model),
`recovery_ticks.py` (per-tick payoff vectors of the three strands, recorded asks).

Reused, not rerun: `analysis/l5/STRANDED_LEG_RECOVERY.md` (exit = hold − fee under the mid; lookahead
trap), `ADVERSE_SELECTION_ANATOMY_RESULT.txt` (maker fill marks −3.7c at fill, −3.4c at settlement,
187 windows), friday_reference `OPENING_SELECTION.md` (pre-fill fields do not separate never-paired
openings; post-fill drift is circular), `LATENCY.md` (5 s step loop; the book is read once per step).
Rejected rules are not revisited here: freeze at first Win-Win, floor guard as profit rule,
opening-selection filters, Kalshi ladders.

## Inputs (venue-settled, today)

| case | inventory | recorded opposite asks | settled |
|---|---|---|---|
| 0145z 1x | UP 1 @0.32 | DOWN 0.78→0.92 | −0.32 (DOWN won) |
| 0315z 1x | UP 1 @0.26 | DOWN 0.81→0.94 | −0.26 (DOWN won) |
| 1025z 5x | DOWN 5 @0.37 (filled ~6 s after post) | UP 0.68 (+7 s), 0.71, 0.80, 0.84, 0.81, 0.79, 0.75, 0.83, 0.82, one-sided 0.99 from 10:28 | −1.85 (UP won) |

5x campaign per contract: matched ≈ +0.09/pair (m), strand ≈ −0.37/contract (s), 1 strand in 4
filled openings (σ̂ = 0.25, n = 4: the 95% interval is roughly 0.01–0.81; it decides nothing).

## Q1. Progressive opening increments

### Algebra

Schedule of increments n_1..n_K (sum 5). Increment i is posted only if every earlier increment
paired. Let σ_i = P(strand | increment i fills), f_i = P(increment i fills at all | posted),
m_i, s_i the per-contract pair margin and strand loss of increment i.

    EV(window) = Σ_i R_i · f_i · n_i · [ (1−σ_i)·m_i − σ_i·s_i ],   R_1 = 1,
    R_{i+1} = R_i · (1 − f_i·σ_i)   (strand stops expansion)
    E[stranded contracts] = Σ_i R_i f_i σ_i n_i

- Each increment is positive iff σ_i < m_i / (m_i + s_i). With m = 0.09, s = 0.37: **σ* = 0.196**.
- If strands are independent across increments (σ_i = σ, m_i = m, s_i = s, ρ = 0), every
  schedule has the **same sign** per contract as full-5; progressive only scales size down
  (fewer pairs AND fewer strands). It cannot turn a losing σ into a winning one.
- Progressive helps only through **within-window strand correlation**: write
  σ_{i>1} = σ·(1−ρ), where ρ is how much a successful pair lowers the chance that the next
  increment strands (a "two-sided regime" that persists). Then progressive puts most size into
  the windows that have already shown they pair. Break-even for 1→3→5 when σ > σ*: the late
  increments must satisfy σ(1−ρ) < σ* *and* their f·n·margin must outweigh the first
  increment's loss: 1·[(1−σ)m − σs] + (1−σ)·f_late·4·[(1−σ')m − σ's] > 0.
- Costs of progressive not captured by σ: later increments are posted later (less time, f_late < 1)
  and at prices that have already moved, so m_i for i > 1 may be lower; each increment adds a step
  of latency (5 s loop) and an order round-trip.

### Numbers (`increments.py`, m = 0.09, s = 0.37; EV, pairs, stranded contracts per filled window)

| σ | ρ | f_late | full-5 | 1→3→5 | 2→5 |
|---|---|---|---|---|---|
| 0.15 | 0 | 1.0 | +0.105 / 4.25 / 0.75 | +0.087 / 3.52 / 0.62 | +0.096 / 3.87 / 0.68 |
| 0.20 | 0 | 1.0 | −0.010 / 4.00 / 1.00 | −0.008 / 3.10 / 0.78 | −0.009 / 3.52 / 0.88 |
| 0.25 | 0 | 1.0 | −0.125 / 3.75 / 1.25 | −0.091 / 2.72 / 0.91 | −0.106 / 3.19 / 1.06 |
| 0.25 | 0.5 | 1.0 | −0.125 / 3.75 / 1.25 | +0.066 / 3.21 / 0.60 | +0.023 / 3.47 / 0.78 |
| 0.25 | 0.5 | 0.6 | −0.125 / 3.75 / 1.25 | +0.031 / 2.27 / 0.47 | −0.006 / 2.68 / 0.67 |
| 0.20 | 0.5 | 1.0 | −0.010 / 4.00 / 1.00 | +0.132 / 3.54 / 0.50 | +0.102 / 3.76 / 0.64 |

Regression cases (first increment = the strand, so no fill assumption is needed):
1025z loss would be 0.37 (1→3→5) or 0.74 (2→5) instead of 1.85; 0145z/0315z are 1x and unchanged.
The three matched 5x openings (+0.50, +0.35, +0.51) keep their full value **only if** the later
increments fill and pair. That is an unverified fill assumption; no replay has parity with live
(the Friday replay failed parity and its sign depended on latency).

Strand exposure: worst single-window opening loss falls from 5·s to n_1·s (1→3→5: 1/5 of today's).
That is a worst-case reduction that does not depend on ρ; the EV improvement depends entirely on ρ
and f_late.

### Verdict Q1: **undecided → promote to disarmed shadow only.**
Deciding evidence: ρ (does a paired increment predict the next increment pairs?) and f_late, m_i.
OPENING_SELECTION showed pre-fill fields do not predict strands; ρ is a *within-window, post-pair*
signal, which is new and was not tested there. Existing live data cannot estimate ρ (all 5x openings
were one simultaneous increment).

### Minimal disarmed shadow measurement (Q1)
On every BTC5m window the existing shadow/recorder already sees, simulate per-increment opening
quotes at the live controller's own opening prices, posted on the live 5 s step, increments 1 then
+2 then +2. For each simulated increment record: post time, whether each leg would have filled
(**conservative fill rule: trade-through of our price, not touch**), time to fill, opposite-ask path
for 60 s, and settlement. Report σ_1, σ_{2|paired 1}, σ_{3|paired 2}, f_late, m_i, s_i with
window-clustered intervals. Decision: promote 1→3→5 to a bounded live comparison only if
σ_{2|paired} is below σ* = m/(m+s) with its upper bound, over ≥ 40 filled windows; reject if
σ_{2|paired} ≈ σ_1. Parity check first: the simulated first increment must reproduce the live
5x campaign's fill/strand outcome on the windows where both exist.

## Q2. Inventory-aware recovery

### Rule (state → decision); ceilings unchanged and checked first
State: held H contracts of side X at cost c_H (fees in), opposite holdings L at c_L, executable
opposite asks a_k with depth d_k (walk the book), remaining time T, step age.
For each candidate q = 0..H−L (whole contracts, depth-walked VWAP a(q), fee(q,a) = 0.11·q·a(1−a)
rounded once):

    payoff_if_X  = H − (c_H + c_L + q·a(q) + fee)
    payoff_if_¬X = L + q − (c_H + c_L + q·a(q) + fee)
    worst(q)     = min of the two;  ΔWC(q) = worst(q) − worst(0)
    EV_p(q)      = p·payoff_if_X + (1−p)·payoff_if_¬X − EV_p(0) = q·(1−p−a(q)) − fee

Hard gates (unchanged, any fails → q not allowed): marginal pair cost
(h + a(q) − 1) + fee/q ≤ 0.08 per contract computed on the actual q; cumulative recovery spend
≤ 0.40 per opening; pair ≤ 1.15; campaign/daily/lifetime loss ceilings; one order outstanding.
Choose the largest q that passes the gates **and** has ΔWC(q) > 0; if none, hold (no reprice
chase). Partial q is the release's question; this rule only adds that the selection metric is the
inventory's payoff vector, not the per-order price.

### EV vs worst case — kept separate
- **EV** needs p. The only calibrated p we have is the market mid: STRANDED_LEG_RECOVERY found the
  book calibration gap −0.029..+0.011 once lookahead was removed, and BRTI/model-vs-market and
  index-lead studies did not produce a tradable edge. Under p = mid, EV_p(q) = −q·(half-spread) − fee
  **< 0 for every q**. Recovery never improves expectation; do not label it as EV.
- Adverse selection (−3.4..−3.7c per maker fill, persistent to settlement) says a stranded maker
  leg is on average already marked against us; it does not give a p that differs from the mid at
  recovery time, so it does not rescue EV either.
- **Worst-case**: ΔWC(q) = q·(1 − a) − fee − (cost stays sunk) > 0 whenever a < 1 − fee/q, i.e.
  essentially always, but the gate (≤ 0.08/ct over 1) is what limits it. The rule buys tail
  reduction at a known expected cost ≈ fee + half-spread per contract.

### The three strands at recorded prices (`recovery_ticks.py`)
- **0145z**: best ask 0.78 → marginal 0.120/ct > 0.08: blocked at every tick. Hold settled −0.32.
  Rule outcome = hold, −0.32 (a q=1 at 0.78 would have settled −0.12; the ceiling forbids it).
- **0315z**: best ask 0.81 → 0.090/ct > 0.08: blocked at every tick (closest miss: 1c). Hold −0.26.
- **1025z**: only the first observed ask, 0.68 at 10:25:52 (+7 s after the fill, one step), passes:
  q = 5 marginal 0.074/ct, opening spend 0.37 ≤ 0.40; worst-case −1.85 → −0.37 (settled −0.37,
  +1.48 vs hold). At 0.71 and later every q fails (q=5: 0.102; smaller q worse because the fee
  rounds up per order). So partial q adds nothing on these cases; **timing** (acting on the first
  step after the strand, with depth at 0.68 confirmed) is the whole effect. Whether depth for 5 was
  there at 0.68 is not in the summary and must be checked from the recorded book, not assumed.
- Patient windows: on the three matched 5x openings the rule is inert (no imbalance after pairing),
  so it cannot cost them. It can cost a window that would later have paired cheaply by maker: that
  trade-off is exactly the −fee−half-spread per contract above and is not measured.

### Verdict Q2: **promote the payoff-vector selection to shadow; reject any EV framing.**
It reproduces today's gate decisions with the actual q, and on 1025z the one passing tick is worth
+1.48 worst-case. Undecided: how often the first post-strand step offers a passing ask with depth,
versus how often holding/maker-completion would have done better.

### Minimal disarmed shadow measurement (Q2)
In the existing disarmed shadow, at every step after any (real or simulated) strand, log the rule's
chosen q, a(q) by depth walk, ΔWC(q), EV under mid, gate results, step age, and the counterfactual
settled P&L of hold vs chosen q vs best maker completion actually observed later. Decide on ≥ 20
strands: report mean settled difference (expected ≈ −fee−spread) and the reduction in the worst
5% of window outcomes; adopt only as a stated tail-insurance cost.

## What is missing
- ρ, f_late and m_i for later increments (no live data: all openings simultaneous).
- Book depth at the 1025z 0.68 tick, and whether the live controller saw that step.
- σ with useful precision (n = 4 filled 5x openings).
