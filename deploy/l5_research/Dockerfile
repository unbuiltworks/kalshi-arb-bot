# l5-research: one-shot, read-only research job (Railway restart policy NEVER). Build from the repo root:
#   docker build -f deploy/l5_research/Dockerfile -t l5-research .
# c6_harness/ is the C6 ablation entry point and the files it loads, copied verbatim from
# origin/dev/l5-btc5m-c6-integrated at the commit in c6_harness/PIN, plus _code_ref trees (C2, C4) in
# c6_harness/refs/<sha> (refs/PINS). Only scripts/l5_btc5m_c6_ablation.py is adapted (patch_harness.py: no git).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY deploy/l5_research/c6_harness/requirements.txt /tmp/c6-requirements.txt
RUN pip install --no-cache-dir boto3==1.35.99 -r /tmp/c6-requirements.txt && useradd -m -u 10001 app
WORKDIR /app
COPY deploy/l5_research/l5_research.py deploy/l5_research/c4_window_fills.json /app/
COPY analysis/recorder/c123/tools/sim.py /app/tools/sim.py
COPY deploy/l5_research/c6_harness /app/c6_harness
USER app
ENTRYPOINT ["python", "-I", "/app/l5_research.py"]
