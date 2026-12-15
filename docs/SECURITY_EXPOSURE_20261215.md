# Security exposure record — venue order ids in a public repository (2026-12-15)

Status: **documented for later remediation.** No history was rewritten, nothing
was force-pushed, and repository visibility and settings were not changed.
This document contains kinds and counts only — no identifiers, addresses,
balances or credentials.

Repository: `unbuiltworks/kalshi-arb-bot` — **public** (`visibility: public`,
user-owned, not a fork; GitHub REST, 2026-12-15).

## 1. What was exposed

**222 real venue order ids** (12-character upper-case alphanumeric identifiers
issued by the venue for our own production BTC5m orders of 2026-12-04),
together with the per-order side / price / quantity context that the files
carried.

| Commit | Committed (UTC) | File | Content |
|---|---|---|---|
| `cd2e86522` | 2026-12-04 16:10 | `tests/test_l5_acct_fresh_position.py` | order ids as test literals |
| `08cf9475c` | 2026-12-04 21:15 | `tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json` | the full set of 222 ids (`incidents[].orders[][0]`), file marked `_source: Production 2026-12-04, read-only` |
| `a9bd0f14c` | 2026-12-04 21:29 | `reports/l5_acct_cost_basis_block_rootcause_20261204.md` | order ids quoted in a root-cause report |

Venue order ids are **identifiers, not credentials**. On their own they do not
allow anyone to place, cancel or read orders, or to authenticate as the
account. What they disclose is linkage: anyone holding them can associate
specific venue orders (and hence, with venue-side data, fills, sizes and
timing) with this project.

### Reach (local remote-tracking refs, 2026-12-15; GitHub reports 1086 branches)

| Commit | Remote branches containing it | Tags |
|---|---|---|
| `a9bd0f14c` | 29 of 1086 | 0 (the repository has no tags and no releases) |
| `08cf9475c` | 29 of 1086 | 0 |
| `cd2e86522` | 31 of 1086 | 0 |

`origin/main` does **not** contain `08cf9475c`. The commits remain reachable on
those branches and in every clone or fork taken since 2026-12-04; that is
unchanged by the fix below and can only be changed by a history rewrite.

The repository has **one public fork** (created 2026-11-30, last pushed
2026-11-30 — i.e. before the exposure). Whether that fork, or any other clone,
has fetched the affected branches since is **not verifiable from here**.
Stars: 0. Watchers: 0.

## 2. What was done

1. `5a1d52f3` — the 222 ids were replaced one-to-one, order-preserving, by
   synthetic ids of the form `SYN000000001` in all three files. The synthetic
   ids are kept and go into the next release.
2. This change — a regression guard:
   - `tools/private_data_guard.py` — scanner over git-tracked files;
   - `tools/private_data_guard_denylist.json` — **salted SHA-256 hashes** of the
     222 leaked ids (never the ids). Any 12-character alphanumeric token in
     any tracked file is hashed and compared, so the ids cannot be re-committed
     anywhere, keyed or not, in any case;
   - `tools/private_data_guard_baseline.json` — pre-existing findings pinned as
     path + git blob sha + per-rule count (no values); see section 4;
   - `tests/test_repo_private_data_guard.py` — runs the guard over the tracked
     tree (so it runs wherever `pytest tests/` runs, including the existing CI
     workflow, with no CI change) plus unit tests of every rule;
   - `tools/git-hooks/pre-commit` — optional local hook.
     Install once per clone: `git config core.hooksPath tools/git-hooks`.

### What the guard fails on

| Rule | Meaning | Baselineable |
|---|---|---|
| `LEAKED_ID` | token whose salted hash is on the denylist | never |
| `PRIVATE_KEY_PEM` | PEM private-key block | never |
| `CREDENTIAL` | `AKIA…`, `ghp_…`/`github_pat_…`, `sk-…`, `sk-ant-…`, `xox?-…`, `AIza…`, JWTs; or a ≥20-char secret-looking literal (incl. UUID-shaped tokens such as Railway tokens) assigned to a name containing SECRET / TOKEN / PASSWORD / API_KEY / PRIVATE_KEY / ACCESS_KEY / SIGNING_KEY / MNEMONIC | yes (none exist) |
| `PRIVKEY_HEX` | 64-hex value assigned to a private-key-like name | yes (none exist) |
| `WALLET` | `0x` + 40 hex outside low-entropy test vectors | yes |
| `KEYED_ID` | real-looking value (≥15-digit number, UUID, long hex, long opaque token) under `venue_order_id`, `order_id`, `orderId`, `client_order_id`, `account`, `account_id`, `wallet`, `address`, … | yes |
| `VENUE_ID_TOKEN` | bare token with the venue order-id shape (12 upper-case alphanumerics, ≥3 digits, ≥3 letters, ≥3 alternations), with or without a key | yes |
| `PROD_EXPORT` | file with a `_source`/`source`/`environment` marker saying Production **and** a non-synthetic identifier; or a data file whose path says production / prod / account_export / fills_export and holds a non-synthetic identifier | yes |

Synthetic forms that pass: `SYN…`, `test-…`, `fake…`, `order-1`, `v-1`, `o1`,
`A1`, anything shorter than 10 characters, repeated or sequential characters
(`000…`, `1234567890…`, `0xabab…`).

What the guard skips: binary files (NUL in the first 4 KiB; there are none
today), its own denylist and baseline, and baselined files whose git blob is
unchanged. Nothing is exempt by size or directory: large and gzipped files
were scanned in full (gzip decompressed) when the baseline was written and are
rescanned whenever their content changes. Routine run: about 5 s; a full
rescan (`--full`, about 1.5 GB of tracked text) takes about 2 minutes on 4 cores.

Limits of the guard: it is shape-based. An unlabelled 64-hex private key, a
short password, or an id format it does not know will not be caught. It scans
the working tree / index, not history.

## 3. What was searched for and NOT found

Scope: all 8,701 files tracked at `5a1d52f3`, including the 24 gzip archives
(decompressed). Not scope: git history other than the three commits above,
other branches' trees, GitHub issues / PR comments / Actions logs, Railway.

- The 222 leaked ids, anywhere else in the tracked tree (by hash, any case): **0**.
- PEM private-key blocks: **0**.
- API-key / token shapes and secret-looking literals assigned to
  SECRET / TOKEN / PASSWORD / KEY names: **0**.
- 64-hex private keys under private-key-like names: **0**.
- Tracked `.env`, `*.pem`, `id_rsa` or credentials files: **0** (only `.env.example`).

## 4. Other pre-existing exposure found by the guard (not remediated here)

The first full run showed that real-looking identifiers were already present
in many tracked files, most of them long before 2026-12-04. They are **not**
among the 222 and were not classified one by one (own-account vs. public
market data); they are pinned in the baseline so they cannot grow, and listed
here for follow-up. Counts are occurrences, not distinct ids.

| Rule | Occurrences | Files | Where (occurrences / files) | Likely nature (unverified) |
|---|---|---|---|---|
| `KEYED_ID` | 33,555 | 4,436 | `analysis/gemini/` 33,519 / 4,421 (first added 2026-08-31); `tests/` 31 / 11; root `*.md` 3 / 3; `src/` 2 / 1 | 18-digit numeric order ids under `orderId` / `order_id` / `venue_order_id` in Gemini evidence files and Gemini tests — own-account order ids |
| `VENUE_ID_TOKEN` | 5,664 | 150 | `analysis/l5/` 2,763 / 45; `data/l5/` 2,036 / 1; `tests/` 454 / 62; `config/` 262 / 5 (cost-basis batch manifests, 2026-10-16); `src/` 71 / 12; `analysis/pmus/` 46 / 12; root `*.md` 23 / 7; `deploy/` 7 / 4; `reports/` 1 / 1; `scripts/` 1 / 1 | same shape as the leaked ids: evidence ledgers, manifests, tests and source comments quoting venue order ids |
| `PROD_EXPORT` | 2 | 2 | `tests/data/l5_production_audit_20261016.json`, `tests/data/l5_production_audit_20261112.json` (278 id-shaped tokens between them) | production audit extracts used as test data |
| `WALLET` | 777,636 | 93 | `data/traders/` 414,984 / 23; `data/l5/` 303,350 / 23; `data/transfer_backtest/` 52,280 / 1; `analysis/l5/` 6,992 / 20; `src/` 15 / 12; root `*.md` 9 / 8; other 6 / 6 | overwhelmingly third-party public on-chain addresses in public reference-trader datasets; the handful in `src/`, `scripts/`, `tests/` and root documents were not classified (reference-trader / contract constants vs. our own funding address) |

Follow-up, in suggested order: (1) classify the `src/`, `scripts/`, root-`*.md`
and `tests/` `WALLET` hits — confirm none is our own address; (2) replace ids
in `tests/` and `tests/data/` with synthetic ones where tests do not depend on
the literal values; (3) decide whether evidence under `analysis/gemini/`,
`analysis/l5/` and `config/` should keep real order ids (they are provenance
for settlement audits) or be moved out of a public repository. None of this
was changed here: replacing ids inside evidence files is not trivially safe
(hashes, manifests and audits reference them).

The baseline is a ratchet, not an approval. It is pinned to the tree at
`5a1d52f3`; a branch whose files differ will rescan those files and fail if
they hold more findings than recorded. When this guard is merged into a
release branch, run `python3 tools/private_data_guard.py`, review what it
reports, and only then re-pin with `--write-baseline`.

## 5. Remediation options (for the owner; none taken)

1. **Leave as is.** Ids are identifiers, not credentials; the tree is clean;
   the guard prevents recurrence. History and existing clones still contain the
   ids. Cost: none.
2. **Make the repository private** (section 6). Stops new anonymous access to
   history from now on. Does not recall the existing public fork, clones,
   search-engine or archive caches, or anything already downloaded.
3. **Rewrite history** (e.g. `git filter-repo` on the three files across the
   ~30 affected branches, then force-push, then ask GitHub Support to purge
   cached commits and dangling refs). **Requires explicit owner approval and
   is currently forbidden.** Disruptive: every clone, worktree, open PR, pinned
   deployment SHA and approval that names an exact SHA on those branches is
   invalidated. Still cannot recall forks, clones or caches.
4. **Venue-side.** Nothing to rotate: order ids are not secrets and the orders
   are closed. If account linkage is a concern, that is a question for the
   venue, not a repository action.

Whatever is chosen, copies already taken from a public repository — forks,
clones, mirrors, caches — **cannot be recalled**.

## 6. Assessment: making the repository private (not done)

Evidence was gathered read-only from the working tree and from `gh api` REST
calls on 2026-12-15. Several endpoints are not reachable from this session
(Pages, webhooks, deploy keys, environments, runners, Actions permissions,
app installations, owner plan); those items are marked **unverified**.

| Integration | Evidence | Effect of going private | Action needed |
|---|---|---|---|
| **Railway** | GitHub deployments API: last 100 deployments all created by `railway-app[bot]` (environment `arb-ev-wallet-shadow / production`, most recent 2026-12-15). `railway.json` and `Dockerfile` are tracked. Railway deploys from this repository as a connected GitHub source. | Works for private repositories **only if the Railway GitHub App is installed on the account with access to this repository** (selected-repositories or all). If the service was connected as a public repo without the app's repository access, auto-deploys stop silently. | Before switching: confirm in GitHub → Settings → Applications that Railway has access to this repository. After switching: trigger a no-op deploy on a non-trading service and confirm it builds. Railway was not touched or queried for this assessment. **Unverified.** |
| **GitHub Actions — hosted runners** | 27 workflow files on this tree (GitHub lists 262 workflows across branches, all active). 19 jobs use `ubuntu-latest`; 5 workflows have `schedule:` triggers, including two every 5 minutes and one every 30 minutes. | Public repositories get free unlimited hosted minutes; **private repositories consume the account's included minutes** (2,000/month on Free, 3,000 on Pro), then are billed or blocked. A 5-minute cron alone is ~8,600 runs/month per workflow. | Check the account plan and spending limit. Either move the frequent schedules to the self-hosted runner, reduce frequency, or accept billing. Plan and current usage: **unverified**. |
| **GitHub Actions — self-hosted runner** | 10 jobs use `runs-on: [self-hosted, kalshi-bot]`. | Keeps working, no minutes charged. Private is *safer* here: GitHub advises against self-hosted runners on public repositories because fork pull requests can run code on them. | None. |
| **Workflows that `git fetch`/`git pull` on the VM** | Several workflows and `scripts/l5_ops_runner.sh` operate on a pre-existing clone (`git fetch origin …`, `git pull`, `git clone https://github.com/<repo>.git`). | A clone whose remote is anonymous HTTPS can no longer fetch once the repository is private. `l5_ops_runner.sh` already supports a token (`GIT_PUSH_TOKEN`); other clones may not. | Check each VM/service clone's remote and credential before switching. **Unverified** (no host access from here). |
| **Actions features** | Uses `actions/checkout`, `setup-python`, `setup-node`, `github-script`, `upload-artifact` only. No public-only feature found. | Artifact and log retention defaults and storage quotas differ on private repositories (artifacts count against storage). | Low. |
| **GitHub Pages** | `has_pages: false`. | None. | None. |
| **Public-URL fetches** | No `raw.githubusercontent.com`, `github.io`, badge or `pip install git+…` reference to this repository in code, scripts, workflows or Dockerfiles; no submodules; no releases or tags. One documentation link to the repository's Actions page. | None found. External dashboards or scripts outside this repository that read raw URLs anonymously would break — none are known. | None known. |
| **Forks** | 1 public fork (created 2026-11-30, another user). | Making a public repository private **detaches public forks**: the fork stays public in its own network with whatever it has. It is not deleted and not made private. | Nothing can be done from this side; note it. |
| **Stars / watchers** | 0 / 0. | Would be permanently removed; nothing to lose. | None. |
| **Claude GitHub App / Claude Code sessions** | This session works through a repository-scoped proxy. | Continues to work if the Claude GitHub App is installed with access to this repository (selected-repositories or all); a session relying on public read access alone would lose it. | Confirm the app's repository access before switching. **Unverified.** |
| **Issues / PRs (#251, #167 …)** | 163 open issues/PRs. | Become private with the repository; links stay valid for collaborators only. Nobody outside can read approvals or evidence any more — intended. | None. |
| **Collaborators, webhooks, deploy keys** | Not readable from here. | Private repositories on a personal account: collaborator access is all-or-nothing (no read-only role on Free/Pro personal repos). Webhooks and deploy keys keep working. | **Unverified.** |
| **Other** | — | GitHub code search and third-party indexers stop indexing; existing caches persist for a while. Secret scanning / push protection are free on public repositories and need GitHub Secret Protection (paid) on private ones — the guard in this change is the substitute. | Note. |

**Summary.** Nothing in the repository itself depends on being public. The
two real risks of switching are operational: (a) Railway and any VM clone that
reads the repository without an installed app or token will stop deploying or
fetching, and (b) scheduled workflows on hosted runners start consuming paid
minutes. Both are checkable in minutes from the owner's GitHub and Railway
settings before the switch, and the switch is reversible (though stars,
watchers and fork attachment are not restored). Going private limits *future*
exposure of history, including the larger pre-existing exposure in section 4;
it does not undo what is already public. Recommended sequence if the owner
decides to proceed: verify app access (Railway, Claude) → verify VM clone
credentials → decide on Actions minutes → switch while trading is disarmed →
confirm one deploy and one scheduled workflow run.
