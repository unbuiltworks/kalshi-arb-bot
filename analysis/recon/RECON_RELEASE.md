# Publisher reconciliation release (OFFLINE build, not deployed)

## Update 2026-12-12: settlement evidence and unbooked-loss booking
- **New code SHA: d10c5eb396e64b4468a5492f400a5e5f0dc2d778** (on top of 369b2738; this file is a
  docs-only commit after it). Nothing deployed, booked or posted; no variable read or set.
- New variables (names only, both default OFF):
  - `L5_ACCOUNT_SETTLEMENT_EVIDENCE` — owner JSON list. Entry fields: `id, market,
    winning_outcome` (YES/UP or NO/DOWN), `venue_status` (must be `MARKET_STATUS_RESOLVED`),
    `result_usd` (exact value), `evidence_sha256` (holdings evidence), `who, why, when_utc`.
  - `L5_ACCOUNT_SETTLEMENT_EVIDENCE_SHA256` — its pin (`apply_list_sha256`, as the raise path).
- `apply_env_settlements()`: only for markets the journal reserves as
  SETTLEMENT_UNKNOWN_WORST_CASE (VENUE_INCOMPLETE, reason SETTLEMENT_VALUE_UNKNOWN only, no
  sells), not held, not already carrying a RESULT. Appends a RESULT of
  `up_qty*v + dn_qty*(1-v) - cost - fees`, which replaces the worst case. Refuses on hash mismatch,
  holdings-evidence mismatch (the refusal logs `evidence_sha256`, `held` and `exact_result_usd`, so
  the list can be pinned), `result_usd` not within 0.005 of the exact value, a journal resolution
  row naming another outcome, status not RESOLVED. A lowering result counts at once; a release
  counts only while the pin is set. Emits `L5_ACCOUNT_SETTLEMENT_EVIDENCE_APPLIED/_REFUSED`.
  The exact value can never be below the matched-quantity worst case, so versus the reserve it can
  only release; versus a booked figure (booked without a settlement value) it can lower it.
  **The publisher does not fetch the venue's public market endpoint**: outcome and status are
  owner-listed and hash-pinned (that fetch was left out as non-trivial in the publisher loop).
- Lower path (`L5_ACCOUNT_CORRECTION_APPLY`): an entry may add `"from_booked_usd": "UNBOOKED"` to
  book an unbooked market. Accepted only for a loss (`result_usd <= 0`), equal (0.005) to the
  complete venue result, open positions known, not held, settled. E.g. zhavit-sukiho −1.8438. Moves
  reserve → realized (headroom unchanged). Entries without the field behave exactly as before.
- Report only: `L5_ACCOUNT_RESERVE_ITEMS` rows for worst-case reserves now carry `up_qty, dn_qty,
  cost, fees`; new `L5_ACCOUNT_REWARD_ATTRIBUTION` line (when the alert is open) lists each
  unmatched positive TRANSFER (date, amount) and every earnings row (date, program, status,
  amount); no ids. The alert figure is now shown to the cent. The 10.8199999999999998 is not a
  float in our code (all Decimal from strings): it comes from a venue-served float-formatted
  amount string; the exact value stays in the attribution line.
- Tests: `tests/test_l5_account_settlement_evidence.py` (14). Suites journal, venue_basis,
  correction_apply/raise, image_closure, journal_refresh: 317 run, 316 passed, 1 known
  environmental failure (`test_removing_any_closure_module_fails_the_check`). All 39 test files
  importing the journal/venue-basis modules (other than image-closure): 431 passed.

Branch `dev/l5-publisher-recon-release`, from 2ea91135d0c407a63ed6d0842f892ff5d234f11f
(deployed in becc8d8a, report-only).

- Code SHA: **223ca399d29faf2dfb3fbc838d5076d91e2c66e0** (this file and RAISE_CANDIDATES.md are a
  docs-only commit on top; the branch head is the SHA to approve, see the report).
- Commits over 2ea91135:
  1. 287854859 cherry-pick of bc247cef19f5d3ca7dd03d350d354712c0459e0e (journal sale handling:
     `sale_ledger()`, reconcile_cash reads markets with closing sales, fail-closed). Applied cleanly
     (the venue-basis parts of bc247cef were already in 2ea91135).
  2. 223ca399d RAISE path and cash-unreadable slug logging.

Nothing deployed, no variable read or set, nothing booked or posted.

## Diff summary
- `src/l5_account_journal.py`
  - `sale_ledger()` + reconcile_cash sale handling (from bc247cef).
  - `apply_env_raises()` (new): default off. Reads `L5_ACCOUNT_CORRECTION_RAISE` (JSON list) and
    `L5_ACCOUNT_CORRECTION_RAISE_SHA256` (sha256 of the list's canonical JSON, same function as the
    lower path: `apply_list_sha256`). Entry fields: `id, market, from_booked_usd` (decimal string or
    `UNBOOKED`), `to_venue_usd, evidence_sha256, who, why, when_utc`.
    All or nothing; refuses on: missing either variable, hash mismatch, malformed list, repeated
    id/market, unreadable amounts, not a raise, journal corrupt, open positions unknown, market
    already has a RESULT, market not venue-verified, **market not settled** (still held at the venue,
    or neither ledger-retired nor venue-resolved; outcome-independent arithmetic alone is not
    settlement), **evidence sha256 mismatch** (the refusal returns the sha the journal shows),
    **venue result not within 0.005 of `to_venue_usd`**, booked figure not the listed `from`.
    Venue basis comes from the journal's completed walk (`VBR.build` over the journal, as the lower
    path). DEFERRED until the journal has a complete pass. Appends `kind=RESULT` to the same
    hash-chained `corrections.jsonl` with `raise_list_sha256` and `evidence_sha256`; idempotent by
    id; result carries `before_after` per market (booked before, result after, venue, delta).
  - `raise_evidence()`: sha256 over {market, venue_pnl, yes_value, outcome_independent, fills, sells,
    sorted fill ids}. Ids are hashed, never logged.
  - `active_corrections(..., raise_pins)`: a raise RESULT counts as approved only while the pin it was
    appended under is still set. Everything else unchanged (lowering counts at once; other raises
    still need `L5_ACCOUNT_CORRECTIONS_APPROVED`).
  - `step()`: runs the raise path once per process after the lower path, with the store's open
    positions; emits `L5_ACCOUNT_CORRECTION_RAISE_APPLIED` / `_REFUSED`. The snapshot fingerprint
    includes the pin.
  - `L5_ACCOUNT_SNAPSHOT` log line now carries `cash_unevaluated_market` (slug only) and
    `cash_unevaluated_sale_reason` when the cash identity is not evaluated for a market.
  - The raise only changes the journal figures; it reaches trading authorisation only through the
    existing sealed snapshot. No limit, ceiling or reserve of an unsettled market is touched.
- `tests/test_l5_account_correction_raise.py` (10 tests), `tests/test_l5_account_journal_sales.py`
  (from bc247cef).
- No new module: `deploy/l5_pmus_live/Dockerfile` already copies `src/l5_account_journal.py`.

## Variables (names only)
- `L5_ACCOUNT_CORRECTION_RAISE` — the owner-listed JSON list (unset = OFF).
- `L5_ACCOUNT_CORRECTION_RAISE_SHA256` — its pin.
- Unchanged: `L5_ACCOUNT_CORRECTION_APPLY`, `L5_ACCOUNT_CORRECTION_APPLY_SHA256`,
  `L5_ACCOUNT_CORRECTIONS_APPROVED`.

## Hash-pin procedure
1. Deploy this SHA report-only with the raise variables unset (owner approval for the exact SHA).
2. Wait for a complete journal pass. To obtain each market's evidence sha256, set a one-entry list
   with a placeholder `evidence_sha256` and its pin: the boot run refuses with
   `RAISE_EVIDENCE_SHA256_MISMATCH` and logs `evidence_sha256` and `venue_usd` for that market,
   appending nothing. (Alternatively compute `raise_evidence()` offline over the journal.)
3. Fill the list (RAISE_CANDIDATES.md), compute `sha256(canonical_json(list))`
   (`src.l5_account_journal.apply_list_sha256`), and give the owner the list and the hash.
4. Only after the owner's approval in their own words: set both variables and restart. Expect
   `L5_ACCOUNT_CORRECTION_RAISE_APPLIED` with before/after, then the next `L5_ACCOUNT_SNAPSHOT`.
5. Keep both variables set: the raise counts only while the pin is set.

## Rollback
- Soft: unset `L5_ACCOUNT_CORRECTION_RAISE` and `_SHA256` and restart; appended raise RESULTs stay in
  the chain but stop counting (figures return to pre-raise).
- Full: redeploy 2ea91135d0c407a63ed6d0842f892ff5d234f11f. 2ea91135 reads the extra fields as plain
  RESULT entries; an upward RESULT there counts only if `L5_ACCOUNT_CORRECTIONS_APPROVED` covers it,
  so the raises stop counting there too. The chain stays valid (nothing edited or removed).

## Expected headroom (lifetime, ceiling 85; from VENUE_EVIDENCE, not re-measured)
| scenario | conservative | headroom |
|---|---|---|
| now | -94.1821 | -9.1821 |
| list 1 (UTR +5.00, Valorant +5.70) | -83.4821 | **about +1.52** |
| list 1 + list 2 (+17.3671 total) | -76.8150 | **about +8.19** |

List 2 as written cannot all be pinned: 20 of the 30 items have no slug or no exact from/to in the
evidence, and unbooked 11-16 items without a venue resolution row will be refused as unsettled.

## Blockers that remain
- `EQUITY_BASELINE:EQUITY_TRANSFERS_NOT_ESTABLISHED` (flapped; transfers not established).
- `REWARD_TRANSFER_ATTRIBUTION_OPEN` 10.82 alert (reward attribution).
- 28 Nov-16 windows (plus zhavit-sukiho): SETTLEMENT_UNKNOWN_WORST_CASE reserve (-6.32 incl. -4.48
  for the 28) until the venue shows settlement.
- Cash identity: still unproven on production data. bc247cef reads sales; if the market fails the
  lot walk, its slug and sale reason are now logged.
- 28 UNBOOKED (D1) + 2 BOOKED_TOO_OPTIMISTIC reserves: booking moves them reserve→realized only.

## Will it reach RECONCILED?
RECONCILED needs the cash identity evaluated and closing, no reasons, **no reserve (<0) and no
alerts** (`status = UNRECONCILED if reasons else RESERVED if reserve<0 or alerts else RECONCILED`).
Once the unreadable market is readable and the other reasons are gone, the current code moves to
**RESERVED, not RECONCILED**, while the SETTLEMENT_UNKNOWN reserve and the reward-attribution
alert stand (and a cash shortfall would add a reserve). RECONCILED is reachable only after those
also clear.

## Tests (offline, this worktree)
317 run: 316 passed, 1 failed. Suites: correction_raise, correction_apply, account_journal,
journal_sales, journal_dry_run, venue_basis, live_runner_graft, pmus_live_image_closure,
journal_refresh_pass, journal_refresh_adversarial. The failure,
`test_l5_pmus_live_image_closure::test_removing_any_closure_module_fails_the_check`, fails the same
way on 2ea91135 in this sandbox (`/usr/lib/python3/dist-packages/_distutils_hack` path is outside
the temp dir): environmental, not this change.
