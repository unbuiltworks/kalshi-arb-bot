# First-divergence trace and first-receipt correction (2026-12-21)

OFFLINE, MODELED. Unchanged controller sources (757ab0d33), recorded public top-of-book 12 Dec 19:00Z to
13 Dec 15:00Z, through-only fills. Not fill evidence, not realized profit. No source file changed.

Reproduce: `tests/research_tape_trace.py` (trace), `tests/research_tape_replay.py` (239 windows).
`L5_TAPE_BACKDATE=1` reproduces the superseded run that moved the first quote to t=0.

## 1. First divergence in the three named windows (superseded backdated run, `trace3_backdated.json`)

| window | opening | first divergence | what changed recovery |
|---|---|---|---|
| 13 Dec 14:35Z | at bid | 40.0 s: combined sends a same-side DOWN add (.31 x 0.12); a later one (.34 x 0.11) fills by 64.4 s | gap 0.50 -> 0.61. At 70.0 s, same book (.62/.63), same limit .64: recovery projects loss 0.0400 (= cap 0.04, crosses UP .50 @ .64); combined projects 0.0478 (taker fee rounds .01 -> .02 at 0.61) and is refused LOSS_ABOVE_MAX. Never crosses. |
| 13 Dec 02:40Z | default | 10.0 s: combined sends a DOWN add (.39 x 0.10); .42 x 0.09 fills after 30 s | gap 0.50 -> 0.59. At 50.0 s (.57/.58, limit .59): recovery loss 0.0400, crosses; combined 0.0509, refused LOSS_ABOVE_MAX. Never crosses. |
| 13 Dec 07:55Z | default | 40.0 s: combined sends DOWN adds; .20 x 0.12 fills after 120 s | Neither arm crosses (LOSS_ABOVE_MAX / PAIR_ABOVE_CEILING_ALL_IN / LIGHT_ABOVE_CAP throughout, identical). The add lowers the DOWN average .37 -> .337, so the post-210 s UP maker is priced .64 instead of .61 and fills; recovery's .61 never fills. |

In 14:35 and 02:40 the cause is size against the loss limit: the crossing is planned for the whole gap,
all or nothing, and one small add pushes the projected loss of that full-gap crossing above the
0.04 per-window cap. It is not a cancellation delay: the light maker is cancelled and the plan evaluated
at the same instants in both arms. A crossing of the original 0.50 would have passed the cap in both.

## 2. First-receipt correction

The simulator served the first recorded row for every earlier instant, so removing the backdating line in
the script alone changed nothing (478 of 478 results identical). The script now inserts an explicit
no-book row from t=0 to the first in-window receipt.

- Impacted: 239 of 239 windows have a first receipt after t=0 (median 0.53 s; 67 at 1 s or later; max 3.87 s).
- The harness decides on a 5 s grid, so with no book at t=0 the opening goes out at 5.0 s. Inventory
  changes in 218 to 232 of 239 windows per arm. This is a 5 s shift, coarser than the real receipt delay.

| opening | arm | settled sum | +/- windows | two-sided | one-sided | crossed | fees |
|---|---|---|---|---|---|---|---|
| default | recovery | -12.11 | 76 / 163 | 197: -3.81 | 42: -8.30 | 155 | 3.01 |
| default | combined | -12.16 | 82 / 157 | 197: -3.10 | 42: -9.06 | 155 | 3.02 |
| at bid | recovery | -10.19 | 83 / 156 | 206: -2.72 | 33: -7.47 | 151 | 2.93 |
| at bid | combined | -9.78 | 94 / 145 | 206: -1.78 | 33: -8.01 | 150 | 2.90 |

Combined minus recovery (windows whose settled result differs):

| opening | backdated (superseded) | first receipt |
|---|---|---|
| default | 52 differ: 34 better +0.917, 18 worse -0.611, net +0.307 | 69 differ: 36 better +0.818, 33 worse -0.871, net -0.053 |
| at bid | 56 differ: 34 better +0.649, 22 worse -0.741, net -0.092 | 82 differ: 45 better +1.089, 37 worse -0.684, net +0.405 |

The sign of combined minus recovery flips in both openings when the opening moves by 5 s. The difference
between the arms is not distinguishable from timing noise in this model.

In the corrected run the three named windows no longer diverge the same way (`trace3_receipt.json`):
14:35 at bid is identical in both arms (-0.048); 02:40 default is one-sided in both (-0.245 / -0.283);
07:55 default pairs in both (+0.010 / +0.013). The blocked-crossing case appears in 0 windows; the one
window where recovery crossed and combined did not (at bid 09:25Z) is better with adds (-0.050 -> +0.138).
The largest losses from adds are about -0.04 each: the add's own cost on the losing side.
