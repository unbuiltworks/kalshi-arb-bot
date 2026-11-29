# L5 read-only recorder service. KEYLESS: standard library only, no
# third-party package, no secrets, and only the recorder modules plus the one
# pure resolver module they import are copied in - no trading code is in
# the image at all.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    L5_REC_DIR=/data MKT_SRC_ROOT=/app

WORKDIR /app
COPY deploy/l5_recorder/rec_common.py deploy/l5_recorder/rec_slates.py \
     deploy/l5_recorder/rec_pairs.py deploy/l5_recorder/rec_mkts.py \
     deploy/l5_recorder/rec_crypto.py deploy/l5_recorder/recorder_main.py \
     deploy/l5_recorder/rec_fetch.py /app/deploy/l5_recorder/
COPY src/pmus_market_types.py /app/src/pmus_market_types.py

# Unprivileged user. The process STARTS as root only to take ownership of
# the mounted volume (Railway mounts volumes root-owned), then drops to
# uid 10001 before any network or file work (recorder_main.drop_privileges).
RUN useradd --uid 10001 --user-group --no-create-home rec \
 && mkdir -p /data && chown 10001:10001 /data

EXPOSE 8080
CMD ["python3", "-I", "/app/deploy/l5_recorder/recorder_main.py"]
