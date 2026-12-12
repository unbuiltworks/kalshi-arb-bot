# BTC5m profit A/B/C: iteration plan after a 24-window campaign on 531a4aad

Procedure only. Nothing here authorises a campaign. **Every campaign needs the owner's explicit approval, in the owner's own words, for an exact SHA, T0, hard expiry and limits. There is no automatic relaunch:** the lane does not repeat itself after completion or a crash, nothing here schedules one, and the chained successor handover stays OFF.

## 1. Timeline (targets measured from the hard expiry X)

| step | target | done when |
|---|---|---|
| 1. Confirm the end | X + 5 min | `L5_BTC5M_CAMPAIGN_ENDED` or a terminal halt (hard expiry, `CAMPAIGN_LOSS_EXHAUSTED`, consecutive-loss stop); no later STEP with `placed`; watchdog sweep `open_orders` 0 |
| 2. Settlement audit (publisher venue walk) | X + 30 min | every window has publisher `L5_LIVE_SETTLED` with `VENUE_SETTLEMENT_PX` / `MARKET_STATE_EXPIRED`; lane ledger agrees within 0.005; positions redeemed; missing windows listed by slug (do not proceed with any missing) |
| 3. Campaign report | X + 40 min | `tools/run_report.sh <raw_dir> report.md` on read-only get-logs slices (lane STEP/CLOSE/SETTLE_RECON, T0−5 to X+15, 35-min slices; publisher settled/credited lines). Commit only the report |
| 4. Decision memo | X + 60 min | §2 applied, with the per-arm and per-cell tables and the fresh-check figures |
| 5. Next package | X + 75 min | the successor command (§3) dry-run with `ok: true`, kept in scratch, waiting for approval |
| 6. Earliest next T0 | approval + 30 min | owner approval received; deploy sequence of `CAMPAIGN_531a4aad.md` §7 |

## 2. What decides continue, adjust or stop (settled evidence only)

Labels: settled = venue settlement. Rewards and rebates count only when credited. 24 windows (8 per arm, 4 per cell) cannot separate the arms; P&L alone is never a reason to continue or stop.

**Stop** (no successor) if any of:
* an execution defect: a non-maker fill, an order outside the approved windows or slugs, a cap exceeded, an UNCERTAIN order that does not reconcile, a boot or first-STEP config mismatch, `UPSIDE_SPEND` anywhere;
* the settlement audit fails or a window cannot be settled;
* headroom below the reduced minimum (`H − E − R − 0.50 < 0.15`) or snapshot not RECONCILED;
* cumulative settled net across A/B/C campaigns on this SHA ≤ −(sum of approved campaign budgets) / 2, i.e. losses running at half the budget or worse.

**Continue unchanged** (same SHA, same package) if execution was clean and the audit passed.

**Adjust** (each a separate owner decision; parameters already in the package only, no new variants, no raised limit, no taker):
* **arm weights:** drop an arm (rotation over the remaining two) only after a pre-registered rule over pooled settled windows across campaigns: the arm's mean settled net per window is below the best arm's by more than 2 standard errors with ≥ 24 settled windows per arm;
* **clip** within existing limits (≤ 0.05; never above);
* **FCV** fixed (`ON` or `OFF`) or `ALTERNATE`;
* **budget:** full ↔ reduced per headroom (`CAMPAIGN_531a4aad.md` §11).

## 3. Successor package (ready to generate)

`CAMPAIGN_531a4aad.md` §2 command with a **new** campaign id (`btc5m-pabc24-<date>-<HHMM>z`, `pabc24r-` if reduced), new T0 ≥ approval + 30 min, hard expiry T0 + 120 min, fresh `--day-realized-usd`, and any approved adjustment from §2. The generator makes fresh nonces; never reuse a document. Variable set = §3 of that file, updated only by the approved adjustment.

## 4. Fresh checks, every time (none carried over)

1. Snapshot RECONCILED, fresh, hash-valid; quote `sequence` and `content_sha256`.
2. Headroom: full `H ≥ 2.50 + E + R`; reduced `L = H − E − R − 0.50 ≥ 0.15`.
3. Reconciliation: no UNCERTAIN order, no foreign/unreconciled exposure, 0 open orders.
4. Watchdog: sweep after it is set to the new hard expiry: `halt` null, `open_orders` 0, registries OK.
5. Ceiling 100 on publisher and lane.
6. Previous campaign's settlement audit complete (§1 step 2).
7. Variable set: §3C/§3E names and values against the e98e399a snapshot; nothing left over from another campaign.
8. Suite: if the SHA changed, no new failures against the 43-id baseline; otherwise the earlier result stands.

## 5. Handover record (post only when asked)

Campaign id and SHA; windows run and settled; per-arm and per-cell report tables; stop reason; the fresh-check figures; the proposed successor command with nonces redacted. Nothing is armed until the owner approves.
