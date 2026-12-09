"""Allowlisted runtime attestation: no secret leaks, allowlist only, stable
hash, verifier, and no trading behaviour change."""
import hashlib
import json
import os
import random
import string
import subprocess
import sys

import pytest

from src import l5_runtime_attest as A

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import verify_runtime_attest as V  # noqa: E402

SECRET_NAMES = ["KALSHI_API_KEY", "KALSHI_PRIVATE_KEY", "PMUS_API_SECRET",
                "DATABASE_URL", "L5_HALT_URL", "L5_ACCOUNT_RISK_URL",
                "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "PMUS_Q1_SESSION_ID",
                "PMUS_Q1_ARM", "L5_BTC5M_PASSWORD", "L5_SUBMIT_PAUSE_TOKEN",
                "l5_submit_pause", "L5_SHADOW_ONLY ", "RAILWAY_TOKEN"]


def _secret(rng):
    return "SECRET" + "".join(rng.choice(string.ascii_letters + string.digits)
                              for _ in range(40))


def test_fuzz_no_secret_leaks():
    rng = random.Random(1234)
    for _ in range(300):
        env = {}
        secrets_ = []
        for n in SECRET_NAMES + ["X_%d" % rng.randrange(10**6)]:
            env[n] = _secret(rng)
            secrets_.append(env[n])
        # random secret-like names
        for _ in range(5):
            n = "".join(rng.choice(string.ascii_uppercase + "_")
                        for _ in range(rng.randrange(3, 30)))
            if n in A.VALUE_KEYS or n in A.HASH_KEYS:
                continue
            env[n] = _secret(rng)
            secrets_.append(env[n])
        # an envelope carrying a secret-looking field: hash only
        env["L5_PERSISTENT_ENVELOPE"] = json.dumps(
            {"nonce": "camp-env-ab12", "api_key": secrets_[0]})
        env["L5_BTC5M_CAMPAIGN"] = "ON"
        out = A.line(env)
        for s in secrets_:
            assert s not in out
        assert "api_key" not in out


def test_allowlist_only():
    env = {k: "v" for k in A.VALUE_KEYS + A.HASH_KEYS}
    env.update({"OTHER": "x", "KALSHI_API_KEY": "k"})
    m = A.attested_map(env)
    assert set(m) == set(A.VALUE_KEYS) | set(A.HASH_KEYS) | {A.RESIDENT_FILE_KEY}
    for k in A.HASH_KEYS:
        assert set(m[k]) == {"sha256", "id"}
    # unset is attested as None
    assert all(v is None for v in A.attested_map({}).values())


def test_long_or_binary_value_is_hashed():
    env = {"L5_SUBMIT_PAUSE": "a" * 500, "L5_SHADOW_ONLY": "1\n2"}
    m = A.attested_map(env)
    assert "value" not in m["L5_SUBMIT_PAUSE"]
    assert "value" not in m["L5_SHADOW_ONLY"]


def test_stable_hash():
    env = {"L5_BTC5M_CAMPAIGN": "ON", "L5_BTC5M_NOT_AFTER": "2026-12-08T08:15:00Z",
           "L5_PERSISTENT_ENVELOPE": '{"nonce":"n-1"}'}
    a = A.build(env)
    b = A.build(dict(reversed(list(env.items()))) | {"NOISE": "z"}, "periodic")
    assert a["map_sha256"] == b["map_sha256"]
    assert a["map_sha256"] == hashlib.sha256(
        A.canonical(a["keys"]).encode()).hexdigest()
    assert a["map_sha256"] != A.build(dict(env, L5_BTC5M_CAMPAIGN="OFF"))["map_sha256"]
    assert a["keys"]["L5_PERSISTENT_ENVELOPE"]["id"] == "n-1"


def test_single_line_and_emit_never_raises():
    s = A.line({"L5_BTC5M_CAMPAIGN": "ON"})
    assert "\n" not in s and s.startswith("L5_RUNTIME_ATTEST {")
    got = []
    A.emit("boot", got.append)
    assert len(got) == 1 and got[0].startswith(A.KIND)


def test_start_boot_and_on_demand():
    got = []
    wake = A.start(got.append, install_signal=False)
    assert len(got) == 1
    wake.set()
    import time
    for _ in range(50):
        if len(got) > 1:
            break
        time.sleep(0.02)
    assert '"reason":"on_demand"' in got[-1]


def test_interval_bounds():
    assert A.interval_s({}) == A.DEFAULT_INTERVAL_S
    assert A.interval_s({A.INTERVAL_ENV: "5"}) == A.DEFAULT_INTERVAL_S
    assert A.interval_s({A.INTERVAL_ENV: "600"}) == 600.0


def _pkg():
    import datetime as dt
    sys.path.insert(0, ROOT)
    from scripts import l5_btc5m_arming_package as G
    t0 = dt.datetime(2026, 12, 8, 9, 0, tzinfo=dt.timezone.utc)
    vars_ = G.build(t0, "c-1", "dep-1", t0 - dt.timedelta(minutes=10))
    return {"variables": vars_, "also": {"L5_BTC5M_CAMPAIGN": "ON"}}


def test_verifier_pass_and_fail(tmp_path):
    pkg = _pkg()
    v = pkg["variables"]
    env = {"L5_PERSISTENT_ENVELOPE": v["L5_PERSISTENT_ENVELOPE"],
           "L5_CAMPAIGN_APPROVAL": v["L5_CAMPAIGN_APPROVAL_BTC5M"],
           "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN": v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
           "L5_BTC5M_CAMPAIGN_LOSS_HALT": v["L5_BTC5M_CAMPAIGN_LOSS_HALT"],
           "L5_BTC5M_NOT_AFTER": v["L5_BTC5M_NOT_AFTER"],
           "L5_LIVE_AUTH_NOT_AFTER": v["L5_LIVE_AUTH_NOT_AFTER"],
           "L5_BTC5M_CAMPAIGN": "ON", "RAILWAY_GIT_COMMIT_SHA": "abc123def"}
    logs = tmp_path / "logs.txt"
    logs.write_text("2026-12-08T08:51Z noise\n2026-12-08T08:51Z " + A.line(env) + "\n")
    p = tmp_path / "pkg.json"
    p.write_text(json.dumps(pkg))
    rc = V.main(["--logs", str(logs), "--package", str(p), "--sha", "abc123",
                 "--expect", "L5_SUBMIT_PAUSE=<unset>"])
    assert rc == 0
    rows = V.verify(V.last_attest(logs.read_text()), pkg, "abc123", {})
    assert all(ok for _, ok, _ in rows) and len(rows) >= 8
    env["L5_PERSISTENT_ENVELOPE"] = v["L5_PERSISTENT_ENVELOPE"] + " "
    env["L5_BTC5M_CAMPAIGN"] = "OFF"
    rows = dict((k, ok) for k, ok, _ in
                V.verify(json.loads(A.line(env)[len(A.KIND) + 1:]), pkg, "zzz", {}))
    assert rows["L5_PERSISTENT_ENVELOPE"] is False
    assert rows["L5_BTC5M_CAMPAIGN"] is False
    assert rows["RAILWAY_GIT_COMMIT_SHA"] is False
    assert rows["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"] is True


def test_verifier_tampered_map_fails():
    att = A.build({"L5_BTC5M_CAMPAIGN": "ON"})
    att["keys"]["L5_BTC5M_CAMPAIGN"] = {"value": "OFF"}
    rows = dict((k, ok) for k, ok, _ in V.verify(att, None, None, {}))
    assert rows["map_sha256"] is False


def test_trading_behaviour_unchanged():
    """The attestation module imports nothing from the trading stack and
    only reads os.environ; the runner hook is a guarded, reporting-only
    call placed before any executor is built."""
    src = open(os.path.join(ROOT, "src", "l5_runtime_attest.py")).read()
    for mod in ("l5_btc5m_execution", "l5_btc5m_runner", "l5_pmus_transport",
                "requests", "l5_persistent_mode", "os.environ[", "putenv",
                "os.environ.update", "setdefault"):
        assert mod not in src
    run = open(os.path.join(ROOT, "src", "l5_btc5m_runner.py")).read()
    assert run.count("RATTEST.") == 1 and "RATTEST.start()" in run
    before = dict(os.environ)
    A.build()
    assert dict(os.environ) == before


def test_module_is_in_the_live_image():
    df = open(os.path.join(ROOT, "deploy", "l5_btc5m_live", "Dockerfile")).read()
    assert "COPY src/l5_runtime_attest.py src/l5_runtime_attest.py" in df


# --- resident campaign file hash (RC combined) ---------------------------
def test_resident_file_absent_reports_null(tmp_path):
    from src import l5_runtime_attest as A
    assert A.attested_map({})[A.RESIDENT_FILE_KEY] is None
    env = {A.RESIDENT_FILE_ENV: str(tmp_path / "missing.json")}
    assert A.attested_map(env)[A.RESIDENT_FILE_KEY] is None


def test_resident_file_hashed_not_printed(tmp_path):
    import hashlib
    from src import l5_runtime_attest as A
    from src import l5_btc5m_resident_arming as RA
    assert A.RESIDENT_FILE_ENV == RA.FILE_ENV
    secretish = b'{"payload": {"envelope": "CONTENT-MARKER-XYZ"}, "sig": "ab"}'
    f = tmp_path / "campaign.json"
    f.write_bytes(secretish)
    env = {A.RESIDENT_FILE_ENV: str(f)}
    m = A.attested_map(env)
    assert m[A.RESIDENT_FILE_KEY] == hashlib.sha256(secretish).hexdigest()
    ln = A.line(env)
    assert "CONTENT-MARKER-XYZ" not in ln
    assert hashlib.sha256(secretish).hexdigest() in ln
