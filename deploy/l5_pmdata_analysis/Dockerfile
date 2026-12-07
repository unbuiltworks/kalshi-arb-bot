# One-shot, non-trading PMData analysis (derived outputs only). Copies ONLY the read-only event_data analysis
# modules and the entry script. No venue/trading code, no credentials; networking is blocked in-process.
FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir numpy==2.2.6 pandas==2.2.3 pyarrow==19.0.1
COPY scripts/l5_btc5m_eval/event_data/hbt_adapter.py /app/event_data/hbt_adapter.py
COPY scripts/l5_btc5m_eval/event_data/hbt_benchmark.py /app/event_data/hbt_benchmark.py
COPY scripts/l5_btc5m_eval/event_data/pmus_event_audit.py /app/event_data/pmus_event_audit.py
COPY scripts/l5_btc5m_eval/event_data/pmdata_summary.py /app/event_data/pmdata_summary.py
# pure helpers (stdlib only, no I/O, not wired into any live path): payoff optimizer + lock-experiment replay
COPY src/l5_payoff_optimizer.py /app/event_data/l5_payoff_optimizer.py
COPY deploy/l5_pmdata_analysis/lock_experiment.py /app/event_data/lock_experiment.py
COPY deploy/l5_pmdata_analysis/pmdata_analysis.py /app/pmdata_analysis.py
CMD ["python3", "-I", "/app/pmdata_analysis.py"]
