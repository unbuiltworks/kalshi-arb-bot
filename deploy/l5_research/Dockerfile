# l5-research: one-shot research job (Railway restart policy NEVER). Build from the repo root:
#   docker build -f deploy/l5_research/Dockerfile -t l5-research .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir boto3==1.35.99 && useradd -m -u 10001 app
WORKDIR /app
COPY deploy/l5_research/l5_research.py deploy/l5_research/c4_window_fills.json /app/
COPY analysis/recorder/c123/tools/sim.py /app/tools/sim.py
USER app
ENTRYPOINT ["python", "-I", "/app/l5_research.py"]
