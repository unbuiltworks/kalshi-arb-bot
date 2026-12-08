# Sports Win-Win controller: replay over 233 historical fills (8 Dec 2026)

REPLAY, not realized. Offline. Nothing deployed or armed.
Code: `src/l5_sports_winwin_controller.py` (flag `PMUS_SPORTS_WINWIN_CONTROLLER`, default OFF, shadow log only).
Harness: `controller_replay.py`. Output: `controller_replay_result.json`.

The harness can only KEEP, SHRINK or REFUSE recorded fills. It credits no invented fill. It refuses
completions at prices never executed on that side and market (`executable()`).
Historical parity: net -21.31, matched +4.84, residual -26.15 (reproduced exactly).

| max_loss_usd (placeholder) | replay net | matched | residual | 1st-half mkts (hist -11.30) | 2nd-half mkts (hist -10.02) |
|---|---|---|---|---|---|
| 1 | -9.90 | +2.13 | -12.03 | -7.14 | -2.76 |
| 2 | -10.45 | +2.64 | -13.09 | -8.60 | -1.85 |
| 5 | -9.69 | +2.84 | -12.53 | -6.92 | -2.77 |

Per historical cause (max_loss 2): AVG_DOWN 53 fills, -11.10 settled, 49 refused, +10.64 avoided.
EXTEND 17 fills, -3.90, +1.39 avoided. COMPLETE 92 fills, -1.22, -0.11 avoided. OPEN 71 fills,
-5.10, -1.06 avoided (good fills refused).

Caveats:
- Outstanding orders at each fill are not recorded. They are treated as none.
- Fair is present for 7/233 fills. Most avg-down refusals are "no fair, so unproven".
- Refusing fills would have changed queue position, book and later flow. That is not modelled.
- Parameters were fixed before the run. There is no tuning and no held-out validation.
- The replay is still net negative. The controller is not shown to be profitable.
