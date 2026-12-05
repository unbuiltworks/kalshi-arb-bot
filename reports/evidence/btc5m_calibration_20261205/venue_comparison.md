# PMUS live book vs international proxy path (research comparison)

steps compared: 4063 in 120 windows (of 4063 live steps)
PMUS mid - proxy mid: mean -0.0016, median -0.0000, MAD 0.0358, |diff|<=1c 32.7%, <=2c 48.7%, <=5c 78.9%, corr 0.9821

by time bucket (mean |PMUS - proxy|):
| s | n | mean_abs | mean |
|---|---|---|---|
| [0, 60) | 894 | 0.036 | -0.0039 |
| [60, 120) | 1097 | 0.0331 | -0.0054 |
| [120, 180) | 1086 | 0.0337 | 0.0003 |
| [180, 240) | 813 | 0.0381 | 0.0029 |
| [240, 301) | 173 | 0.055 | 0.0021 |

lead/lag: mean |PMUS mid(t) - proxy mid(t - k)| (k>0: proxy earlier)
  k=-10 s: mean|diff| 0.0527 (n=4063)
  k= -5 s: mean|diff| 0.0315 (n=4063)
  k= -3 s: mean|diff| 0.0239 (n=4063)
  k= -2 s: mean|diff| 0.0249 (n=4063)
  k= -1 s: mean|diff| 0.0292 (n=4063)
  k= +0 s: mean|diff| 0.0358 (n=4063)
  k= +1 s: mean|diff| 0.0422 (n=4063)
  k= +2 s: mean|diff| 0.0479 (n=4063)
  k= +3 s: mean|diff| 0.0534 (n=4063)
  k= +5 s: mean|diff| 0.0606 (n=4063)
  k=+10 s: mean|diff| 0.0773 (n=4063)

outcome concordance PMUS (BRTI) vs international (Chainlink): 175 / 176 = 0.9943 (windows known on both)
PMUS UP rate 0.4489, intl UP rate 0.4432 on the overlap

DIRECT PMUS check on our live steps (PMUS mid, PMUS outcome; 120 windows): favourite residual won - q
| t | steps | windows | mean_q | resid [95% CI] |
|---|---|---|---|---|
| [0, 60) | 894 | 116 | 0.644 | -0.0298 [-0.0989,+0.0396] |
| [60, 120) | 1097 | 106 | 0.721 | -0.0140 [-0.0811,+0.0552] |
| [120, 180) | 1086 | 103 | 0.794 | +0.0150 [-0.0462,+0.0675] |
| [180, 240) | 813 | 100 | 0.833 | +0.0172 [-0.0473,+0.0738] |
| [240, 301) | 173 | 47 | 0.859 | -0.0558 [-0.1564,+0.0416] |
| ALL | 4063 | 120 | 0.752 | -0.0053 [-0.0463,+0.0366] |
