# BTC5m Campaign F, Dec 20 UTC

From Railway session reports, terminal fees, MH_FALLBACK decisions and the five midwindow settlements plus the final recovery settlement. Account statement and reward credits were not independently checked. The immediate SETTLE_RECON reads were unverified. Final quantities reproduce the settled P&L below after fees once.

|UTC|UP|DOWN|cost|fee|settled|bounded replay off|extend|at bid + extend|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|1500|.88|1|.8306|0|.0494|.0276|.0319|.0145|
|1505|.56|.56|.503|.01|.047|.015|.015|-.0378|
|1510|.62|.62|.615|.01|-.005|.026|.0507|-.0458|
|1515|0|.5|.125|0|-.125|-.025|-.025|-.145|
|1520|.5|0|.145|0|-.145|-.21|-.21|-.155|
|1525|.55|.55|.525|.01|.015|.0145|.0225|-.0439|
|Total|||2.7436|.03|-.1636|-.1519|-.1149|-.4130|

Replay uses UP, DOWN, DOWN, UP, DOWN, UP. Run with L5_DEPTH_ROWS=$PWD/tests/fixtures/l5_campaign_f_20261220_depth.json and L5_TRACE_OUT pointing to an empty directory via python -m pytest -q tests/test_l5_btc5m_queue_harness.py. Old a8863cd93 awarded 12 queue fills, d098cee22 zero on identical inputs across 72 runs. Six terminal payoff vectors changed. Removing future opening quotes and expiring quotes after 10s changed 44 further vectors relative to d098cee22. No prints, synthetic authenticated depth, incomplete paths, no inference of actual execution. The 1515 and 1520 observations end at 162.01 and 140.03 seconds. The four alpha settings are sensitivity checks on the same six windows.

1515 only one eligible full recovery observation at .79. Trigger waited, next .82 exceeded unit loss limit. 1520 .72 at 19 ticks then .77 at 24 ticks, cancellation pending, next .80 excluded. 1525 same initial price and ticks, stayed .72 and eventually filled .66. Never assume a cancel acknowledgement or a marketable quote guarantees execution. A smaller quantity alone cannot waive unit loss limits. Fixed .04 recovery allowance cannot cap an unfilled loss. With other results unchanged, total stranded losses must fall below .1064, a 60.59% reduction to break even. Even a hypothetical .04 loss on each fails without the best window. No parameter promotion.
