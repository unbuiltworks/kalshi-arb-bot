# DRAFT: PAIR mode (phased=2) live validation package. NOT AN APPROVAL

**Status.** This is a draft only. It arms nothing and approves nothing.

**Approval required.** A live run needs the owner's explicit approval, in the owner's own words, of:
- the exact release SHA;
- this configuration;
- a fresh preflight.

**Prior evidence (see PAIR.md).** In simulation PAIR loses money (-0.11 $/w held-out), so this run would test execution, not profit.

## Scope
- **Windows:** 24 BTC5m windows, Polymarket US, one market at a time.
- **Orders:** maker-only (post-only BUY through `_place`), one resting order, no taker path. `L5_BTC5M_TAKER_COMPLETION=NO`.
- **Limits:** every executor cap, window-loss, daily-loss, total-exposure and max-windows limit is unchanged from the generator defaults. No limit is raised.
- **Relaunch:** none automatic after completion or crash.

## Generate (offline; prints variables, deploys nothing)
`python scripts/l5_btc5m_arming_package.py ... --winwin-phased 2`

This adds only these two variables:
- `L5_BTC5M_WINWIN_SEED=ON`
- `L5_BTC5M_WINWIN_SEED_PARAMS={"phased": 2}`

Every other PAIR parameter stays at its module default:

| Parameter | Default |
|---|---|
| pair_q | 0.75 |
| pair_margin_early | 0.10 |
| pair_margin_late | 0.02 |
| max_imbalance_shares | 2 |
| add_qty | 0.5 |
| seed_downside_usd | 0.60 |
| mode | PCT |

The flag is exclusive with `--profit-abc`, `--profit-accum`, `--selective-taker` and `--hybrid`.

## Measure, per window (from venue-confirmed fills and settlement only)
- **P&L:**
  - matched profit;
  - unmatched settlement loss;
  - net settled P&L;
  - fees.
- **Inventory and execution:**
  - capital deployed;
  - completion rate (matched/acquired);
  - orders placed, filled and cancelled;
  - fill-to-decision latency;
  - max unmatched shares.
- **Incentives:** reported separately, only once they are credited.
- **Comparison:** compare with the simulated distribution in PAIR.md, and label simulated and confirmed figures separately.

## Stop conditions
The existing watchdog, the window-loss and daily-loss stops, reconciliation and exact-order cancel all apply. Stop at 24 windows or at any stop condition, then audit settlement before anything further.
