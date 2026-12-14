# Read-only account reconciliation run: campaign btc5m-armd-20261213-2335z

Status: PREPARED, NOT RUN. Needs the owner's explicit approval.

## What runs

- **Module:** `src/l5_btc5m_account_history.py` at commit `d9079fb99eaf499e295f255e56b2310e84f6823f`
  (branch `dev/l5-btc5m-account-history`, which is 2d537d1e plus this module and its tests).
- **Venue calls:** only signed GETs through `pmus_auth.ReadOnlyTransport`, which refuses anything that isn't a GET:
  - `GET /v1/account/balances` once;
  - `GET /v1/portfolio/positions` once;
  - `GET /v1/portfolio/activities` for about 1 to 3 pages, newest first, stopping once it passes 23:25Z on 2026-12-13.
- **What it never does:** place orders, cancel orders, redeploy, change variables, or change any limit or gate.
- **Output:** redacted by default (no order, trade or account ids). Exit codes: 0 = walk complete, 3 = walk truncated, 2 = flag not set.

## Where it runs (option A, recommended: no redeploy)

The module needs only files already in the lane image at 2d537d1e: `l5_cost_basis_audit`, `pmus_auth` and the transport. So it can run as a one-off inside the existing, disarmed `l5-btc5m-live` container, using the credentials that container already holds:

1. `railway ssh --project 50fb7357-e2bc-4d04-a49e-71eb5d73b0d1 --environment f3642d27-26dc-4e21-9170-bc76290c076f --service l5-btc5m-live`
2. Inside the container, write the module to `/tmp/acct/l5_btc5m_account_history.py`. Use the exact contents of the file at d9079fb9; check its sha256 against `git show d9079fb9:src/l5_btc5m_account_history.py | sha256sum`.
3. Write the provisional nets:
   `echo '{"2335":"0.0778","2340":"0.0325","2355":"0.1052","0000":"0.0788","0015":"-0.25","0020":"0.0452","0030":"-0.215"}' > /tmp/acct/prov.json`
4. Run it:
   ```
   cd /app && PYTHONPATH=/app:/tmp/acct L5_BTC5M_ACCOUNT_HISTORY=1 python -m l5_btc5m_account_history \
     --campaign-id btc5m-armd-20261213-2335z \
     --first-window 2026-12-13T23:35Z --last-window 2026-12-14T00:30Z \
     --provisional /tmp/acct/prov.json [--anchor-before <balance before 23:35Z>] \
     --out /tmp/acct/report.json
   ```
5. Copy the redacted `report.json` back to us.

The lane stays disarmed (ENVELOPE_EXPIRED, can_submit false) the whole time. The container's code and variables are not changed, and the scratch files in /tmp disappear on the next restart.

Option B: deploy d9079fb9 disarmed to the lane and run the same command. This is a money-capable service deployment, so it needs its own approval. It is not recommended just to run a read.

## Starting balance

Without `--anchor-before`, the balance identity is a tautology and proves nothing. The lane did not log its balance before 23:35Z. The owner's screenshot ($293.32 at about 00:28Z) was taken mid-campaign and cannot be the anchor. Take a balance from before 23:35Z from the venue account history, if one is available. Otherwise the run still reconciles every fill and settlement per market against the venue's realizedPnl, but the identity stays open.

## Checks on the first real run

- The settlement payout field shape comes from test fixtures, not production. Compare each market against the venue's realizedPnl column.
- The 00:30Z window settled after the campaign ended; confirm its resolution row is present.

## Approval wording (if the owner chooses option A)

"I approve a one-off read-only reconciliation run of src/l5_btc5m_account_history.py at commit d9079fb99eaf499e295f255e56b2310e84f6823f inside the existing disarmed l5-btc5m-live container, GET requests only, for campaign btc5m-armd-20261213-2335z. No redeploy, variable, order or limit changes."
