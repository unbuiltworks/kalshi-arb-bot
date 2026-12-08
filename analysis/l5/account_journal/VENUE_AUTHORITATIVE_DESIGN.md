# Venue-authoritative account loss figure (owner directive 2026-12-08, issue #251)

Status: implemented behind default-off flags. Authorizes nothing until the owner approves exact SHAs.

## 1. One figure, one publisher, identical readers

- The publisher `l5-pmus-live` computes it (`src/l5_venue_authoritative_publish.py`). It adds one key, `account_risk.venue_authoritative`, to the record lanes already read.
- It makes no new venue requests. Its inputs are the existing account journal (`L5_ACCOUNT_JOURNAL=PUBLISH`: activities and earnings, keyed by venue id) and the buying power the service already reads every 60 s (`L5_LIVE_CASH`).
- Both lanes read the block with the same byte-identical, stdlib-only module, `src/l5_venue_authoritative.py`, through `VA.from_risk(risk, now=...)`. No lane does account arithmetic of its own.

## 2. The figure

```
worst-case equity = venue buying power
                    (resting buys' holds are excluded by the venue, so open orders count at their worst case, 0)
                  + sum over markets of min(UP, DOWN) settlement payoff
                    (0 when positions are not read: a lower bound)
change            = worst-case equity - 338.3456                      (PINNED anchor 2026-11-16T00:11:52Z)
non-trade flows   = sum of classified cash rows with anchor <= t <= cash read
                    (EXTERNAL_CAPITAL, PROMOTIONAL_BONUS, INTERNAL_TRANSFER, STRATEGY_INCENTIVE)
trading only      = change - non-trade flows + register reserves (<= 0)
lifetime figure   = min(0, trading only)          gains never netted
headroom          = ceiling + lifetime figure     never above the ceiling
```

These are reported beside the figure and never raise headroom:
- incentives: rebate rows plus transfers matched to PAID earnings;
- net strategy: trading only plus incentives;
- the promotional bonus.

Per-fill fees and rebates are inside fill cash and are never read separately.

## 3. No silent netting or double counting

| Risk | Rule |
|---|---|
| The same venue row is served twice | It is counted once, by journal key. The same key with different content refuses (`CASH_ROW_KEY_CONFLICT`). |
| A reward is counted as both an earning and cash | Earnings are match evidence only. Only the transfer cash row moves the figure. |
| A lane's own unbooked losses, or the venue-basis downward diff (−8.0656), or the BTC5m lane add (−3.04), are counted again | Not added under ENFORCE. They are already spent in cash. |
| A flow appears in cash but is missing from the journal | The cash reading used is the newest one taken at or before the journal pass start (`CASH_NEWER_THAN_JOURNAL_PASS`). |
| A transfer's sign is unverified | It is taken as an inflow of its absolute size. Subtracting it lowers trading only. |

## 4. Reconciliation register

The register is `src/l5_venue_reconciliation_register.json`. It ships with the code, and its sha256 is published in the block. Each entry has a status:

| Status | Effect on the figure |
|---|---|
| `SUBSUMED_BY_VENUE_CASH` | 0, and it must be 0 |
| `OWNER_ACCEPTED` | 0, and it must be 0 |
| `RESERVED` | Its amount, which must be ≤ 0, is counted. A positive amount refuses. |
| `OPEN` | The block refuses |

Entries today:
- the 57 upper-bound rows (the ~9.69 cash-vs-ledger gap);
- the 3 owner-accepted bound rows;
- the 5 round-trip corrections;
- the ~445.21 of attestation corrections;
- the venue-basis −8.0656 and lane −3.04;
- the phantom leg in aec-testcr-afg-zim;
- the owner's 2026-11-16 pre-anchor −22.10.

All are SUBSUMED or ACCEPTED. They are ledger artifacts inside the cash measured between the two flat reads.

## 5. Fail-closed inputs

Each of the following refuses, and the block states no headroom:
- missing ceiling, or a ceiling above 85;
- corrupt journal, no complete pass, a complete pass older than 24 h, or a pass older than 30 min;
- cash not read, cash older than 300 s, or cash newer than the pass;
- unclassified, undated or unreadable cash rows;
- key conflict;
- unreadable register, or an OPEN or invalid entry;
- unreadable positions.

The reader refuses on:
- a wrong schema, a seal mismatch, or a block older than 30 s or from the future;
- a sequence that went backwards;
- a non-OK status;
- an anchor that is not the pinned one;
- a ceiling above 85, or one that disagrees with `cumulative_loss_ceiling_usd`;
- any identity failing to recompute;
- headroom ≤ 0.

The publisher swallows its own errors. A failed build publishes a REFUSED block or goes stale, so readers refuse new exposure. Cancels and completions are untouched.

## 6. The "newest rebase time" coupling is removed

- The anchor is a constant of the reader module.
- Neither module reads `ACCOUNTING_REBASES`, `cash_anchor`, `accounting_rebase_log` or any `store.state`. A test enforces this.
- Appending a rebase or anchor note to the ledger cannot change the figure or any scope. Old readers (the venue-basis report, canonical lifetime) are untouched and remain as they are when the flag is off.

## 7. Preserving the $85 ceiling and historical losses

- `AUTHORIZED_CEILING_USD = 85` is the hard cap. A published ceiling above it refuses. A lower one is honoured.
- The anchor is the owner's 2026-11-16 anchor (338.3456). The whole result since then is carried, so nothing is reset.
- The pre-anchor −22.10 stays exactly as the owner decided on 2026-11-16 (ACCEPTED entry). This change does not re-include it or remove anything further.
- Daily halt, drawdown, exposure caps, lane caps, watchdog and ceiling_allowance are all unchanged. ENFORCE replaces only the lifetime figure that the cumulative ceiling is tested on.

## 8. Today's headroom (Dec 7 fixture, test `test_dec7_fixture_exact`)

```
293.4641 - 338.3456                 = -44.8815   change
non-trade: 0 + 10 + 18.06 + 1.31    =  29.37
trading only                        = -74.2515
incentives confirmed (1.31 + 18.06) =  19.37    -> net strategy -54.8815 (bonus excluded)
headroom = 85 + (-74.2515)          =  10.7485
check: 338.3456 + 10 + 18.06 + 1.31 - 74.2515 = 293.4641
```

These figures hold only while the account is flat and buying power still reads 293.4641. Any later fill or settlement moves the figure by its exact cash.

## 9. Flags and lanes

| Flag | Where | Values |
|---|---|---|
| `L5_ACCOUNT_JOURNAL=PUBLISH` | publisher | Existing flag, required as the input |
| `L5_VENUE_AUTHORITATIVE_PUBLISH=1` | publisher | Adds the block |
| `L5_VENUE_AUTHORITATIVE` | each lane | `OFF` (default), `SHADOW` (logged beside the verdict, no effect) or `ENFORCE` (replaces the lifetime figure; every other check is unchanged) |

Under ENFORCE the canonical-lifetime path is not consulted. It would re-add the ledger-based figure.

## 10. Known limits

- New exposure placed after a cash reading is not in the figure for up to about 3 minutes: up to 60 s for the cash refresh plus up to 120 s for the journal pass. Lane exposure caps and the publisher's drawdown control cover that window.
- The block is one shared headroom. Two lanes could each act on it within one window. `L5_ACCOUNT_LANE_SHARES` and the aggregate reservation remain the tools to split it.
- INFERRED: the venue posts transfer and rebate rows in the activity feed promptly. A row posted later than the cash read it belongs to would overstate headroom by its amount until it appears.
- Unsettled funds count as 0 until they settle, which is conservative.
