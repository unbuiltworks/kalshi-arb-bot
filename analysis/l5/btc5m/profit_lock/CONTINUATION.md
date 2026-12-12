# BTC5m profit A/B/C: continuation after a 24-window campaign (procedure only)

Nothing here authorizes a next campaign. Every continuation, stop or adjustment needs the owner's own words, naming an exact SHA, T0, hard expiry and limits. **No automatic relaunch:**
* the lane does not repeat itself after completion or a crash (money-moving sessions fail closed);
* nothing in this procedure schedules one;
* the chained successor handover is not in the release and stays **OFF** unless the owner separately approves it for an exact SHA.

## 1. Within minutes of completion (prepare, do not apply)

1. **Confirm it ended.** Look for `L5_BTC5M_CAMPAIGN_ENDED`, or a terminal halt (`CAMPAIGN_LOSS_EXHAUSTED` / `CONSECUTIVE_LOSS_STOP` / hard expiry), and then no further `L5_BTC5M_STEP` lines with `placed` non-empty.
2. **Pull the logs** with read-only get-logs, in 30-minute slices covering T0−5 min to hard expiry + 15 min:
   * the lane's STEP, CLOSE and SETTLE_RECON lines;
   * the publisher's `L5_LIVE_SETTLED` and any `L5_REWARD_CREDITED` / `L5_REBATE_CREDITED` lines.
3. **Run the report:** `python3 analysis/l5/btc5m/profit_lock/campaign_report.py <slices…> > report.md`. Ids are sanitized on read, so the report can be committed. Raw logs are never committed.
4. **Draft the successor package.** Choose `PACKAGE_FULL.md` or `PACKAGE_REDUCED.md` according to §2.1. Run the exact generator command with:
   * a **new** campaign id, `btc5m-pabc24-<date>-<HHMM>z` (or `pabc24r-` for reduced);
   * a new T0 and hard expiry = T0 + 120 min;
   * a fresh `--day-realized-usd`;
   * fresh nonces, which the generator makes.

   Keep the output local or in a scratch directory. It is not applied until the owner approves.

## 2. Fresh checks (all required; none is carried over from the previous campaign)

1. **Headroom:**
   * full package: H ≥ 2.50 + E + R;
   * reduced package: L = H − E − R − 0.50, with L ≥ 0.15.

   Use a fresh RECONCILED snapshot, and quote its sequence and content_sha256.
2. **Reconciliation:** no UNCERTAIN order, no foreign or unreconciled exposure, and **zero open orders** on the account.
3. **Watchdog:** a fresh `L5_WATCHDOG_SWEEP` after the watchdog is set to the new hard expiry, showing `halt` null. The pre-arm watchdog gate re-checks this at lane boot.
4. **Settlement audit of the previous campaign:**
   * every window has a venue settlement (`VENUE_SETTLEMENT_PX`, `MARKET_STATE_EXPIRED`), and the lane ledger agrees within 0.005;
   * all remaining positions are redeemed or settled;
   * rewards and rebates are stated as credited or "unconfirmed".
5. **Variable set:** PACKAGE_FULL §3C/§3D still hold. Compare names and values against the e98e399a snapshot. No variable from any other campaign may remain.
6. **Suite:** if the code changed, no new failures against the 43-id baseline. If the SHA is the same, the previous result stands.

## 3. Decision criteria (each needs owner authorization)

**Stop** (recommend stopping, and do not prepare a successor) if any of these holds:
* an execution defect: a non-maker fill, an order outside the approved windows, a cap exceeded, an UNSETTLED/UNCERTAIN order that does not reconcile, a boot config mismatch, or UPSIDE_SPEND appearing anywhere;
* the settlement audit fails;
* headroom is below the reduced minimum (L < 0.15).

**Continue unchanged** (same SHA, same package type) if execution was clean and the audit passed. Small-sample P&L is **not** a reason to continue or to stop: 24 windows cannot distinguish the arms.

**Adjust.** Only these adjustments are allowed, and each is a separate owner decision:
* full to reduced, when headroom fell;
* reduced to full, when H ≥ 2.50 + E + R;
* fix FCV to one value (PREARM_VERIFICATION §2);
* drop an arm only after a pre-registered criterion over accumulated settled windows across campaigns.

No new strategy variants, no raised limits, and no taker activation.

## 4. Handover record

For the owner, write:
* the campaign id and SHA;
* the windows run and settled;
* the per-arm report table and the stop reason;
* the four fresh-check results with figures;
* the proposed successor command, with placeholders filled and nonces redacted.

Post it only when asked. Nothing is armed until the owner approves.
