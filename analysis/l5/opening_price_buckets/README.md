# Opening-price bucket economics (BTC5m references, our BTC5m, our Sports)

OFFLINE research. Aggregates only; no order ids, wallets dumps or account data are committed.
Not a promotion input. No price restriction is recommended (see Conclusion).

## Method
`price_buckets.py` (docstring has full definitions). Episode = (trader, market); opening = first BUY.
Metrics per opening-price bucket: pairing probability, median time to first opposite BUY, VWAP pair cost,
unpaired calibration (opened-side win rate vs opening price), unpaired losses, matched P&L (M x (1 - pair cost))
vs residual P&L, net/share and pooled ROC (gross of fees: public activity rows carry no fee), markouts.
Bootstrap 2000x CIs over episodes; bucket-vs-rest permutation tests with Holm correction (9 buckets);
chronological 70/30 holdout per trader. `render.py results.json results.md` renders all tables
(time-remaining x bucket, favourite/underdog, volatility, taker-like split, holdout, underdog hypothesis).

Data: reference wallets from the scratchpad wallet pulls (bosona, almach, momoney, plypm0; BTC5m only,
outcomes from `outcomes.json`), Bonereaper from `dev/l5-btc5m-acquisition-quality`
`analysis/l5/bonereaper_recent/activity_20261117_20261120.jsonl.gz` (outcomes fetched from the Gamma events
API with `fetch_br_outcomes.py`, 1105/1105 resolved). RN1: no wallet address found in the repo/branches; not analysed.
Ours BTC5m: exp40 rows (campaigns C1630/C1845/C2105, 35 filled episodes). Sports: our
`analysis/l5/sports/counterfactual_20261202/fills_classified.csv` (dev/l5-sports-two-tick), 71 episodes.

Limits (read before using numbers):
* Markouts for wallets use a pooled pseudo-tape built from the five wallets' own public prints
  (sparse, coverage 0.3-0.95 per bucket); ours use the recorder tape; Sports mk30/mk300 shown in the mo15/mo60 columns.
* Volatility = pre-open 60 s price range on that pseudo-tape (median split); ex-ante but sparse.
* Maker/taker: heuristic (>=3 same-wallet fills in one tx/outcome = taker sweep) flags ~0%; it is uninformative.
  Ours are post-only maker.
* bosona/almach/momoney cover the same windows with near-identical counts; they may be related wallets and are not independent replications.
* Time-remaining: references open almost always with >120 s left; <60 s cells have n<=60.

## Results
See `results.md` for full tables. Highlights (net/share in $/share, 95% bootstrap CI):
* Pairing probability peaks in 41-70c (0.77-0.80 for bosona-family, ~0.99 plypm0/Bonereaper) and falls at extremes (1-10c: 0.26-0.30).
* Pair cost is cheapest for 11-40c openings (0.86-0.90) but residual losses offset matched gains; net/share is
  within +-0.03 everywhere for references.
* Calibration of unpaired episodes: cheap openings win far below implied (bosona 21-30: 0.14 vs 0.26; 31-40: 0.23 vs 0.35),
  expensive ones above (81-90: 0.94 vs 0.85). This is conditional on non-completion (selection), not an ex-ante edge.
* Holdout: train->test Spearman of bucket net/share 0.24-0.49 (bosona family), 0.80 plypm0. Only 31-40c survives Holm in the test
  half (almach -0.082 [-0.131,-0.029] Holm p 0.027; momoney -0.059 [-0.104,-0.015] Holm 0.036; bosona -0.029 ns; plypm0 -0.023, raw p 0.06).
  61-70c positive for plypm0 (train and test Holm 0.008/0.016).
* Underdog strand hypothesis (21-40c vs 41-60c): strand rate (unpaired and lost) 2-4x higher in train and test for every
  bosona-family wallet (test 0.29/0.41/0.35 vs 0.11, p=0.001); plypm0 0.019 vs 0.007 (p 0.12). Adding "opened side fell over prior 60 s"
  does not separate further (p 0.13-1.0). Bonereaper essentially never opens below 41c (n=71) and never strands.
* Ours BTC5m (n=35, in-sample only, no holdout possible): 31-40c -0.099 [-0.193,-0.009]; 41-70c +0.022.
* Sports (n=71): every bucket negative, no bucket separable (all Holm p=1).

## Conclusion
Structural: completion probability rises and stranding falls toward 41-70c; cheap openings buy cheaper pairs but strand more,
and the net is roughly a wash for references. The one held-out signal is 31-40c (and 21-40c strand rate) being worse, replicated
in two of three related wallets plus weakly in plypm0, consistent with our n=13 bucket. Effect sizes are a few cents/share,
gross of fees, and the reference wallets may not be independent. This supports keeping 21-40c underdog openings as a
monitored risk feature in shadow, not a price restriction. No range is shown to be structurally profitable.
