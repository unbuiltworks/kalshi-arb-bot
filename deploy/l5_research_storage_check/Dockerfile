FROM python:3.11-slim
WORKDIR /app
COPY deploy/l5_research_storage_check/io_probe.py /app/storage_check.py
CMD ["python3", "-I", "/app/storage_check.py"]
