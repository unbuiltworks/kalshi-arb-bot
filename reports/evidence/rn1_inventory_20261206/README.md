# Evidence: RN1 sports inventory x intl fair value (2026-12-06)

Report: `reports/rn1_sports_inventory_intl_fair_20261206.md`. Everything is SIMULATED (1-share hypothetical orders on recorded
public books) or MODELED (reward upper bounds). Nothing is realized P&L. No orders, previews, credentials or Railway access.

| Path | What |
|---|---|
| `PREREGISTRATION.md`, `.sha256` | Frozen before any held-out outcome (commit `cb26988a0`); the sha file also pins the analysis scripts |
| `design/q1_design.json`, `design/q1_design_improve.json` | Q1 maker arms on the five design tapes, BACK and FRONT, with same-volume random controls |
| `design/q2_design.json` | Q2 inventory grid (54 configs) incl. TK taker-completion arms |
| `design/q4_taker_completion_design.json` | Per-event value of taker completions (settled / mo30 / mo300 net of fee) |
| `design/mechanism_intl_lead_before_fill.json` | DESCRIPTIVE: intl fair 2/5/10/30 s before no-intl touch fills |
| `incentives_fwd_1796530682.json` | Keyless `/v1/incentives` rows for the HO-A slugs (6 Dec 04:18Z) |
| `heldout/ho_a_tape_until_cut.jsonl.gz`, `ho_a_markets_log.jsonl` | HO-A forward-recorder tape up to the cut (07:30Z) and its discovery log |
| `heldout/settle_ho_a.json`, `settle_ho_b.json` | Keyless `/bbo` settlements (HO-A fetched 08:00Z; HO-B 04:24Z) |
| `heldout/heldout_result.json`, `heldout_run.log` | The pre-registered held-out run (verdicts, arms, controls, Q2/Q4) |
| `heldout/q3_rewards_ub.json` | Q3 reward upper bounds on HO-A (descriptive) |
| `heldout/mechanism_ho_a_descriptive.json` | Mechanism table on HO-A (descriptive, not pre-registered) |

## Re-run

```
# design tapes: see reports/evidence/intl_lead_20261205/README.md for the G1_IN copies
G1_IN=$IN IL_CACHE=$S INV_PROCS=4 python3 scripts/rn1_inventory/inv_q1.py design OUT_q1.json
G1_IN=$IN IL_CACHE=$S INV_POLS="IMP_NOINTL,IMP_M0_-1,IMP_M1_0,IMP_M2_1,IMP_M3_2,IMP_M1_0+DR1_10" INV_CTRL="IMP_M1_0,IMP_M2_1" \
    python3 scripts/rn1_inventory/inv_q1.py design OUT_imp.json
G1_IN=$IN IL_CACHE=$S python3 scripts/rn1_inventory/inv_q2.py design OUT_q2.json
IL_CACHE=$S python3 scripts/rn1_inventory/inv_mech.py design OUT_mech.json
# held-out (as run; note seg?? = directories only, see report §7)
gunzip -k heldout/ho_a_tape_until_cut.jsonl.gz
INV_PROCS=4 python3 scripts/rn1_inventory/inv_heldout.py OUT.json heldout/ho_a_tape_until_cut.jsonl heldout/settle_ho_a.json \
    1796542200 heldout/settle_ho_b.json reports/evidence/edge_taker_rc_20261205/prospective/seg??
python3 scripts/rn1_inventory/inv_q3.py heldout/ho_a_tape_until_cut.jsonl incentives_fwd_1796530682.json design/q1_design.json OUT_q3.json 1796542200
```

## Stage B (optional confirmatory replication, not computed)

The forward recorder (`fwd_recorder.py OUT 20 6`, detached, read-only, <= 1.8 req/s) keeps writing to
`/home/user/rn1inv_data/fwd1/tape.jsonl` until about 7 Dec 00:10Z (stop early with `pkill -f fwd_recorder.py`). Stage B = the same
`inv_heldout.py` command with cut `1796612400` (7 Dec 03:00Z) after a fresh settlement fetch. That tape is outside the repo.
