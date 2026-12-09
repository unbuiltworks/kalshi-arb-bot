# BTC5m accumulation selection: 12-window live validation package

**STATUS: NOT APPROVED.** Nothing here arms, deploys or authorizes taker activity.
- Live use needs the owner's explicit approval, in their own words, for the exact release SHA below (CLAUDE.md, Authority).
- Values may be set only after that approval.

- **Release SHA:** the head of `dev/l5-btc5m-accumulation-selection` that contains this file. The exact SHA is reported in the hand-off and on #251.
- **Base:** 3455d4e7 (A/B/C ladder a500d2c9, resting fix 9b3dae9e).
- **Evidence:** `analysis/l5/btc5m/accum_selection/README.md`.
  - The correction is loss-reduction evidence only.
  - Profitable accumulation is **not** shown.

## 1. What it tests

Does the corrected EXTEND selection stop underdog-heavy accumulation on our own account, and what is the settled incremental net of the EXTEND fills?

- Arms alternate BASELINE / ACCUMULATION, baseline first: 6 + 6 windows.
- Both arms use ladder C, maker-only.

## 2. Generate (offline; prints and validates, arms nothing)

```
python scripts/l5_btc5m_arming_package.py --t0 <T0> --campaign-id <id> \
  --deployment <L5_DEPLOYMENT_ID> --windows 12 --accumulation --accum-selection \
  --hybrid C --maker-only --campaign-loss-usd <FRESH_ROOM <= 0.2421> \
  --window-loss-usd 0.0807 --recorder-url <verified /freshness URL> \
  --live-max-windows <value currently on the lane>
```

The output must say `"validation": {"ok": true}`. These checks are now in `validate`:
- Lane `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` **equals** the document's `max_window_loss_usd`. Tonight's block-A defect was a lane at 0.20 against a document at 0.0807, which refused every step.
- Halt `max_loss_usd` ≤ the document's `max_campaign_loss_usd`.
- All window counts equal 12.
- Envelope `taker_allowed=false`.
- `L5_BTC5M_TAKER_COMPLETION=NO`.
- `L5_BTC5M_DYNAMIC_SIZING=OFF` in this (`--accum-selection`) package; any other value fails validation.
- Selection: `L5_BTC5M_ACCUM_SELECTION=FLOOR_NO_UNDERDOG_HEAVY`. The held-out calibrated-EV comparison (`analysis/l5/btc5m/accum_selection/CALIBRATED_EV_RESULT.json`) did not beat it, so no other value exists.

## 3. Exact effective config (package step variables)

| variable | value |
|---|---|
| L5_BTC5M_CAMPAIGN | ON |
| L5_BTC5M_ACCUMULATION | ALTERNATE |
| L5_BTC5M_ACCUMULATION_DOC_SHA256 | sha256 of the printed probe document |
| L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN | printed; max_window_loss_usd **0.0807**, max_campaign_loss_usd **= fresh room (≤ 0.2421, no reset)** |
| L5_BTC5M_CAMPAIGN_LOSS_HALT | printed; max_loss_usd = fresh room |
| L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD | **0.0807** (equals the document) |
| L5_BTC5M_ACCUM_SELECTION | FLOOR_NO_UNDERDOG_HEAVY (selection rule; calibrated-EV did not beat it out of sample, see README section 6) |
| L5_BTC5M_HYBRID_EXEC | C |
| L5_BTC5M_HYBRID_TAKER_POLICY | LOCK (inert: no taker grant) |
| L5_BTC5M_DYNAMIC_SIZING | **OFF** (the sizer zeroed every order at 19:00Z; the owner was not asked to re-enable it. CORRECTED/ON is an alternative only with separate owner approval) |
| L5_BTC5M_TAKER_COMPLETION | NO |
| L5_LIVE_AUTH_MAX_WINDOWS / L5_WINDOW_BUDGET_EXACT | 12 / ON |
| L5_BTC5M_RECORDER_GATE / _FRESHNESS_URL | ON / verified URL |
| envelope | taker_allowed false; max_aggregate/per_market 0.60; max_daily_loss = room |

These lane values are unchanged and are not set by the package. They are the production profile in `tests/test_l5_btc5m_probe_completion_e2e.py::PRODUCTION`. Re-read them from the lane's `L5_BTC5M_EFFECTIVE_CONFIG` line before approval:

| cap | env | value |
|---|---|---|
| account exposure | L5_ACCOUNT_MAX_EXPOSURE_USD | 0.60 |
| controller exposure (effective) | min(params, account cap, approval) | 0.60 |
| side cap | L5_BTC5M_STRADDLE_MAX_SIDE_USD | 0.30 |
| unmatched cap | L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD | 0.10 |
| clip | L5_BTC5M_CLIP_USD | 0.05 |
| window loss | L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD | 0.0807 |
| live orders | executor bound | 2 |

The watchdog, durable reconciliation, account reservation, exact-order cancel and the $85 ceiling are untouched.

**Taker policy (explicit):** none.
- With the envelope at `taker_allowed=false` and `L5_BTC5M_TAKER_COMPLETION=NO`, the three-switch grant cannot be met, so ladder C runs maker-only.
- Taker would need a separate package built with `--selective-taker`, plus its own owner approval.

## 4. Offline proof that this exact env reaches order construction

`tests/test_l5_btc5m_accum_selection_package.py` builds the package with these arguments and sets its printed step variables over the production lane profile. It then drives the real executor, probe hook, accumulation arm, controller, dynamic sizing and ladder against a strict venue double.
- The probe returns `ok`. Orders are sent, all post-only BUY.
- The worst case stays ≤ 0.0807 at every step.
- With the market leading UP, ladder-priced `ACCUMULATE_EXTEND` orders reach the venue on the leader only.
- The side cap ($0.30) binds.
- A lane ceiling of 0.20 is caught by validation.
- **A missing loss room fails closed.** The hybrid layer returns `STATE_UNREADABLE`, drops every PLACE (its own resting EXTEND is cancelled by exact id) and reports `hybrid_exec.why`. On the live path nothing is sent.
- (Only if the sizer is re-enabled with approval.) At `p_up` ≈ the market (0.50 on a 0.45/0.46 book), dynamic sizing returns `NO_POSITIVE_FEASIBLE_QTY` and nothing is sent. That is **no edge, not a defect**. The funnel check below must tell the two apart.

## 5. Stop rules

- Campaign loss halt at the fresh room. Window loss 0.0807. No reset of the room.
- Stop after 12 windows. No automatic relaunch after completion or a crash.
- Halt and report on any of the following:
  - an ambiguous POST;
  - a reconciliation mismatch;
  - a venue rejection streak of 3 or more;
  - any non-post-only order;
  - an EXTEND on a side whose mid is below 0.35;
  - an EXTEND that leaves an underdog side heavy.
- Halt if the first two windows show zero submissions with a non-economic reason (see §6).

## 6. Decision-funnel check (within the first 2 minutes of window 1)

Read-only, from the lane log. Expect each of the following:
1. START ok, preflight PASSED, `arming_refusal` null, recorder gate passed.
2. `behaviour_probe.ok == true` on every step. `PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED` means a config defect: stop.
3. Book and p_up are fresh.
4. Step `why` counts: `DYNAMIC_SIZING_ZERO`, `PAYOFF_NO_QUANTITY` or `ACCUM_SEL_*` are economic refusals. `ENTRY_EV_*_NOT_SET`, `PROBE_*`, `HYBRID_ERROR` or `STATE_UNREADABLE` are defects.
5. `hybrid_exec.on` is true with mode C; placed, submitted and rejected counts are recorded.
6. The ACCUMULATION window (window 2) logs `accumulation_eval.arm == ACCUMULATION`.

## 7. Earliest feasible start and blockers

**Earliest start:** the first 5-minute boundary at least 30 minutes after the owner approves this SHA in their own words. That allows for deploying the lane at the SHA, setting the printed variables and reading `EFFECTIVE_CONFIG` back.

**Blockers:**
1. Owner approval of the SHA.
2. A fresh remaining-room read: the last read was $0.2421, and it is not to be reset.
3. A verified recorder `/freshness` URL that serves ladder rows (still open in the earlier report).
4. The currently running A/B/C blocks must have finished or been stopped. There is one lane and one market at a time.
5. The value of `L5_LIVE_AUTH_MAX_WINDOWS` currently on the lane, passed as `--live-max-windows`.

## 8. OWNER-REVIEW ITEM, NOT APPLIED: reaching up to $10 gross per window

**Current feasible spend per window.** Exposure and side caps bind long before the loss cap does:
- Gross ≤ min(max_exposure 0.60, envelope per market 0.60, 2 × side cap 0.30) = **$0.60**.
- The unmatched cap of 0.10 bounds the heavy side to about light cost + 0.10.

**Under a $0.0807 worst-case loss alone:**
- Fully one-sided: gross ≤ **$0.0807**.
- With asymmetric inventory, `worst = total cost − min(qty_UP, qty_DOWN)`, so matched pairs at pair cost c < 1 add (1 − c) of room each.
  - Example: 0.50 matched pairs at c = 0.96 lock +$0.02. That allows about 0.10 of unmatched heavy cost, for a gross of about 0.58.
  - Example: at $10 gross, about 10 pairs at c = 0.96 lock +$0.40. Heavy-side unmatched cost could then be about $0.48 within a 0.0807 worst case. This holds only if pairs actually complete below 0.96, and **no rule doing that profitably is proven**.

**Settings that would be needed (separate approval; do not apply):**
- L5_ACCOUNT_MAX_EXPOSURE_USD = 10.00.
- Envelope max_aggregate_usd and max_per_market_usd = 10.00, and approval max_total_exposure_usd = 10.00. The package constant `CAMPAIGN_EXPOSURE_USD` is "0.60", so this needs a script change.
- L5_BTC5M_STRADDLE_MAX_SIDE_USD up to 4.50, the code ceiling (2 × 2.25). A $10 gross with a 5.00 side needs a ceiling change in `src/l5_btc5m_execution.py`.
- L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD: keep 0.10, or at most 0.0807 + locked margin.
- L5_BTC5M_CLIP_USD: raise for frequency-before-size only after the selection evidence.
- Window loss 0.0807, the room 0.2421 and the watchdog stay unchanged.
- The reservation hold and the $85 ceiling must be re-checked against a $10 per-window gross.

The current evidence does not support this step.
