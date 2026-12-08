# 18:45Z holdout (12 windows 1845z-1940z), evaluated after the frozen commit 278d7a14

Sim, strict fills, per share (optimistic identical except markouts):
| Policy | filled | strands | net/window | markout +5/+20/+60 s |
|---|---|---|---|---|
| FAV_JOIN (frozen) | 12 | 0 | +0.0400 | +0.018/+0.023/+0.058 |
| UP_JOIN | 12 | 0 | +0.0400 | -0.007/-0.003/+0.038 |
| DOG_JOIN | 12 | 1 (1915z) | +0.0025 | -0.021/-0.021/-0.027 |
| fav 2/3 ticks behind | 11/10 | 0 | +0.037/+0.033 | |
Registered criterion (FAV > DOG and > UP and > 0): NOT MET (ties UP_JOIN).
Decision-time sensitivity again unstable: at +20 s FAV -0.026, at +30 s FAV -0.075 (DOG -0.023).
Stable across train and holdout only: conditional-on-fill markouts are positive for favourite
openings and negative for underdog openings. Settlement EV difference is not distinguishable from noise.

bc2849fb floor (0.40) on the actual holdout openings: refuses 1920z UP 0.27, 1925z UP 0.32,
1930z DOWN 0.38, 1940z UP 0.38 (all four paired, -$0.0122 if dropped); does not catch the only
strand (1915z DOWN 0.40, not below 0.40). Result: fails on holdout; keep default-off.
