# L5 research-to-controller traceability (2026-12-09, OFFLINE)

Directive: #251 comment 7539146182. Read-only synthesis of committed branch evidence. No account data,
wallet addresses or order ids. Nothing here deploys, arms or authorizes anything.

**IMPL** = code exists at the cited `file:line` on the cited SHA, with the cited test. **PROP** = proposed or
analysis-only; no controller code. Line numbers are at the SHA shown. Labels: every number below is offline
replay/analysis, not realized P&L.

## A. Studies (our branches)

| # | Study (SHA, branch) | Existing module | Code / test evidence | Status | Applicability | Go / no-go |
|---|---|---|---|---|---|---|
| 1 | Completion policy (4345c4b5, 66909a52; `dev/l5-btc5m-completion-opt`) | `src/l5_btc5m_execution.py` | Existing completion `PROBE_COMPLETION_GRANT = "PAYOFF_AWARE_BOUNDED"` at `l5_btc5m_execution.py:1644` (d3d9039ae); maker 0.96 pair cost `l5_btc5m_controller.py:779`. Study: `analysis/l5/btc5m/completion_opt/{compare,root_cause}.py`, no test | IMPL (existing logic, frozen); PATIENT_094_FLOOR60 PROP | BTC5m | NO-GO on change: no robust candidate; owner froze completion |
| 2 | Opening quality (e380c062) | `src/l5_btc5m_controller.py` (opening) | `analysis/l5/btc5m/opening_quality/evaluate.py`; pre-registered; no code | PROP | BTC5m | NO-GO: every filter REJECT on test |
| 3 | Adverse-tape cancel of opening bids (4f2f3045) | `l5_btc5m_execution.py` (cancel path) | `adverse_cancel_20261208/replay/*.py`, placebo outputs; no code | PROP | BTC5m | NO-GO: not robust vs pre-registration |
| 4 | Opening price buckets (1f1462fe) | opening selection | `analysis/l5/opening_price_buckets/price_buckets.py` | PROP | BTC5m, Sports | NO-GO as a restriction; 21-40c openings kept as a shadow risk feature only |
| 5 | Price-restricted arms A-F (63f9aa4e) | opening selection | `price_restricted_openings/{btc5m,sports}_arms.py` | PROP | BTC5m, Sports | NO-GO: Holm-adjusted p = 1 on all 40 holdout tests |
| 6 | Accumulation paradigms, RN1 (02c9aa4c) | `src/sports_winwin_maker.py`, BTC5m controller | `analysis/l5/accumulation_paradigms/paradigms.py` (Sports A/B/C/D); RN1 identity verified via public profile | PROP | Sports, BTC5m | NO-GO: no paradigm beats A on holdout under both fill models; RN1 is a behavioral reference only |
| 7 | AS-binary quoting and queue calibration (32c0b548) | fill models in `src/pmus_directional_backtest.py` | `pmus_directional_backtest.py:87` queue fill model; `inventory_quoting_queue/{replay_as,queue_calib}.py`; no controller test | Queue model IMPL in backtester only; AS quoting PROP | BTC5m | AS: NO-GO (holdout, strict fills). Queue: touch bound fits best; no queue model integrated |
| 8 | Maker-hybrid reproduction (4dfeecff) | BTC5m controller | `analysis/l5/btc5m_hybrid_repro/repro.py`; exact parity reached | PROP | BTC5m | NO-GO every arm; earlier +0.95c was a path-independent-fill artefact |
| 9 | Wallet cohort, 141 usable (9743143c) | none (research) | `analysis/l5/wallet_cohort/{analyze,stats}.py` | PROP | Sports | NO-GO on any wallet-derived accumulation/pairing/extend rule, cross-market lane, incentives as engine. Conditional GO only for maker-first as a design constraint (already the controller's default) |
| 10 | Sports fill calibration (bf59d71f) | Sports replays | `inventory_quoting_queue/sports_fill_calib.py`: 46 joined orders, 0 fills | PROP | Sports | Undecidable: bound Sports replays by [strict, touch]; sign change across the bound = not credible |
| 11 | Execution attribution (7a50da2f) | `src/l5_btc5m_attribution.py` (module exists; study is separate) | `analysis/l5/btc5m_exec_attribution/attrib.py`: quoted edge +0.031, rest drift -0.010 | PROP | BTC5m | NO-GO, no code fix |
| 12 | Replay parity (87f9c37a, 0383c14a, f4091539) | replay drivers | `btc5m_replay_parity/parity.py`, `btc5m_frozen_replay/run.py`, `btc5m_lane_tape/lane_tape.py` | PROP | BTC5m | STOP: lane-tape openings 36/36 but P&L FAIL; no strategy ranking until parity. Do not relax tolerance retrospectively |
| 13 | Sports cross-market (5ae44708) | none | `analysis/l5/sports/cross_market_arb/xarb.py`; `tests/test_xmarket_arb.py` (10 tests) on 5ae44708 | Model IMPL as research code only | Sports | NO-GO standalone (~$1/day modeled). PROP: settlement-consistent cross-market check as offline quote guard |

## B. Releases awaiting owner approval (code)

| # | Item (SHA, branch) | Module | Code / test evidence | Status | Go / no-go |
|---|---|---|---|---|---|
| 14 | Recorder log caps (8e34412e, `dev/l5-recorder-book-cap`) | `src/pmus_ws_evidence_recorder.py` | `PMUS_WS_TRADES_LOG` `:1569`, `PMUS_WS_BOOK_LOG` `:1692`; `tests/test_pmus_ws_recorder_log_caps.py` | IMPL, default unchanged | Superseded by #15 |
| 15 | Bounded Sports recorder (e3e31a5b, same branch) | `src/pmus_ws_evidence_recorder.py` | `PMUS_WS_LADDER_SPORTS` `:390`, `PMUS_WS_SPORTS_LEAGUES`/`_MAX` `:2535-2536`; `tests/test_pmus_ws_recorder_sports_cover.py`, `tests/test_check_recorder_sports_coverage.py`, `tools/check_recorder_sports_coverage.py` | IMPL, default unchanged | Recommended release, pending owner approval for the exact SHA, storage headroom and regression identity check. Unblocks #10 (no Sports depth today) |
| 16 | Sports Win-Win shadow (78a8e346, `dev/l5-sports-shadow-hook`) | `src/sports_winwin_maker.py`, `src/sports_winwin_shadow.py` | `worst_floor` `sports_winwin_maker.py:118`; env `SPORTS_WINWIN_SHADOW` `sports_winwin_shadow.py:18` (log only); `tests/test_sports_winwin_shadow.py` (8), `tests/test_sports_winwin_maker.py` (10); plan `deploy/SHADOW_RC1.md` | IMPL, default off, log only | Observe-only shadow, pending owner approval |
| 17 | Submit evidence log (104ced89, `dev/l5-btc5m-submit-evidence-log`) | `src/l5_btc5m_execution.py` | env `L5_BTC5M_SUBMIT_EVIDENCE_LOG` `:1043`, doc `:1060`, emission `:4099-4107`; `tests/test_l5_btc5m_submit_evidence.py` (7) | IMPL, default off | Disarmed, pending approval. **Audit gap:** the line is printed only after `transport.submit` returns; the exception path (`:4093-4098`, `SUBMIT_UNCERTAIN`) and earlier refusals print nothing. Missing-line detection must come from the order ledger, not this log |

## C. External repos and concepts

GitHub REST reads of all four repos were refused in this session (403: repository access not enabled).
**Licences and source findings are UNVERIFIED here.** No code from any of them is vendored.

| # | Source | Existing module | Evidence of use | Status | Go / no-go |
|---|---|---|---|---|---|
| 18 | HftBacktest (nkaz001/hftbacktest) queue/latency models | `src/pmus_directional_backtest.py:87` (32c0b548); `inventory_quoting_queue/queue_calib.py:1-22` | Concepts re-implemented (RiskAdverse, ProbQueue power funcs), cited to upstream commit 5f3ec40b. Repo comment says MIT: unverified here | IMPL as replay fill bounds only | GO as calibrated fill bounds and conditional-on-fill adverse selection in replay; no controller use until Sports depth exists (#15) |
| 19 | Hummingbot inventory / reservation pricing | none | No reference in `src/` or `tests/`. Nearest work: AS-binary replay (#7) | PROP | NO-GO as AS-style quoting (#7). Only binary terminal-payoff marginal EV, asymmetric inventory, size/replenishment remain PROP for `sports_winwin_maker.py` offline |
| 20 | RasmusCodes/prediction-markets | none | No reference in code | PROP, unverified | Audit metadata/settlement/API patterns for PMUS only; no assumed portability |
| 21 | Polymarket/agent-skills | none | No reference in code | PROP, unverified | Same as #20 |

## Net

- Implemented and tested, awaiting owner approval: #15 recorder, #16 shadow, #17 submit evidence (with the gap noted).
- Frozen existing logic: BTC5m completion (#1).
- Every strategy-rule study (#2-#9, #11, #13) is NO-GO. Replay ranking is stopped (#12). Sports fills are undecidable (#10).
- No external repo is reused as code. HftBacktest is used as concepts only. Licences are unverified in this session.
