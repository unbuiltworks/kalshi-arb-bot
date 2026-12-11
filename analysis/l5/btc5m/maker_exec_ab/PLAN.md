# BTC5m maker-execution A/B: pre-registered analysis plan (2026-12-11)

Status: candidate code, default OFF. No live run is authorised by this file.
A run needs the owner's explicit approval for an exact SHA (#251).
Motivating evidence: `../fill_capture/RESULT.md`. It is offline, the placements
were not randomised, and the CI crosses 0.

## Design
- Flag `L5_BTC5M_MAKER_EXEC` = OFF (default) | PLACEMENT | REPRICE | FACTORIAL.
  Any other value is INVALID: it runs the CONTROL cell everywhere and is logged.
- Factor A (placement): CONTROL = the controller's or ladder's price. JOIN = a
  post-only BUY priced below its side's best bid is raised to the best bid.
- Factor B (repricing): CONTROL = the existing cancel rules. FAST = a resting
  bid that the book has moved above is cancelled by exact id. Its replacement
  is the controller's next place on that side, sent at the best bid. It is
  sent only after the cancel is terminal, and every same-side PLACE is held
  back while the cancel is in flight. The cap is 6 reprices per side per
  window.
- Both factors change price only when the economics at the new price pass all
  of these checks:
  - edge q − px − 0.019 > max(0, min_ev);
  - pair cost ≤ `straddle_pair_ceiling`;
  - worst-case settlement loss ≤ loss room;
  - payoff gate, when that gate is on.
  If any check fails, the order keeps CONTROL behaviour, and the trace says
  which check failed.
- Things that are the same in every arm: quantity (SEG_SIZING and every sizing
  layer), post-only, one outstanding order, caps, watchdog and preflight.
- Assignment unit: (5-minute window, role). The roles are OPEN (flat),
  EXTEND (heavier or equal side) and COMPLETE (lighter side).
  - The cells are permuted in blocks of 2 (single factor) or 4 (FACTORIAL)
    consecutive windows. The permutation uses a seeded SHA-256 of
    seed | mode | date | block | role | cell (seed `l5-btc5m-maker-exec-ab-v1`).
  - Each block is exactly balanced for each role. The assignment is
    reproducible from the slug alone and survives a restart.
  - An order is never randomised on its own, because consecutive orders in a
    window share inventory.
  - The arms of different roles in the same window are independent. Each
    role's effect is therefore averaged over the other roles' arms, and the
    A×role and B×role interactions can be estimated.
- Logging: the STEP field `maker_exec` carries the mode, the window, the cells
  for every role, and one row per order (side, role, A, B, controller price,
  new price, act, and the refusal reason). FAST rows also carry the target and
  the age. Order ids are never logged in this trace. Analysis joins orders by
  (step, side, price) to `placed`.

## Primary metrics
The unit is the window. Each window-role cell gets these numbers:
1. **Equal-risk P&L.** Settled trading P&L per $ of peak worst-case
   settlement loss, which is the window's risk budget. JOIN raises the dollars
   per contract, so a raw-$ comparison is not equal risk.
2. **Actual net, source-accounted.** Settled trading P&L split into the
   matched-pair part and the residual-directional part. Fees are counted once.
   Rewards and rebates are kept separate and counted only once credited.
3. **Fill quality**, for each placement:
   - fill rate for winning and losing sides;
   - the first eligible print before the fill, and fill-to-decision latency
     (both from `join_prints.py`);
   - adverse drift of the mid from fill to +30 s;
   - share of the queue ahead at placement.
4. **Capital:** peak resting notional plus peak held cost, in $·s per window.
5. **Cancel rate:** cancels per placement and per window, the share of FAST
   reprices, and REFUSED_ECON counts by reason.
6. **Execution guards:** refusals, MAX_LIVE_ORDERS, post-only rejects.
   These must not increase.

Settlement labels are strict: shadow → submitted → filled → settled →
realized. Results are reported only on settled windows.

## Estimation and uncertainty
- Main effects for A and B, and A×B, use OLS on the window-level outcome with
  role-block fixed effects.
- Standard errors are cluster-robust by window, CR2 with Satterthwaite degrees
  of freedom. As a check, a wild-cluster bootstrap by window (999 draws) and a
  randomisation-inference p-value that re-permutes within blocks using the
  same hash family with other seeds.
- Pre-registered splits: role (OPEN/EXTEND/COMPLETE), winning versus losing
  side (ex post, descriptive only), and chronological halves.
- Stopping: no peeking for significance. The analysis runs once, at the
  window count below. Safety stops (the loss halt and the watchdog) apply at
  all times.

## Power (how many windows)
The planning inputs come from `fill_capture` section G, which reports per-window
dollars at today's clip:
- JOIN: total +0.720 over 16 windows. Mean +0.045 per window, SE of mean about
  0.044, so SD about 0.18.
- BELOW: total −1.231 over 20 windows. Mean −0.062 per window, SD about 0.13.
- Observed contrast Δ ≈ 0.107 $/window. Pooled SD σ ≈ 0.15.

The sample size per arm is n = 2·(1.96 + 0.84)²·σ²/Δ², at two-sided α = 0.05
and power 0.80.

| scenario | windows per arm | total windows |
|---|---|---|
| observed Δ, PLACEMENT only | about 31 | about 62 |
| FACTORIAL, main effect of A or B (each uses all windows, no interaction) | about 31 | about 62, plus a 20% design effect for role and block, so about 75 |
| realistic shrinkage, Δ/2 (non-random selection, winner's curse) | about 125 | about 250 (about 300 with the design effect) |
| A×B interaction of size Δ | — | about 250 |

At 12 windows an hour of continuous operation:
- 75 windows take about 6.5 hours;
- 300 windows take about 25 hours.

**Recommendation:** pre-register 300 settled windows in FACTORIAL. Report an
interim look at 75 windows as descriptive only, with no decision taken from it.

## Fill and timing validation
This is the prerequisite for metric 3. `join_prints.py` joins the recorder's
raw prints to our order lifecycle. It needs the recorder raw tape:
- files `/state/.../raw/pmus_ws_20261211_{14,15,16,17}.jsonl`;
- these cover the fcvtape2/3/4 windows, 14:00–17:05Z;
- the export has been requested from the owner.

It flags two cases:
- `FILL_NO_PRINT`: a fill with no eligible print;
- `NOFILL_THROUGH`: no fill even though prints traded through our level.

These flags check the STEP fill detection, which runs on a 5 s grid. Every
future A/B window needs the matching raw hour files.
