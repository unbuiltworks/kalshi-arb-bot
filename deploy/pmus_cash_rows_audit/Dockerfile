# Read-only audit of the non-trade cash rows: GET only, once, then exit.
#
# The only signed transport in this image is pmus_auth.ReadOnlyTransport,
# which raises PermissionError on any method but GET. l5_pmus_transport,
# every executor, order body, preview gate and authorization ledger are
# DELIBERATELY absent (tests/test_pmus_cash_rows_audit_readonly.py pins
# the COPY list): there is nothing here that could place or cancel an order.
#
# Host: the existing pmus-readonly-recovery service, restart policy NEVER.
FROM python:3.11-slim

WORKDIR /app

# signing only
RUN pip install --no-cache-dir "cryptography>=42"

COPY src/__init__.py src/__init__.py
COPY src/pmus_auth.py src/pmus_auth.py
COPY src/l5_realized_bridge.py src/l5_realized_bridge.py
COPY src/l5_series_registry.py src/l5_series_registry.py
COPY scripts/__init__.py scripts/__init__.py
COPY scripts/pmus_readonly_recovery.py scripts/pmus_readonly_recovery.py
COPY scripts/pmus_account_reconcile_readonly.py scripts/pmus_account_reconcile_readonly.py
COPY scripts/pmus_cash_rows_audit_readonly.py scripts/pmus_cash_rows_audit_readonly.py

ENV PYTHONUNBUFFERED=1
CMD ["python3", "-m", "scripts.pmus_cash_rows_audit_readonly"]
