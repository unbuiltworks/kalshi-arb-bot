# Price-restricted openings (arms A–F) — BTC5m and Sports

OFFLINE research. Pre-registration: `PREREGISTRATION.md` (committed before any result). Tables: `RESULTS.md`.
Code: `btc5m_arms.py`, `sports_arms.py`, `render.py` (`price_buckets_lib.py` = copy of
`dev/l5-opening-price-buckets` 1f1462fe loader). Nothing here is realized P&L.

## Verdict
**No arm robustly wins on holdout in any venue.** Global Holm over 40 holdout arm-vs-A tests: every adjusted p = 1.
Pre-registered decision rule not met → **no controller change**.

Holdout, delta net per available window/market vs A (95 % bootstrap CI; MDE at 80 % power):
| venue | B 41–60 | C 41–70 | D 41–80 | E sizing | F sizing+trend |
|---|---|---|---|---|---|
| Sports maker cfg B (re-sim, 84 mkts) | +0.30 [−0.32, 0.89] MDE 0.86 | +0.19 [−0.48, 0.80] | +0.16 [−0.52, 0.77] | +0.08 [−0.41, 0.52] | +0.09 [−0.37, 0.54] |
| Sports maker cfg C (re-sim, 84 mkts) | +0.01 [−0.51, 0.51] MDE 0.73 | +0.04 [−0.49, 0.55] | −0.08 [−0.64, 0.43] | −0.10 [−0.49, 0.31] | −0.08 [−0.44, 0.29] |
| Sports production ctrl (1st-order, 13 traded) | +0.013 [−0.02, 0.06] | +0.017 [−0.02, 0.07] | +0.005 | 0.000 | +0.007 |
| BTC5m ours (11 holdout windows, 1st-order) | +0.003 [−0.002, 0.009] MDE 0.007 | same as B | same as B | +0.001 | +0.001 |
| bosona (1066 ho eps) | +0.16 [−8.5, 9.5] MDE 12.6 | −0.28 | −0.97 | −0.68 | −1.20 |
| plypm0 (1138) | +0.19 [−2.4, 2.5] MDE 3.5 | +0.75 [−1.2, 2.9] | +0.09 | +0.13 | −0.54 |
| almach (1016) | +3.3 [−6.2, 12.9] MDE 13.7 | +4.0 | +3.7 | +2.0 | +5.4 [−1.4, 12.3] |
| momoney (1026) | −2.7 [−13.6, 7.2] MDE 14.7 | −5.0 | −3.5 | −1.6 | −0.5 |

Key mechanics: narrow ranges do cut stranded losses sharply (e.g. sports cfg B holdout −101.6 → −14.7 USD under B)
but also cut winning unpaired positions (73.1 → 16.1) and 45–91 matched contracts in profitable markets, so net
moves inside noise. **On train (21 Nov) every price range made sports worse** (cfg C: B −0.49, C −0.65, D −0.63 per market)
— sign flips between train and holdout, the signature of noise. Reference traders disagree in sign.

## Caveats
- Sports train has < 30 lone units per bucket → E weights all defaulted to 0.5 (E = half-size openings); E on ours BTC5m likewise.
- F trend gate: sports N=15 s chosen on train and never bound on train (F = E on train). Ours BTC5m trend uses recorder dmid features (N=60 falls back to 30 s).
- Reference tapes: episode-level removal ignores interactions (capital freed, other windows); public fills, gross of fees.
- Capital-seconds: BTC5m = opening cost × time remaining; sports = fill cost × time to end of tape (settlement proxy); production 1st-order = not computed (0).
- Power: holdout MDEs are 2–5x the observed deltas everywhere; a real effect of the size seen would need roughly 5–20x more holdout windows/markets.
