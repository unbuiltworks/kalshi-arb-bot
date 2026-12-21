# Campaign 8 (2026-12-14): what the fills after the opening pair earned

Source: `tests/fixtures/l5_c8_actions_20261214.json` (authenticated fills; `final` is the settled result).
Run: `python analysis/l5/btc5m/c8_attribution/c8_attr.py tests/fixtures/l5_c8_actions_20261214.json out.json`.
Settled arithmetic on our own fills. Fees are whatever the fixture's `cost` contains (fill cost equals `cost`
in every window except 05:35). No rewards or rebates.

Method: the opening is the first moment UP and DOWN quantities are equal. Every later fill belongs to an
episode that either returns the inventory to balance (closed: a completed extra pair) or is still unbalanced
at the end (terminal: unmatched inventory carried to settlement).

| part | count | result |
|---|---|---|
| opening pairs (20 windows, 0.50 each side) | 20 | +1.2850 locked |
| closed episodes (extra pair completed) | 12 | +0.3152 locked, 11 positive, 1 negative (-0.0060) |
| terminal episodes (unmatched add) | 7 | -0.1890 settled, 7 of 7 lost |
| post-pair total | 19 | +0.1262 |
| one-sided openings (05:35, 06:10, 07:10) | 3 | -0.4510 settled |
| 07:00 (0.25 pair, nothing after) | 1 | +0.0050 |

- Every post-pair sequence starts with a 0.12 add on the cheap side (15-40 cents). 12 of 19 got the
  complement filled: 9 within 22 s, the others after 64-86 s.
- All 7 that did not complete lost their whole cost (about 2.3-3.5 cents each). 0 of 7 is not by itself
  significant at these prices (roughly 1 in 7 by chance), so it does not show adverse selection.
- 05:50: four completed extra pairs (+0.0744) and one unmatched add (-0.0312) = +0.0432.
- 06:00: one completed extra pair of 0.50 at 5 + 85 cents = +0.0500.
- Per add started: +0.0066 on average. The gain is the completed pair; the lone add is a cost.
