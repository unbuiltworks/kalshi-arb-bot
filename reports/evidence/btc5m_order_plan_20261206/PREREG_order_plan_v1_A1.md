# PRE-REGISTRATION AMENDMENT A1 (FROZEN) — held-out set only — 2026-12-06 04:48Z

Written after the v1 held-out downloads and BEFORE any held-out window was simulated or its settlement read.
Everything in `PREREG_order_plan_v1.md` (model, menu, selection rule, arms, execution, metrics, pass criteria,
consequences) is unchanged; only the held-out SET changes.

* **What happened.** All 30 `2026-11-07` l2 files of `manifest_heldout_v1.json` answered HTTP 410 (incomplete data;
  no download charged, no file kept). The 30 `2026-11-15` windows downloaded (60 status-200 rows; ledger 180 → 240).
* **Replacement rule** (`scripts/l5_btc5m_eval/order_plan2/op_manifest_a1.py`, outcome-blind): remaining
  `2026-11-15` catalog slugs with window end ≤ 2026-11-15T03:47Z (amendment time − 21 d − 1 h), sha256-descending, then
  never-used `2026-11-14` slugs, sha256-descending, until 60 windows: 15 + 15 replacements, 60 downloads
  (`manifest_heldout_a1_downloads.json`); ledger ≤ 300, 300 of 600 stay reserved. If a replacement file is
  unavailable, the set is what downloads; no further replacement.
* **Held-out set** = `manifest_heldout_a1.json` key `all` (v1 survivors + replacements): 45 forward windows on Nov 15
  (after every window any study used) and 15 never-used Nov 14 windows (same day as some training windows). Primary
  analysis on the whole set; the Nov-15-only subset is reported as descriptive (not deciding).
* `op_sim.py --manifest` reads a plain list: it is given `manifest_heldout_a1_all.json` (= the `all` list).
