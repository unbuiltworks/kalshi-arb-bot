# PRE-REGISTRATION: BTC5m post-only-reject hold-off (frozen 2026-12-05, before the outcome was computed)

Written after the rejection-cause and rejected-order counterfactual results (`reports/l5_btc5m_postonly_rejections_20261205.md` §2–§4) and **before** any fill that followed a rejection was priced. Its SHA-256 is recorded in the commit that adds it. Any change after that commit is a new analysis and must be labelled as one.

## Hypothesis

A venue post-only rejection of our BUY on side s means the offer on s reached our bid between decision and insert. In practice the side is being sold. Per §4 of the rejections report, the rejected orders themselves would have settled at −3.5 c (own price) to −6.7 c (one tick back) per contract.

**H-R1:** our **non-recovery BUY fills on side s, from orders placed within H seconds after a post-only rejection on side s in the same window**, settle worse per contract than our other non-recovery BUY fills.

## Data

- Every venue-confirmed fill in the 131-window settled history (`reports/evidence/residual_paths_20261205/fills131.pkl.gz`, outcomes from `windows_131.csv.gz`).
- Rejections, with their insert times, from the SESSION_REPORT order records in the same lane logs.
- Placement time of each order from its STEP.
- Recovery orders (placed by a `RECOVERY_MAKER` step) are excluded from both groups.

## Primary test (H = 30 s; grid 15 / 30 / 60 s fixed now, 30 is primary)

1. Difference in mean settled value per contract (won − price, quantity-weighted), "after a reject" minus "other". Window-clustered bootstrap, 5,000 draws, 95% CI.
2. **Pass requires all of:**
   - (a) full-sample difference < 0 with the 95% CI excluding 0;
   - (b) the same sign in both time halves, split at the median window start of the rejected orders (`2026-12-04-1830z`), each half with a point estimate ≤ −2 c/contract;
   - (c) a **random-drop control**: dropping the "after a reject" fills beats dropping the same contract quantity at random from the other non-recovery fills of the same kind (extension vs completion, matched by count per kind), in ≥ 90% of 2,000 draws, scored on settled leg value removed.
   - (d) the +60 s side-mid markout has the same sign.
3. **Replay value** of a hold-off rule ("no new non-recovery BUY on side s for H s after a post-only reject on s"): the settled leg value of the dropped fills, sign-flipped. Reported per window and in $/day at 288 windows/day, with a window-bootstrap CI.

   Limitation, stated now: orders the hold-off would delay can fill later at other prices. The replay cannot see those fills; it is the same requote limitation as the event-conditioned study.
4. **Completions are reported separately.** Withholding a completion leaves residual. Leg-sum accounting is exact for settled P&L (settled = Σ q·(won − p)), but the path changes.

## Decision

- **If H-R1 passes:** implement it default-off in `/home/user/wt-next` (`L5_BTC5M_STRADDLE_POSTONLY_REJECT_HOLDOFF_S`). It may only remove or withhold non-recovery buys on the rejected side. Byte-identical when unset; tests; 12,000-state parity.
- **If it fails:** no rule. The report says so.

The owner's prohibition stands either way: **a rejected maker order is never converted into a taker order.**
