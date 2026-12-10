# Does the ~33 s acquisition cutoff block attractive late-window opportunities? (OFFLINE, 2026-12-10)

Script: `cutoff33.py`. Output: `cutoff33_out.txt`. Data: the same 108 settled windows and 4,206 decision steps as `PRESETS_FINAL.md`. Fee is taker θ 0.095 (hypothetical, at the ask). CIs are window-clustered bootstraps.

## What the lane actually observes

- The last logged step per window has median t 231.6 s, p90 267.9 s and max 269.9 s. So the lane sees nothing after about 30–33 s before close.
- The final ~30 s book is **unobserved** in every source we hold.

## Lean-side (favourite) buys by time and price band

| t (s) | ask band | steps | windows | win rate | mean ask | side mid | net/ct after fee | 95 % CI | win − mid |
|---|---|---|---|---|---|---|---|---|---|
| 150–200 | .85–.95 | 204 | 66 | .917 | .894 | .888 | +0.013 | −0.055, +0.066 | +0.029 |
| 150–200 | ≥ .95 | 219 | 48 | .982 | .976 | .970 | +0.004 | −0.037, +0.024 | +0.011 |
| 200–240 | .85–.95 | 135 | 49 | .844 | .900 | .894 | −0.064 | −0.200, +0.047 | −0.049 |
| 200–240 | ≥ .95 | 153 | 54 | .974 | .980 | .975 | −0.008 | −0.057, +0.019 | −0.001 |
| 240–268 | .70–.85 | 47 | 23 | .702 | .773 | .763 | −0.087 | −0.283, +0.068 | −0.061 |
| 240–268 | .85–.95 | 40 | 21 | .825 | .901 | .894 | −0.085 | −0.281, +0.064 | −0.069 |
| 240–268 | ≥ .95 | 60 | 29 | .917 | .980 | .975 | **−0.065** | −0.166, +0.017 | **−0.058** |

Bands below .70 are in `cutoff33_out.txt`. Every one of them is negative.

## Reading: favourite-chasing, not edge

- **The market does not under-price late favourites in this sample. If anything it over-prices them.**
  - In the last observed 30 s before the cutoff (t 240–268), lean-side win rates sit **below** the side mid in every band.
  - The ≥ .95 band won 91.7 % at a mean ask of .980.
- The earlier "+$0.014/ct, zero losses" figure for the ≥ .95 band used one last step per window (24 windows). Using every step changes the answer:
  - the same band loses −$0.065/ct;
  - a handful of reversals cost about 50 wins each.
- **Break-even arithmetic** for ask .984 after fee: the loss rate must stay at or below 1.44 %.
  - With 24 independent windows and 0 losses, the 95 % upper bound is 12.5 %.
  - The sample cannot show that the tail is small enough. The all-steps evidence says it is not.
- 8 of 47 windows with a step at or after 240 s had their lean side **lose after** the last logged step. Late-window reversals are common enough to matter at these prices.
- The only cell with a positive point estimate is 150–200 s, .85–.95, which is +$0.013/ct with a CI spanning zero. That is earlier than the cutoff, so the cutoff cannot block it.

## Answer

- **There is no evidence that the 33 s cutoff blocks economically attractive opportunities.**
  - Over the last 60 s we *do* observe, late favourite buying is negative or zero after fees.
  - The market mid is, if anything, over-confident on the favourite.
- **What the cutoff hides is unobservable, not shown to be bad.**
  - In the final 30 s the settlement average is mostly fixed: the candle-based p reaches Brier 0.095 at t 285 and 0.000 at t 295.
  - Whether asks then sit below p − fee is unknown. Maker fill probability there is also unknown, and adverse selection is likely: 10 of our 27 maker fills came less than 1 s after insert.
- Favourite-chasing (buying a ≥ .95 ask because it usually wins) is **not** edge. Edge would need the win rate to exceed ask + fee with a tail bound tighter than about 1.4 %. Nothing in hand shows that.

## Data still missing

1. **Top-of-book and depth for the final 30 s of each window.** The calibration capture on the read-only recorder (`pmus-ws-evidence-recorder`, top-5 depth on change plus public trades) was confirmed running from its status log lines:
   - 0 refusals;
   - about 18 MB written by 14:59Z on 12-10;
   - only about 6 settled windows at that time.

   Its files live on the service volume and are not exposed through logs. No read-only export path was used (a fork/exec would be a write-capable action). **They were not retrieved for this analysis.** An owner-approved copy-off of `calib/` is needed.
2. Public trade prints in the last 30 s, to estimate the maker fill rate and adverse selection at those prices.
3. About 300 or more windows of the above. The break-even loss rate is about 1.4 %. Bounding it at that level needs roughly 3/0.014 ≈ 210 loss-free independent windows at the *same* price level, before any multiple-testing allowance.
4. Raw 1-s BRTI, which the venue does not serve (see `settle/SETTLE.md`). Without it, the in-window settlement average cannot be reconstructed exactly.

Until (1)–(3) exist, the cutoff should stay as it is. Moving it would be a risk change without economic evidence.
