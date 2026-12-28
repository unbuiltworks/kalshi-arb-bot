#!/usr/bin/env python3
"""OFFLINE economics comparison of the twelve allowed INDEPENDENT ACCUMULATION V1 configurations.

Thin entry point for tests/l5_btc5m_independent_economics.py (the harness, its path model, its fill models
and its fee labels are stated there). EVERY FIGURE IS SIMULATED: nothing here is a trading result, and the
script reads nothing live, arms nothing and changes no setting.

    PYTHONDONTWRITEBYTECODE=1 python3 scripts/l5_btc5m_independent_economics.py --out /path/result.json
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if __name__ == "__main__":
    from tests import l5_btc5m_independent_economics as ECON
    raise SystemExit(ECON.main(sys.argv[1:]))
