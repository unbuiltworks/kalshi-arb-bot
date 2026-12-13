# Campaign 6 prep: seed size under BASE2 plus fast filter 0.07

Date: 2026-12-13. Offline.

**Labels.** Books, prints and settlement are MEASURED. Orders are SIMULATED, using the same execution model as studies 1–4 (trade-through or queue-exhausted prints only; order rests 0.2 s after the decision; fee 0). Not fills, not P&L. Data: `study5_seed_size.json`.

**Splits.** Same chronological splits as REPORT4: TUNE = 60 windows, SELECT = 30, FINAL = 30. **FINAL has now been viewed twice**: once for REPORT4 and once here. Seed size was not chosen on FINAL.

**Configuration.** Controller BASE2:

- seed shaded to a pair <= 0.96; join best bid;
- light leg at min(bid, 1−d(t)−avg, mid);
- no adds; cutoff 240 s; skip_fast 0.07;
- the seed is capped by unmatched <= 0.40, so a requested 0.86 gives about 0.72 effective.

Every window traded at every seed size, so net per available window = net per traded window.

**ALL (120 windows):**

| requested seed | effective paired shares | total net | net per window | initial paired profit | residual P&L | one-sided windows | one-sided $ | capital utilisation |
|---|---|---|---|---|---|---|---|---|
| 0.50 | 0.50 | +3.15 | +0.026 | +7.55 | −4.41 | 24 (20%) | −4.41 | 19% |
| 0.60 | 0.60 | +3.79 | +0.032 | +9.04 | −5.25 | 24 (20%) | −5.25 | 23% |
| 0.72 | 0.69 | +4.45 | +0.037 | +10.43 | −5.98 | 24 (20%) | −5.98 | 26% |
| 0.86 | 0.72 | +4.73 | +0.039 | +10.95 | −6.23 | 24 (20%) | −6.23 | 27% |

**By split** (total net; paired / residual; one-sided windows):

| seed | TUNE (60) | SELECT (30) | FINAL (30, viewed twice) |
|---|---|---|---|
| 0.50 | +1.52 (3.77 / −2.25; 13) | +1.56 (2.11 / −0.55; 2) | +0.06 (1.68 / −1.61; 9) |
| 0.60 | +1.86 (4.51 / −2.65; 13) | +1.87 (2.53 / −0.66; 2) | +0.05 (2.00 / −1.95; 9) |
| 0.72 | +2.22 (5.22 / −3.00; 13) | +2.18 (2.92 / −0.74; 2) | +0.05 (2.28 / −2.23; 9) |
| 0.86 | +2.36 (5.47 / −3.11; 13) | +2.31 (3.10 / −0.80; 2) | +0.06 (2.38 / −2.32; 9) |

## Answer

**Larger seeds only scale matched profit and unmatched loss together.**

- **Which windows go one-sided does not depend on size.** The one-sided windows are identical at every seed (13 / 2 / 9 by split). Size changes neither which windows trade nor which go one-sided.
- **Net per paired share is constant:** about 6.3–6.5 per share over ALL. Total net scales almost exactly with effective size.
- **The one-sided rate sets the sign.** In TUNE and SELECT (one-sided 22% / 7%), a larger seed makes more. In FINAL (one-sided 30%), net is about 0 at every size. A larger seed adds paired profit and residual loss in equal measure, so the total stays at about 0.
- **Requesting 0.86 adds little over 0.72**, because the unmatched 0.40 cap holds the effective seed at about 0.72.

**Implication for Campaign 6:** seed size is a leverage dial, not an edge. Raise it only after live evidence shows the one-sided rate is reliably below the break-even of about 27%. Until then, 0.5–0.6 measures the same rate at lower risk.
