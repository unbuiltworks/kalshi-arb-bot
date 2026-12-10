# acquisitions.csv — data dictionary
Source: 5 Railway log dumps 13:00–13:36Z, deduped on (timestamp,message); L5_BTC5M_STEP + MIDWINDOW_SETTLEMENT. Windows 1300z–1335z (1340z steps present, no fills). Ids replaced by `seq` = `<window>-Q<n>` (order of first appearance).
- kind: QUOTE (a `placed` entry) or FILL (a `fills` entry). One quote can have several FILL rows.
- window, t (t_in_window_s), utc: step at which the quote was placed / fill was observed.
- side, quote_px, qty: quote; filled_qty on QUOTE = sum of FILL rows with same seq. fill_px: per-side contract price (DOWN fills priced in DOWN terms).
- bid, ask, bid_sh, ask_sh, mid_up: UP book at decision (depth_at_decision). DOWN implied ask = 1−bid.
- p_up, p_reason: model probability; p_minus_mid = p_up − mid_up (positive = model more bullish than market).
- ev_per_ct: accumulation_eval candidate EV for that side at that step (MODELED). Blank when step had no candidate (e.g. REQUOTE_CANCEL_PENDING).
- role: accumulation_eval.role, else entry.why (e.g. EXTEND, HEAVY_SIDE_BELOW_COST, PAYOFF_NO_QUANTITY). Fill rows carry the role of the step that OBSERVED the fill, not the step that placed it — join on seq for placing role.
- dacc_action/dacc_why/binding/action/why: decision fields.
- up/down/cost before/after: inventory reconstructed by summing logged fills (no fees). Matches settlement arithmetic for all 8 settled windows.
- latency_s_upper: fill-observing step utc − placing step utc. Step-granular UPPER bound (~5 s step cadence), not venue latency.
- window_outcome: inferred from settlement_pnl vs inventory payoff; MATCHED(any) = equal UP/DOWN so outcome not identifiable.
## Missing-data flags
- No inventory field in STEP; reconstructed. Fees not in fill rows (maker fills assumed fee 0).
- p_up null where p_reason=INDEX_STALE/STRIKE_NOT_FETCHED_YET. DACC_P_STALE steps per window: 1300z 3, 1305z 4, 1310z 7, 1315z 5, 1320z 4, 1325z 9, 1330z 5, 1335z 1, 1340z 3 (plus 1–3 DACC_P_UNREADABLE each).
- Fills on quotes placed before the first log dump (none observed) would have blank latency.
- Taker fee in RECON uses ASSUMED 0.11·p·(1−p) per contract (fee_coefficient 0.11 from SUBMIT_EVIDENCE); not verified against venue schedule.
