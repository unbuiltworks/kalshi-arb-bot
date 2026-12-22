# BTC5m fill evidence

Research tools only. Do not install these packages in a service or pass any output into the order ledger. No keys, requests, connections or live orders are needed. The offline SDK dispatch tests and the queue model have different purposes.

- [Official Polymarket US Python SDK](https://github.com/Polymarket/polymarket-us-python) version 2.4.1 dispatches local recorded frames. The adapter uses the SDK's internal receive method. Recheck it before upgrades. The SDK is not an authenticity check.
- [HftBacktest](https://github.com/nkaz001/hftbacktest) version 2.4.4 handles order delays, partial fills and cancellation. See its [queue and exchange assumptions](https://hftbacktest.readthedocs.io/en/latest/order_fill.html). The simulator cannot move the recorded market.

## Reproduce

Use a separate CPython 3.12 environment from the repository root. No production requirements change.

~~~sh
p=analysis/l5/btc5m/fill_evidence
python3.12 -m venv /tmp/l5-fill-research
. /tmp/l5-fill-research/bin/activate
python -m pip install --only-binary=:all: -r "$p/requirements.txt" pytest
python -m pytest -q "$p/check.py"
python -m analysis.l5.btc5m.fill_evidence.replay "$p/example.jsonl" synthetic-book --qty .50 --entry-ms 20 --response-ms 20
python -m analysis.l5.btc5m.fill_evidence.touch --campaign-f tests/fixtures/l5_campaign_f_20261220_depth.json --entry-ms 100 --response-ms 100
~~~

The explicit test target keeps optional dependencies outside the standard suite. In the synthetic example an UP order for 0.50 joins behind 0.40. An aggressive sale of 0.60 at that price leaves 0.30 of our order outstanding. The one-tick-lower order gets nothing. These are independent simulations.

## Evidence inputs

Use a single clean segment for one market from first decision through the observation horizon. Keep receipt order. Never concatenate different versions of the same tape. The replay accepts local JSONL or gzip JSONL.

1. Raw public frames with fields `recv_t` in seconds and `frame` containing `marketData` or `trade`. The adapter keeps up to five levels. It checks nested taker side and conflicts with maker side.
2. Existing calibration rows with `slug`, `recv_t`, and `kind` equal to depth or trade. Trades must carry `public: true`. Unknown aggressors are counted and ignored. A missing side in past records cannot be reconstructed from price alone.
3. Full md_capture v1 records with receive-wall nanoseconds. Book and trade rows use the original fields. Gaps inside the chosen segment, out-of-order events and duplicate trade IDs cause refusal. An archive without IDs cannot prove print uniqueness. Do not use resnap markers as new depth. Treat missing coverage, ambiguous same-time events and large observation gaps as unknown.

For private frame checks call `frames.check_updates(frames, owned)` offline. Supply an existing exact venue-order-ID to market mapping and prefilter to order subscription messages. The function compares SDK dispatch with L5's classification and extracts owned execution hints. Only aggregate counts leave the function. Never mix these messages into the public feed, post them on issues, infer ownership by price or book a fill from a hint.

## Comparison boundaries

The first book sets both counterfactual prices. DOWN is represented by a sell in the YES book. Quantities are modeled in hundredths. A missing depth level outside the recorded range gives unknown. Each price and side is run independently. There is no strategy feedback, capital check, own-order interaction, settlement, fee forecast or reward credit. For an observed order, subtract our own visible quantity from any reference queue separately if applicable.

Both clocks use receipt time because the recorder does not establish exchange latency on all frames. Exchange timestamps never backdate a trade. Entry and response delays are assumptions. Optional --cancel-ms starts at the first decision and uses the same entry delay for the cancel. An observed fill after the request can have happened before the request at the exchange. Cumulative filled quantity comes from the order's remaining quantity. No fill or cancellation is assumed past the last observation.

The touch diagnostic uses independent 0.50 orders and requests cancellation after 30 seconds from placement, independent of first fill. It can also read --steps with one redacted L5 STEP JSON object per line, starting with the first two-sided placement. Only the market, placed sides, t_in_window_s, and depth_at_decision prices and quantities are needed. This is a sensitivity check on sparse snapshots. It cannot calibrate fills without trades, actual order lifetimes and deeper queue data.

Before making an execution change, compare a fixed rule with the actual orders at their original timestamps, including partial fills, unfilled cancellations, ambiguous orders and gaps. Score false fills, misses, quantity error and fill timing separately on held-out windows. Only venue reconciliation can establish realized economics.
