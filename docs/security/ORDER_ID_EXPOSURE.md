# Order-id exposure in committed evidence (2026-12-12)

## What was exposed

Raw venue order ids (the venue's `DV` + 10-character form) for our own
BTC5m live orders were committed in five evidence files under
`analysis/l5/btc5m/evidence/` (`live_windows_20261121.json`,
`window_1420z_orders.json`, `window_1420z_steps.jsonl`,
`window_1705z_orders.json`, `window_1705z_steps.jsonl`).

Counts, measured on `dev/l5-btc5m-accum-controller` just before the hashing
commit: **120 unique ids, 333 occurrences**. The ids are intentionally not
listed here or anywhere else.

No credentials, API keys, signatures or account numbers were found in these
files. The guard also checks for our own wallet-address-like tokens; none
were found (all `0x`+40-hex values in committed data are public third-party
wallets or public contracts, listed in the guard's allowlist).

## Branches with hashed tips

Each id is replaced by `order_token()` from
`src/l5_btc5m_capacity_report.py` (`"oid-" + sha256(id)[:8]`), stable so
placements, fills and cancels still join:

| Branch | Hashing commit |
|---|---|
| `dev/l5-btc5m-accum-controller` | `78028dc2e` |
| `dev/l5-btc5m-fcv-safety` | `0b96f700f` |
| `dev/l5-btc5m-profit-lock` | `9a59bfcd0` |
| `dev/l5-recorder-depth-trades` | `5b3937ce8` |

## What still contains raw ids

- **All git history** before those commits, on every branch that contains it.
- **About 164 other remote branch tips** that were forked from the
  affected history and were not updated.

Forward commits do not remove anything from history; anyone with read
access to the repository can still recover the raw ids.

## Risk assessment

- Order ids are **not credentials**. They cannot place, cancel or modify
  orders and do not authenticate to any venue.
- They **do reveal our activity**: a venue-side or public lookup that
  accepts order ids, or correlation with public tape, could link these
  orders (timing, price, size, side) to our account and strategy.
- Exposure is limited to readers of this repository. Severity: low, with
  an information-disclosure (strategy privacy) concern rather than a
  security breach.

## Options for full removal (each needs separate owner approval)

1. **History rewrite** (e.g. `git filter-repo` with a replace-text rule
   mapping each raw id to its `order_token`), then force-push every
   affected branch, invalidate open PRs and forks, and ask GitHub support to
   purge cached views. Disruptive to every agent and worktree.
2. **Branch deletion** of stale branch tips that still carry raw ids (does
   not clean history reachable from kept branches).
3. **Accept residual exposure** and rely on the guard to stop new leaks.

None of these has been done. A history rewrite or branch deletion requires
the owner's explicit approval in their own words; agents must not do it on
their own initiative.

## Guard now in place

- `scripts/check_no_raw_ids.py`: scans tracked files under `analysis/` and
  `data/` (gzip files decompressed) for raw venue order ids
  (`DV`+10 upper-case alphanumerics as a standalone token) and for
  `0x`+40-hex wallet-like tokens not in an explicit public allowlist
  (public third-party trade tapes under `data/traders/` and
  `data/transfer_backtest/sports_trades.jsonl.gz` are exempt from the
  wallet check, not from the order-id check). Output masks matched values.
- `tests/test_no_raw_order_ids.py`: runs the scan in pytest plus unit
  cases for the patterns.
- CI: `.github/workflows/l5-canonical-ci.yml` runs the check as its own
  step.
- Exports: `scripts/l5_btc5m_capacity_report.py --sanitize-to` and
  `analysis/l5/btc5m/replay_baseline/export_baseline.py` write only
  `sanitize()`d records; there is no raw-export path in those tools.
- Optional pre-commit hook (not installed for anyone): see the docstring of
  `scripts/check_no_raw_ids.py`.

To fix a finding: re-export through `sanitize()` or apply `order_token()` to
the id fields; never add our own identifiers to the allowlist.
