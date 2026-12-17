# Progressive opening, update with the 15:15Z strand (offline, 2026-12-17)

MODELLED, not realized. Offline only; no shadow deployment, no src/ change. Reuses `NOTE.md` / `increments.py`.
Script: `progressive_v2.py` (stdlib).

## Inputs (venue-settled), checked against sources
- btc5m-p5x6-20261217-1000z (APPROVAL_QUEUE.md on dev/l5-recorder-depth-trades): 1000z +0.5552, 1005z 0,
  1010z +0.3572, 1015z +0.4356, 1020z 0, 1025z −1.85 (DOWN 5 @0.37 stranded). Total −0.5020.
- btc5m-p5x6-20261217-1500z (d42b1a57): 1500z 0, 1505z 0, 1510z +0.4416, 1515z −2.1500 (UP 5 @0.43 stranded),
  1520z 0, 1525z 0. Total −1.7084 (matches the queue's close-out line).
- Profitable windows 0.5552+0.3572+0.4356+0.4416 = **1.7896**; stranded openings 1.85+2.15 = **4.00**.
  Owner figures verified; **no discrepancy**. Combined realized: −2.2104.

## Assumptions (the existing model's, stated)
- A1: a stranded window strands on its first increment at the same price, so its loss is n1 × actual per-contract
  loss (1025z 0.37, 1515z 0.43). Not verified: a smaller first order could fill differently.
- A2: progressive keeps a fraction r of each profitable window's settled result (r = 1: every later increment
  fills and pairs as the full-size set did, ladder fills included). r is unmeasured (f_late, ρ, m_i in NOTE.md).
  Floor if the first increment pairs at the same margin: r ≥ n1/5 (0.2 for 1→3→5, 0.4 for 2→5).
- A3: zero windows stay zero; a later increment in a profitable window does not strand unless stated ("late").

## Result
| schedule | strand loss | r needed to beat full-5 (no late strand) | r for net ≥ 0 | r floor n1/5 |
|---|---|---|---|---|
| full-5 | 4.00 | — (net −2.2104) | impossible | 1 |
| 1→3→5 | 0.80 | any r ≥ 0 (formula gives −0.79) | 0.447 | 0.20 |
| 2→5 | 1.60 | any r ≥ 0 (formula gives −0.34) | 0.894 | 0.40 |

General break-even vs full-5: r* = 1 − (4.00 − L_prog − late_loss) / 1.7896, where late_loss is the loss from
later increments stranding in otherwise profitable windows. With one late strand of (5−n1) × 0.40:
1→3→5 r* = 0.106, 2→5 r* = 0.329. With two: both need r* = 1.0 (no advantage).

Sensitivity (modelled 12-window net; late = late-increment strands in the four profitable windows, each (5−n1)×0.40):

| r | late | full-5 | 1→3→5 | 2→5 |
|---|---|---|---|---|
| 0.0 | 0 | −2.2104 | −0.8000 | −1.6000 |
| 0.2 | 0 | −2.2104 | −0.4421 | −1.2421 |
| 0.4 | 0 | −2.2104 | −0.0842 | −0.8842 |
| 0.6 | 0 | −2.2104 | +0.2738 | −0.5262 |
| 0.8 | 0 | −2.2104 | +0.6317 | −0.1683 |
| 1.0 | 0 | −2.2104 | +0.9896 | +0.1896 |
| 0.4 | 1 | −2.2104 | −1.6842 | −2.0842 |
| 1.0 | 1 | −2.2104 | −0.6104 | −1.0104 |
| 1.0 | 2 | −2.2104 | −2.2104 | −2.2104 |

Per-contract framing (NOTE.md algebra): m = 1.7896/20 = 0.0895, s = 4.00/10 = 0.40, σ* = 0.183; σ̂ = 2 of 6
filled five-contract openings = 0.33 (n = 6; interval roughly 0.04–0.78, decides nothing). With independent
strands (ρ = 0) every schedule has the same negative sign per contract; progressive only scales the loss down.

## Reading
- On these 12 windows, under A1–A3, both progressive schedules beat full-5 at any retention, because the two
  strands dominate (4.00 vs 1.7896). That is a statement about the size of the tail, not about EV.
- The advantage is consumed by late-increment strands: one late strand cuts 1→3→5's margin to needing r ≥ 0.11,
  two remove it. Late strands are exactly what ρ/f_late measure, and no live data estimates them (all openings
  were simultaneous five-contract sets).
- To be net positive, 1→3→5 must retain ≥ 45% of the profitable windows' result, 2→5 ≥ 89%.
- Verdict unchanged from NOTE.md: undecided; 1→3→5 is the better-bounded worst case (n1 × s per strand).
