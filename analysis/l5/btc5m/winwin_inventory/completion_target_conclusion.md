## C. Reading (DESCRIPTIVE / SIMULATED; one night; no live parity)

**Relaxing the target trades margin for completion and nets out to about zero.** For falling-side acquisitions with maker completion, moving the target from 0.96 to 1.00 raises completion from 79% to 92% and cuts the margin from 4c to 0c. EV per acquired share moves from -2.48 (0.84) to -1.92 (0.43): +0.56 (0.66). At 0.97 / 0.98 / 0.99 the difference is +0.18 (0.34) / +0.24 (0.45) / +0.21 (0.51). None is distinguishable from zero, and the EV is negative at every target.

**Why it nets out.** Every extra completion a looser target buys is a share that would otherwise have lost in full (84 of 84 at 1.00): if the other side never became cheap enough for 0.96, the acquired side never recovered 4c, and it lost. So the residual loss avoided is real (0.88 / 1.71 / 2.50 / 3.74c per acquired share at 0.97 / 0.98 / 0.99 / 1.00). But the looser bid also fills first on the 79% that would have completed at 0.96 anyway, giving up 1-4c on each (0.79 / 1.58 / 2.37 / 3.16c per acquired share). The two almost cancel.

**Time-varying targets do nothing measurable:** +0.02 (0.14), +0.12 (0.11), +0.04 (0.25) for the three pre-registered schedules.

**Taker completion is much worse than maker at every target** (-6.0 to -7.4 against -1.9 to -2.5). The fee rounds up to a whole cent per order, which is 4c a share on a 0.25 or 0.50-share order near 50c, and it completes less often (58-76%). Relaxing the taker target helps it a little (+0.98 (0.57) at 1.00) and leaves it far below maker. Latency and one tick of slip cost a further 0.4-0.6c.

**Opening-price fills (D = 0) are the one place a looser target shows:** maker completion at 1.00 is -0.97 (0.51) against -4.10 (1.34) at 0.96, +3.13 (1.27), with 98% completing. That is about what holding to settlement gives (-1.38 (0.78)): at 0.96 the target caps the shares that recover at +4c and keeps the full loss on those that do not. This concerns the opening recovery cap (`L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP`), not `completion_ceiling`, and it is a census proxy, not the controller's one-legged openings.

**By depth the sign is mixed** (looser is worse at a 15c fall, -1.17 (0.44) at 0.98; better at 30c, +2.89 (1.33) at 0.99). That is 20 cells with no correction; it is not a robust pattern.

**Inventory level, real controller.** Within the range the code admits, the completion ceiling makes no measurable difference to settled net: 0.96 against the configured 0.98 is -0.028 (0.109) THROUGH and -0.050 (0.117) QUEUE; 0.97 is +0.047 (0.066) and -0.015 (0.029). The average completed-pair cost moves from 0.9309 to 0.9326, adds left unmatched from 1.68 to 1.48 shares. Every approved limit holds at every step in all three. 0.99 and 1.00 cannot be run without changing code bounds.

**Plainly:** the 0.96 target is not what is costing money, and relaxing it is not what would make money. On this night it trades margin for completion roughly one for one. The loss is in what is acquired and at what price, which a completion target cannot repair after the fact. No configuration change is supported by this.
