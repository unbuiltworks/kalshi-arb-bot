# One-shot, non-trading PMData first-batch downloader (stdlib only). Copies ONLY the PMData modules,
# the quota config, the pinned batch manifest and the historical ledger. No trading/venue code.
FROM python:3.11-slim
WORKDIR /app
COPY scripts/l5_btc5m_eval/event_data/pmdata_fetch.py /app/event_data/pmdata_fetch.py
COPY scripts/l5_btc5m_eval/event_data/pmdata_cache.py /app/event_data/pmdata_cache.py
COPY scripts/l5_btc5m_eval/event_data/quota_buckets.json /app/event_data/quota_buckets.json
COPY reports/evidence/pmdata_20261206/download_ledger.jsonl /app/historical_ledger.jsonl
COPY deploy/l5_pmdata_downloader/batch_btc5m_hist_001.json /app/batch_btc5m_hist_001.json
COPY deploy/l5_pmdata_downloader/pmdata_download.py /app/pmdata_download.py
CMD ["python3", "-I", "/app/pmdata_download.py"]
