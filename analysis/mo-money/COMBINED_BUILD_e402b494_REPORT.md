# BTC5m MO MONEY micro-probe: combined build e402b494 (offline report)

Date: 2027-01-01. Engineering only. Nothing deployed, previewed, armed or sent. No real orders.
This page holds digests, counts and scripted-simulation figures only: no private source, keys,
addresses or wallet rows. The combined source itself is NOT in the public repository.

## 1. Revision 3 (owner issue #251, comment 8284160295)

| item | value |
|---|---|
| ciphertext SHA-256 | 264742ba… (matched the posted digest) |
| ZIP SHA-256 | 57f08e0d… (matched the posted digest) |
| entries | 41 files, all paths safe, `SHA256SUMS` OK |
| protocol against parent 1dbe8228 | ALL PASS (verify_checkout 10/10 blobs; paper 38 OK; root 58 OK; segregated 14 OK; stage 9 OK; check_upstream 35 passed; join/conflicts/stress exit 0; maker reproduce: stock accepted 76/90 invalid controls, patched 0/90, controls 4/4) |
| protocol against the combined checkout e402b494 | see section 5 |

## 2. The combined build (private, local branch `local/l5-btc5m-mo-money-combined`)

| item | value |
|---|---|
| commit | `e402b494718d58abef0e2669ef27c6d1d2e250a0` |
| parent | `1dbe822856da7f92b49d0ac456d97b9a36beedb3` (the verified tree) |
| signature | SSH ed25519, namespace `git`, hash sha512; key `SHA256:32dP45eSMmVSt/G/CGvcxl/P+MO3Nwj9xeTh/GSA2wc` (the session signing key `…IKy87HxSEheG8vEPhSs9u2KZCtVErAQfpmprtUJCZ2w7`); verified independently in Python (ed25519 over the SSHSIG message of the commit payload) |
| diffstat | 50 files, +5109 / −9 (the live image Dockerfile now ships the profile module) |
| private tree | `private/btc5m_combined/` = the 41 revision 3 files byte for byte (`sha256sum -c SHA256SUMS` OK in a clean checkout) |
| maker-proof patch | applied to `src/l5_preview_gate.py`, `src/l5_pmus_transport.py` (clean, fuzz 0) |
| profile | `src/l5_btc5m_mo_money_profile.py`, table fingerprint `f29a57e13beb1fb6764e583d5e0d23736dbe91a88eccf9909133b545ce6d2117` |
| transfer | git bundle `l5-btc5m-mo-money-combined-e402b494.bundle` (103,599 bytes), SHA-256 `22e4555ef029e33c6265d1c851794ac55b0a0abbbefce2ef521246a4756455ca`, held in the session scratchpad; NOT pushed |

Profile `10x3` (binds only with `L5_BTC5M_MO_MONEY_PROFILE=10x3`; any other value fails closed by name):
$10.00 cumulative gross a window, $30.00 over the campaign, 30 submissions a window, one resting
order, no new risk after 210 s, no cover after 270 s, reconcile by 295 s, $0.40 unmatched, $0.50
window loss, $0.50 campaign loss, $4.00 daily, pair ceiling 0.73, entry ceiling 0.50, 1.00 clip,
15 a side, $0.01 fee reserve. The proposer's params must fit it (the research defaults are refused
as `PROFILE_PARAMS:PAIR_CEILING_MAX`); the guard chain sizes down or refuses; the final send boundary
re-judges every order against the durable rows; the trace carries the figures and the 3-bps chase
observation, which is observational only and gates nothing. With the profile unset the research path
is unchanged. The global stage parser, the loss stops and the research-selector refusals are untouched:
the selector is still in `OPEN_EXPERIMENTS` and package validation, readiness, the arm boundary and
the Session preflight all refuse it as `BTC5M_RESEARCH_ONLY`.

Key sizing fact: one contract at 0.40 plus the $0.01 fee is $0.41, above the $0.40 unmatched
limit, so entries are sized down (0.78 at 0.50 = $0.40 exactly; 1.00 at 0.33 = $0.34).

## 3. Separate admission path

`tests/l5_btc5m_mo_money_admission.py` and `scripts/l5_btc5m_mo_money_admission.py` (offline; exit 1
unless every line passes). Eleven scripted single-window scenarios, a three-window campaign on the
multi-window driver, two independent graders (A: the profile's figures over the durable rows; B: the
review's segregated viability model loaded from the private tree) and the disarmed preflight.

Own lane set (lane digest `ed1566a88e776ad1c1acd4aba0e9e388d61eb7f83c144052ee1d07c51ee00ed1`):

| line | verdict | submissions / fills | gross | worst | unmatched |
|---|---|---|---|---|---|
| mm_a entry and lock | PASS | 2 / 2 | 0.72 | +0.28 | 0 |
| mm_b one-way loss | PASS | 1 / 1 | 0.33 | −0.33 | 0.33 |
| mm_c quiet book | PASS | 0 / 0 | 0 | 0 | 0 |
| mm_d signal after 210 s | PASS | 0 / 0 | 0 | 0 | 0 |
| mm_e cover cutoff 270 s | PASS | 1 / 1 | 0.33 | −0.33 | 0.33 |
| mm_f post-only rejected | PASS | 4 / 0 | 0 | 0 | 0 |
| mm_g partial fill | PASS | 2 / 2 | 0.144 | +0.056 | 0 |
| mm_h restart | PASS | 2 / 2 | 0.72 | +0.28 | 0 |
| mm_i stale book | PASS | 2 / 2 | 0.72 | +0.28 | 0 |
| mm_j fee 0.02 | PASS | 3 / 2 | 0.65 | +0.35 | 0 |
| mm_k re-price churn | PASS | 6 / 0 | 0 | 0 | 0 |
| mm_l three windows | PASS | 1 / 1 each | 0.14 each | −0.14 each, campaign −0.42 ≤ 0.50 | 0.14 |
| disarmed preflight | refused by name: `readiness:open_experiment:BTC5M_RESEARCH_ONLY:L5_BTC5M_MO_MONEY`, transport not armed, 0 sent | | | | |

Grader B: every window `SNAPSHOT_IN_BOUNDS`; the one named divergence is `B_FEE_ABOVE_RESERVE` in
mm_j, where the scenario's $0.02 fee exceeds the review model's $0.01 reserve by design.

Exact package set (section 6) laid over the lane fixture, `--skip-campaign`: the eleven single-window
lines PASS and the disarmed preflight refuses by name (lane digest
`ee1f33e0cfccd2dd23abc79dbeac5fb329577b2535d8e19afb24814b049207a3`). The campaign line cannot run on a
package issued for other windows (the scripted driver's clock is the fixture's), so it is reported
`NOT_RUN`, not hidden. Every figure above is a scripted simulation; it grants nothing.

## 4. Tests

| module | result |
|---|---|
| tests/test_l5_btc5m_mo_money_profile.py | 16 passed |
| tests/test_l5_btc5m_mo_money_admission.py | 11 passed |
| MO MONEY policy/pure/executor/paper + experiment policy + stage limits | 209 passed together with the two above |

## 5. Full regression on the clean checkout of e402b494

Clean detached checkout of `e402b494718d58abef0e2669ef27c6d1d2e250a0` (0 dirty entries, private
`SHA256SUMS` OK). Commands: `python3 -m pytest -q -p no:cacheprovider $(ls tests/test_*btc5m*.py tests/test_*fee*.py)`
(serial) and `python3 -m pytest -q -p no:cacheprovider -n 3 tests/` (parallel).

| suite | tree | result |
|---|---|---|
| serial BTC5m + fees | parent 1dbe8228 | 2 failed, 13105 passed, 112 skipped, 1 xfailed (1:09:07) |
| serial BTC5m + fees | **e402b494** | **92 failed, 13042 passed, 112 skipped, 1 xfailed (1:37:58, run beside the parallel suite)** |
| parallel full | parent 1dbe8228 | 32 failed, 35451 passed, 146 skipped, 2 xfailed, 14 errors (0:35:24); all 46 fail identically on 9bd68df |
| parallel full | f8432362 (e402b494 minus the one Dockerfile line) | 124 failed, 35386 passed, 146 skipped, 2 xfailed, 14 errors (0:41:52) |
| parallel full | **e402b494** | **122 failed, 35388 passed, 146 skipped, 2 xfailed, 14 errors (0:36:34)**; run 1 was stopped by the 90-minute run limit at 99% and rerun |

Serial e402b494 accounting: the 92 failures are exactly the 90 maker-proof collisions (section 7, item 2)
plus the 2 pre-existing position-cycle admission tests (`test_l5_btc5m_cycle_admission.py::test_all_six_capabilities_on_exact_package`,
`test_l5_btc5m_first_check.py::test_first_check_admission`, failing since 2fe9d1f9b). Passed count check:
13105 − 90 + 27 new tests (16 profile + 11 admission) = 13042.

Parallel e402b494 accounting: 122 + 14 = 136 ids = the parent's 46 (all still failing, none new among them) + the same 90 maker-proof collisions; nothing else. Passed count check: 35451 − 90 + 27 new = 35388.

Parallel f8432362 accounting: 124 + 14 = 138 ids = the parent's 46 + 92 new; the 92 new = the 90 maker-proof
collisions + 2 image-closure tests that demanded the profile module in the live image (fixed in e402b494 by
one Dockerfile `COPY` line; both pass there). Attribution run: the 90 pass on f8432362 with only the two
maker-patched files reverted to the parent (90 passed, 0:00:35).

Revision 3 protocol on the combined checkout: `SHA256SUMS` OK; verify_checkout 10/10; paper 38 OK; root 58 OK;
segregated 14 OK; stage 9 OK; check_upstream 35; join/conflicts/stress exit 0. `maker/reproduce.py` exits 1 by
design (it pins the STOCK blob ids and the combined tree carries the patch); the review's own audit run
directly on the combined tree gives `patched invalid responses accepted 0 of 90, valid controls 4/4, scope
controls 4/4`, byte-identical to the review's pinned `patched.log`.

## 6. Three fresh windows (NOT approved, NOT armed)

Built offline from the clean checkout of e402b494 with `scripts/l5_btc5m_arming_package.py` (self-validation
`ok`, no failures). Package held in the session scratchpad (`pkg_final/package.json`, SHA-256
`2ad22cdfe762895f8e4bd6966238546d94fb49c0914e783062687838e6752728`; campaign document SHA-256
`aab23da4855c02192841a2fd6f476e3791d48b9bb776d2045658074c84db5b2c`). Nothing was staged, approved or armed.

| field | value |
|---|---|
| windows (UTC) | 2027-01-01 18:30, 18:35, 18:40 (three consecutive 5-minute markets) |
| hard expiry | 2027-01-01 18:45:00Z (`--hard-expiry`, owner-authorized end) |
| stage | 0.5x3: 0.50 contracts a side, maker only, taker completion NO, overlap disabled |
| stops carried by the package | unmatched 0.40, window loss 0.50, campaign loss 0.50, daily 4.00, exposure (at once) 1.00 a market |
| release pin | e402b494718d58abef0e2669ef27c6d1d2e250a0 |
| campaign id | btc5m-mm-probe-20270101-1830z |

The owner's three limits are carried twice: by the package documents (unmatched 0.40, window 0.50, campaign
0.50) and by the profile table (`10x3`, the same three plus the $10 cumulative gross a window). The package
tool refuses a research selector in its arm set, so the MO MONEY lane variables (`L5_BTC5M_MO_MONEY=ON`,
`L5_BTC5M_MO_MONEY_PROFILE=10x3`, the params JSON) are NOT in the package; they travel as the separate lane
set whose digest is `ee1f33e0…` (section 3), and the admission runner was given both together.

Regeneration: the probe document may not be issued more than two hours before the first window and the
approval more than four, so a package for any other three windows is rebuilt in seconds with the same
command and new `--window-starts`/`--hard-expiry`/`--campaign-id`, `--deployment` set to the owner's real
L5_DEPLOYMENT_ID and `--day-realized-usd` set to the owner's real figure for the day (0 here, synthetic).
The `--winwin-phased 2 --two-sided-open --accumulation-all` flags are needed only because the win-win
readiness row demands the ACCUMULATE strategy in the envelope when the win-win seed is on; the MO MONEY
proposer sits on that set step. NOTE: armed WITHOUT the MO MONEY lane variables this package would run
the stock win-win seed with accumulation, not the probe.

## 7. Blockers and owner decisions

1. **The selector is still research-only.** Every real boundary refuses `L5_BTC5M_MO_MONEY` as
   `BTC5M_RESEARCH_ONLY` (package validation, readiness, the arm boundary, the Session preflight; the
   disarmed preflight in the admission set proves it on this lane). The three windows cannot run on the
   probe until the owner decides, in their own words and for an exact SHA, to take the selector out of
   `OPEN_EXPERIMENTS`. That code change was NOT made here.
2. **The maker-proof patch fails 90 existing tests.** They all pass on the same tree with only the patch
   reverted (attribution run: 90 passed). They are tests whose venue doubles echo the bare request
   (`{"order": request}`), which the patch refuses by design as "maker proof missing": it requires a
   literal `participateDontInitiate: true`, state NEW/PENDING_NEW, side/intent, and quantity, cumQuantity
   0 and leavesQuantity consistency on the echoed order. Modules: independent_review3 (25), recovery_wire
   (24), order_boundary (19), fast_pair (16), independent_final (3), stability_backoff, fast_history,
   cycle_prewire_abort (1 each). Owner/Codex decision: update those doubles to echo the proof fields, or
   ship the patch knowing these 90 encode the stock behaviour. I changed none of them.
3. **Pre-existing failures inherited from the parent.** 32 failed + 14 errors on 1dbe8228 fail
   identically on its parent 9bd68df (serial rerun of the same 46 ids on both: identical lists). They are
   unrelated to this build (gemini/pmus handoff fixtures, image closure, lineage checks, the two
   position-cycle admission tests that fail since 2fe9d1f9b).
4. **No private destination.** The repository is public and revision 3's protocol forbids committing its
   files there, so the combined commit stays local. The signed bundle (section 2) is ready; I need a
   private remote the session may push to, or an `age` recipient of the owner's to encrypt the bundle to.
   (My own recipient `age1e8s6gypqw6c2pfc60fc6h3vwt2cysq2yw605aq6sq96xehp2u32q60795z` only lets others
   send TO this session.)
5. **Grader B fee reserve.** The review model reserves $0.01 of fee a lot; the profile reserves the same
   but the admission set also exercises a $0.02 fee, where grader B names `B_FEE_ABOVE_RESERVE`. If the
   venue fee can exceed $0.01 on a 1.00 lot, the model's reserve is the one to revisit.
