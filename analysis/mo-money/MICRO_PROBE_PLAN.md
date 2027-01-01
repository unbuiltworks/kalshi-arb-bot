# Three-window maker-only micro probe: preparation for owner approval

Status: **preparation only.** Nothing here arms, deploys, previews or places orders. Every step that
touches a venue or a live service is marked OWNER and is not performed by this session.

## 1. Purpose

Measure, on the real venue with real post-only orders at negligible size, the four quantities the
offline work cannot produce: (a) achievable queue share at the favorite touch, against the paper
bracket in `paper/README.md` (optimistic 9–15%, pessimistic 4–9% at 100–500 ms); (b) adverse
selection on fills (reference move in the 30 s after each fill); (c) hedge completion rate and the
realised pair cost; (d) actual commissions and rebates per fill. The probe is not a P&L test.

## 2. Sizing: two owner statements to reconcile

| Source | Statement |
|---|---|
| Owner, chat and #260 14:34Z, #251 14:25Z | $10 cumulative purchase budget per window across both sides including fees, working and ambiguous reservations; three windows; $30 total; no recycling; gross funding separated from loss headroom. Initial order 0.50 contracts. |
| Owner's relayed table | "Existing tighter exposure limit $1 per window, campaign loss limit $0.50, maker-only." |

The repository's pinned small stage is `0.1x3` (0.10 contracts, exposure $1.00, side $1.00, unmatched
$0.40, window loss $0.50, campaign loss $0.50, daily $4), which is the "$1 per window" figure. It
cannot spend $10. The stage generator `l5_btc5m_stage_limits.stage_table("10", 3)` parses and yields
exposure $9.60, side $8, unmatched $8, window loss $8, campaign loss $24, daily $33.60; the owner's
loss limits would then be applied on top with `_capped` (campaign loss lowered, never raised). A
$10 **gross** budget is not a stage-table concept: the table bounds exposure at an instant, while
gross spend across both sides with fees is the new "durable per-window send ceiling" the #251 request
asks the executor to enforce independently. That ceiling exists only in the private revision 3
package, which has not been received.

**Decision needed from the owner:** confirm the intended table for the package documents. Proposal:
`stage_table("10", 3)` with `campaign_loss_usd` capped to the owner's figure (the $0.50 in the relayed
table is below the table's window loss and is rejected by `_capped`; $8 is the smallest accepted, or
the window-loss figure must be lowered with it), plus the revision 3 gross ceiling of $10 per window.

## 3. What already exists in the signed research port (1dbe8228)

* Selector `L5_BTC5M_MO_MONEY=ON`, default off, fails closed against every other selector; all orders
  post-only maker bids; REVERSE off by default; downside and gross checks on the worst case with every
  outstanding order filled; empty set on any unreadable input.
* Admission preflight: `scripts/l5_btc5m_admission_preflight.py LANE_VARS.json --conservative-headroom
  <usd> [--propose-open-qty 0.5 --scaled] [--json]`, offline, exits non-zero unless every gate up to the
  venue POST passes. It does not yet know the MO MONEY selector: with it ON the legacy scenario set
  runs, and the selector-specific scenarios (the "two admission graders" of #251) are not in the
  public tree. They are expected in revision 3.
* Arming package generator: `scripts/l5_btc5m_arming_package.py --t0 <ISO> --campaign-id <id>
  --deployment <id>` (or `--window-starts`), offline, prints the five owner documents
  (`L5_PERSISTENT_ENVELOPE`, `L5_CAMPAIGN_APPROVAL_BTC5M`, `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN`,
  `L5_BTC5M_CAMPAIGN_LOSS_HALT`, `L5_BTC5M_NOT_AFTER`) and validates them through the release's own
  parsers. Setting them is OWNER.
* Existing stops that must be preserved: campaign loss halt (default ceiling $5), consecutive-loss
  stop, daily realised loss $5 in the persistent mode, account exposure cap, post-only refusal at
  `_order_fault` and `may_submit`, stop at 270 s, window-order cap and abort limits.

## 4. Sequence to an approvable package

1. Receive revision 3 (age recipient published; see `transfer/AGE_RECIPIENT.md`). Verify ZIP SHA-256
   `57f08e0d…1287`, SHA256SUMS and README; extract into a private workspace.
2. Port the combined adapter, sizing, maker-proof diff and acceptance tests onto 1dbe8228 as one
   signed commit on a second isolated branch. Review items from #251: durable per-window gross
   ceiling across all paths (risk-reducing, restarts, retries, replacements), no reuse after ambiguous
   or empty IOC, exact price/quantity maker proof, fee-inclusive reservations, terminal reconciliation,
   maker-only with IOC unreachable, residual-only partial hedges, per-fill fee rounding, restart after
   fee correction, durable all-orders limit with a reserved completion slot, holds for terminal
   contradictions, unknown orders and reused execution ids.
3. Full regression on that exact SHA from a clean checkout (the research-port run is in progress and
   is a separate result), both admission graders, disarmed offline preflight with the proposed lane
   variables and `--propose-open-qty 0.5`.
4. Generate the arming package offline for the owner's three window starts; validate; hand the JSON to
   the owner privately. Report SHA, parent, signature, suite commands, counts, failures, configuration
   fingerprint.
5. OWNER: fee verification on the venue, fresh preflight, set variables, arm, observe, disarm. Zero
   open orders before and after.

## 5. Measurement plan for the three windows

Per send: timestamp, side, price, quantity, touch and visible queue at send, Chainlink move since
window open (the entry gate from `ENTRY_FEATURES.md`: no favorite-side entry when ≥ 3 bps toward it).
Per fill: time in queue, printed volume at the level between send and fill (queue share), reference
move over the next 30 s (adverse selection), fee and rebate as booked. Per window: gross spent both
sides, pairs completed and their cost, residual at close, settlement, commission total. Compare queue
share with the paper lanes to pick `fill_share` for the simulator; compare adverse selection with the
replay's assumption of none.

## 6. Provisional schedule

The 10:30 / 10:35 / 10:40 ET Jan 1 starts have lapsed. New starts are OWNER's call after step 4.
