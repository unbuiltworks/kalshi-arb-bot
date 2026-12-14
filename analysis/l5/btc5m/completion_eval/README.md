# BTC5m completion policy evaluation and fee verification (2026-12-14)

Offline and read-only. Every P&L figure here is **MODELED**, not realized. Nothing was deployed or armed. The new
flag `L5_BTC5M_DYN_COMPLETION` defaults OFF. Taker is evaluated only as a counterfactual and is never placed.

## A. Fees

| source | taker coefficient |
|---|---|
| A–E comparison (`preopen/README.md`, `c8_study.py`) | 0.0695 (Tier 4 / API) |
| live market object, 2026-11-16 (`PMUS_BTC5M_VERIFIED_ECONOMICS.md`) | 0.095 (Tier 1 at that time) |
| lane `L5_BTC5M_SUBMIT_EVIDENCE` `book.fee_coefficient`, 2026-12-09 → 2026-12-14 | **0.11 on all 2,207 lines** (no other value; the field is not logged before 12-09) |
| `docs.polymarket.us/fees`, read 2026-12-14 | app/web Taker Tier 1 (<$10k 30-day taker volume) **0.11**; Tier 2 0.10; Tier 3 0.09; Tier 4 0.0695 |

Formula: `fee = Θ × C × p × (1 − p)`, where C is contracts and p is price. It is rounded to $0.01 with banker's
rounding. Maker Tier 1 pays no fee and gets no rebate (this applies to straight markets; combo markets differ).

The docs also list "API taker trades at the 0.0695 coefficient with a 70% rebate", effective 2026-11-21. The venue's
own market object nevertheless reports 0.11 for our lane. We have no BTC5m taker fill to settle which applies, so
**0.11 is the verified working value** and 0.0695 is an unconfirmed lower bound. `src/pmus_fees.py` still encodes
Tier 1 as 0.095, which is out of date. It is not changed here because it moves risk bounds and needs owner sign-off.

A–E, config C (B + taker completion at ≤0.96), net vs A in $, MODELED (`fee_abcde_recompute.txt`; the 0.0695 run
reproduces the committed table exactly):

| set | old Θ 0.0695 | Θ 0.11 | Θ 0.11, rounded to the cent |
|---|---|---|---|
| tune central | +1.133 | −1.063 | +0.525 |
| tune pessimistic | +1.236 | +0.180 | +0.615 |
| holdout Nov 19–20 central | −5.651 | −6.443 | −6.200 |
| holdout pessimistic | −4.043 | −5.133 | −4.580 |
| Nov 20 central | −3.137 | −3.190 | −3.425 |
| Nov 20 pessimistic | −1.372 | −2.102 | −1.670 |
| E full hybrid, holdout central | −10.136 | −11.092 | −11.589 |

At 0.11, config C loses even on the tune set, where it gained before. The A–E selection of A does not change.

## B. Completion policies (`completion_eval.py`, output `completion_eval_output.txt`)

Method: live accumulation fills are held fixed. Only the completion of the light side is re-simulated. Policies:

- **P1** live, the current discounted maker completion;
- **P2** defensive maker at min(BE, ask − 1 tick);
- **P3** live plus a taker completion when ask + fee/U ≤ BE (Θ 0.11); **P3m** is the same with a 0.04 margin;
- **P4** hold;
- **P5** the new `l5_btc5m_dyn_completion` (EV over maker prices with first-passage fill probability from
  volatility, velocity and time left; stranded cost U × q_light).

Fill models:

- Dec 14: the trade-through rule (32/32 parity);
- Friday: quote crossing on the step book. P1 recomputes to +0.0223 against +0.0312 venue-settled;
- Nov corpus: arm D seed, quote crossing. P1 reproduces A_D: −18.515 tune, −10.580 holdout.

| set | P2 DEF | P3 TAKER | P3m .96 | P4 HOLD | P5 DYN |
|---|---|---|---|---|---|
| Dec 14, 6 windows (P1 +0.2432) | −0.1316 | −0.1246 | −0.0996 | −0.2500 | **+0.0014** |
| Friday, 24 windows (P1 +0.0223) | −0.1958 | −0.0163 | −0.0347 | +0.1576 | −0.1016 |
| Nov tune central, 576 | +2.410 | +4.405 | +4.070 | +3.940 | +3.005 |
| Nov tune pessimistic | +0.300 | +2.545 | +1.670 | +3.940 | +0.860 |
| **Nov holdout central, 517** | −1.765 | −1.010 | +0.690 | −0.025 | −3.490 |
| **Nov holdout pessimistic** | −3.380 | −1.790 | −0.230 | −0.025 | −3.965 |

(Each cell is the policy minus P1, in $.)

**03:40Z.** DOWN 0.50 filled at 0.13 at t = 79.8 s, with BE at 0.87.

| policy | what happens | P&L |
|---|---|---|
| P1 | bids 0.78, later 0.85; never fills | −0.065 |
| P2 | 0.86 fills at 81.2 s | +0.005 |
| P3 | taker 0.82 at 118.8 s, fee $0.01 | +0.015 |
| P3m | 0.82 + fee > 0.83, so it never takes | −0.065 |
| P5 | bids 0.81–0.85 (5 ticks under the touch while there is time); reaches 0.87 and fills at 108.4 s | 0.000 |

**03:45Z.** The UP orders at 0.47, 0.51 and 0.52 were the completion of the 0.12 DOWN residual bought at 0.19,
priced far below a 0.83 to 0.98 book; they never filled.

| policy | completion of that 0.12 | window P&L |
|---|---|---|
| P1 | none fills | +0.0322 |
| P2 | 0.81 at 46.5 s | +0.0400 |
| P5 | 0.78 at 64.9 s | +0.0586 |
| P3 | taker 0.54 DOWN and 0.82 UP | +0.0238 |

**Trade-off.** Faster or defensive completion avoids stranded losses but gives up cheap completions in the windows
that were profitable:

- Nov holdout central: P2 avoided +16.97 and gave up −18.73. P5 avoided +8.70 and gave up −12.19.
- Dec 14: P5 avoided +0.065 (03:40) and gave up −0.064 (03:50 +0.1222 → +0.0814; 03:55 +0.0766 → +0.0448;
  03:35 +0.05 → +0.035).

No accelerated-completion policy beats live on both the holdout and Friday. The tune-set gains do not survive the
holdout. P3m is the only one near flat on the holdout (+0.69 central, −0.23 pessimistic), and taker is not authorized.

**Parity limits.** Fixing accumulation fills ignores how a different completion would change later decisions.
Quote-crossing fills on Friday and the corpus are not trade-through validated. The 2 s decision cadence differs from
the live STEP cadence. Fills are assumed full. Six live windows and n = 24 Friday windows are small samples.

**Recommendation.** Keep `L5_BTC5M_DYN_COMPLETION` and `L5_BTC5M_BE_COMPLETION` OFF. There is no settled evidence that
faster completion improves net economics. The 03:40 fix is real, but it costs as much in the profitable windows.
