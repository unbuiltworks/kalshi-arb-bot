# PMUS live book vs international proxy path (research comparison)

steps compared: 4479 in 131 windows (of 4479 live steps)
PMUS mid - proxy mid: mean -0.0005, median -0.0000, MAD 0.0360, |diff|<=1c 32.9%, <=2c 48.9%, <=5c 79.2%, corr 0.9813

by time bucket (mean |PMUS - proxy|):
| s | n | mean_abs | mean |
|---|---|---|---|
| [0, 60) | 972 | 0.0354 | -0.0027 |
| [60, 120) | 1200 | 0.0338 | -0.0037 |
| [120, 180) | 1192 | 0.0337 | 0.0004 |
| [180, 240) | 912 | 0.0389 | 0.0039 |
| [240, 301) | 203 | 0.052 | 0.0036 |

lead/lag: mean |PMUS mid(t) - proxy mid(t - k)| (k>0: proxy earlier)
  k=-10 s: mean|diff| 0.0531 (n=4479)
  k= -5 s: mean|diff| 0.0316 (n=4479)
  k= -3 s: mean|diff| 0.0243 (n=4479)
  k= -2 s: mean|diff| 0.0253 (n=4479)
  k= -1 s: mean|diff| 0.0296 (n=4479)
  k= +0 s: mean|diff| 0.0360 (n=4479)
  k= +1 s: mean|diff| 0.0422 (n=4479)
  k= +2 s: mean|diff| 0.0477 (n=4479)
  k= +3 s: mean|diff| 0.0531 (n=4479)
  k= +5 s: mean|diff| 0.0605 (n=4479)
  k=+10 s: mean|diff| 0.0776 (n=4479)

outcome concordance PMUS (BRTI) vs international (Chainlink): 2391 / 2418 = 0.9888 (windows known on both)
PMUS UP rate 0.4955, intl UP rate 0.4950 on the overlap

DIRECT PMUS check on our live steps (PMUS mid, PMUS outcome; 131 windows): favourite residual won - q
| t | steps | windows | mean_q | resid [95% CI] |
|---|---|---|---|---|
| [0, 60) | 972 | 127 | 0.64 | -0.0320 [-0.1009,+0.0324] |
| [60, 120) | 1200 | 117 | 0.716 | -0.0103 [-0.0753,+0.0503] |
| [120, 180) | 1192 | 114 | 0.788 | +0.0077 [-0.0473,+0.0629] |
| [180, 240) | 912 | 111 | 0.831 | +0.0200 [-0.0391,+0.0711] |
| [240, 301) | 203 | 55 | 0.868 | -0.0654 [-0.1679,+0.0231] |
| ALL | 4479 | 131 | 0.749 | -0.0065 [-0.0463,+0.0342] |
