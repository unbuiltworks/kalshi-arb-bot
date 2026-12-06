# Edge-taker RC evidence (5 Dec 2026)

This directory supports `reports/l5_edge_taker_live_authorization_package_20261205.md`. That package is **NOT AUTHORIZED** and needs owner approval.

| File | What it is |
|---|---|
| `l5-edge-taker-rc.bundle` | Git bundle of branch `l5-edge-taker-rc` at `d40c7ebc1b28720445fb4ae139d2ad93843f49f7` (2 commits; sha256 `ef403e03…f3909`). It requires base `09425965d52868e9c5fe2f5f74f2a9a65cde6d90`, the deployed `release/pmus-edge-taker-86601f8a8`. `git bundle verify` reports OK. The branch is not pushed. |
| `l5-edge-taker-rc-d40c7ebc1.patch` | `git format-patch 09425965d..d40c7ebc1` (2 patches; sha256 `c9fb7b8f…75241`). `git am` onto a clean `09425965d` gives tree `e03c7f758b3a96414c48e0e69e34059bddbc3b13`, identical to the RC. |
| `prospective/segNN/{samples.jsonl,summary.json}`, `segNN.log` | Keyless forward sampler (`scripts/intl_lead/et_prospective_sampler.py`), run from 23:00Z on 5 Dec in 15-minute segments. Each segment polls up to 12 live mapped PMUS moneylines and their intl CLOB books every ~4 s and evaluates the frozen entry rule. No order, preview or credential is involved. |
| `prospective_paper.json` | `scripts/intl_lead/et_prospective_analyze.py` output. It is a PAPER walk of entry and exit on the displayed books with the engine's depth gates and the exit rule. It is not realized. |
| `prospective_live_size_N0.09.json` | `scripts/intl_lead/et_prospective_live_size.py` output: PAPER re-decision and walk at the live size N = $0.09 with the exact decision fee and per-fill banker's-rounded fees (θ 0.0695 and 0.11, plus unrounded). Two execution views: same-sample and next-sample (latency stress). |
| `settlement_text_compare.json` | PMUS vs intl settlement text and outcome order for 10 live CBB markets, using keyless public endpoints. |

Reproduce:

```
git -C <checkout at 09425965d> fetch reports/evidence/edge_taker_rc_20261205/l5-edge-taker-rc.bundle l5-edge-taker-rc
python3 scripts/intl_lead/et_prospective_analyze.py reports/evidence/edge_taker_rc_20261205/prospective \
    reports/evidence/edge_taker_rc_20261205/prospective_paper.json
```
