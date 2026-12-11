# Missing data for the BTC5m capacity report

- **Venue-verified outcomes**: every window has `L5_BTC5M_SETTLE_RECON` status `UNREADABLE`.
  The outcomes used are own-oracle (`outcome_own`), so they are UNVERIFIED.
  Needed: a venue outcome per market (`outcomes.json` input, `{"<market>": "UP"|"DOWN"}`).
- **Venue settlement for 2200z and 2205z**: not yet in the logs. 2205z was open at 22:05:25Z.
  The campaign is 24 windows, so the 12 windows after 2205z are not collected.
- **Post-fill mid path** (adverse selection after the fill): STEP only logs `mid_at_fill`, in 6 of the 44 fills.
  Needed: recorder book snapshots (best bid/ask and size per level) for 0–30 s after each fill,
  from the L5 recorder raw files for these markets. Those files are not accessible offline in this session.
- **Depth beyond the top level and trade prints**: STEP has only top-of-book `bid_shares`/`ask_shares`.
  Any fill above the observed quantity is therefore NOT EXECUTABLE-PROVEN.
  Needed: the recorder's full-depth book and trade tape, to measure the queue ahead and the volume traded through our level.
- **Confirmed rewards and rebates**: none are logged. They are treated as zero, never assumed.
