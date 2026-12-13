"""Offline tests for deploy/l5_research (synthetic export; local-dir backend and moto S3; no network)."""
import datetime as dt
import gzip
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("l5_research", ROOT / "deploy/l5_research/l5_research.py")
UTC = dt.timezone.utc
PREFIX = "recorder-export/20261213T1300Z_20261213T1400Z"
T_A = dt.datetime(2026, 12, 13, 13, 25, tzinfo=UTC).timestamp()


def load():
    mod = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(mod)
    return mod


def slug(t0):
    return "cpc-btc-updown-5m-" + dt.datetime.fromtimestamp(t0, UTC).strftime("%Y-%m-%d-%H%M") + "z"


def md_records(gap_at=None, markers=()):
    recs = []
    for m, a, b in markers:
        recs.append({"k": "gap", "m": m, "rw": int(b * 1e9), "reason": "ws_reconnect",
                     "start_rw": int(a * 1e9), "end_rw": int(b * 1e9), "n": 1})
    for t0 in (T_A, T_A + 300):
        m = slug(t0)
        for i in range(-30, 160):
            t = t0 + 2 * i
            if gap_at is not None and t0 == T_A and gap_at <= t < gap_at + 90:
                continue
            bid = 0.40 if i < 60 else 0.30
            recs.append({"k": "book", "m": m, "rw": int(t * 1e9), "xt": int(t * 1e9),
                         "b": [[str(bid), "50"], [str(round(bid - .01, 2)), "80"]],
                         "a": [[str(round(bid + .01, 2)), "40"], [str(round(bid + .02, 2)), "60"]]})
            if i % 5 == 0 and i > 0:
                # sells hit the UP bid; buys lift the UP ask
                recs.append({"k": "trade", "m": m, "rw": int((t + 1) * 1e9), "xt": int((t + 1) * 1e9),
                             "px": str(bid), "qty": "30", "side": "SELL"})
                recs.append({"k": "trade", "m": m, "rw": int((t + 1.5) * 1e9), "xt": None,
                             "px": str(round(bid + .01, 2)), "qty": "30", "side": "BUY"})
    recs.sort(key=lambda r: r["rw"])
    return recs


def build_export(root: Path, gap_at=None, markers=()):
    base = root / PREFIX
    (base / "md").mkdir(parents=True)
    (base / "calib").mkdir(parents=True)
    md = md_records(gap_at, markers)
    raw = "".join(json.dumps(r) + "\n" for r in md).encode()
    gz = gzip.compress(raw, mtime=0)
    (base / "md/md_20261213T130000_1_00001.jsonl.gz").write_bytes(gz)
    cal = [{"kind": "settle", "slug": slug(T_A), "settlement_price": 100, "price_to_beat": 101,
            "recv_t": T_A + 310},
           {"kind": "settle", "slug": slug(T_A + 300), "settlement_price": 102, "price_to_beat": 101,
            "recv_t": T_A + 610}]
    craw = "".join(json.dumps(r) + "\n" for r in cal).encode()
    (base / "calib/btc5m_20261213_13.jsonl").write_bytes(craw)
    hours = lambda a, b: {"2026-12-13T13Z": {"first_recv": a, "last_recv": b}}
    files = [{"key": "md/md_20261213T130000.jsonl.gz", "source": "md", "bytes": len(gz),
              "sha256": hashlib.sha256(gz).hexdigest(), "records": len(md),
              "hours": hours(md[0]["rw"] / 1e9, md[-1]["rw"] / 1e9)},
             {"key": "calib/btc5m_20261213_13.jsonl", "source": "calib", "bytes": len(craw),
              "sha256": hashlib.sha256(craw).hexdigest(), "records": 2,
              "hours": hours(T_A + 310, T_A + 610)}]
    # recorder names md objects <name-before-first-dot>.jsonl.gz
    (base / "md/md_20261213T130000_1_00001.jsonl.gz").rename(base / "md/md_20261213T130000.jsonl.gz")
    man = {"schema": 2, "start": "2026-12-13T13:00:00+00:00", "end": "2026-12-13T14:00:00+00:00",
           "files": files}
    mb = json.dumps(man, indent=1, sort_keys=True).encode()
    (base / "MANIFEST.json").write_bytes(mb)
    (base / "COMPLETE.json").write_text(json.dumps({"manifest_sha256": hashlib.sha256(mb).hexdigest(),
                                                    "objects": len(files)}))
    fills = {"windows": {
        "1325z": {"net_own_oracle": -0.2, "fills": [
            {"fill_t": "13:25:20.000", "side": "UP", "px": 0.55, "qty": 0.5}]},
        "1330z": {"net_own_oracle": 0.05, "fills": [
            {"fill_t": "13:30:10.000", "side": "UP", "px": 0.35, "qty": 0.5},
            {"fill_t": "13:31:00.000", "side": "DOWN", "px": 0.38, "qty": 0.5}]}}}
    fp = root / "fills.json"
    fp.write_text(json.dumps(fills))
    return base, fp


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith(("AWS_", "L5_UPLOAD_S3_")) or k in ("BUCKET", "ENDPOINT"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("EXPORT_PREFIX", PREFIX)
    monkeypatch.setenv("ANALYSIS_WINDOW", "2026-12-13T13:25Z/2026-12-13T13:35Z")
    monkeypatch.setenv("L5_RESEARCH_SKIP_ABLATION", "1")
    return tmp_path, monkeypatch


def run_local(tmp, mp, capsys, **kw):
    bucket = tmp / "bucket"
    base, fp = build_export(bucket, **kw)
    mp.setenv("L5_RESEARCH_LOCAL_DIR", str(bucket))
    mp.setenv("L5_RESEARCH_FILLS_JSON", str(fp))
    return bucket, base, fp


def test_ok_local(env, capsys):
    tmp, mp = env
    bucket, base, _ = run_local(tmp, mp, capsys)
    assert load().main() == 0
    o = capsys.readouterr().out
    assert "verification: PASS" in o and "paired windows (n=1)" in o and "one-sided windows (n=1)" in o
    assert not (bucket / "research-results").exists()     # read-only: nothing written to the store
    assert "tapes (local temp only" in o and "rows=" in o
    assert "20261213-1325z" in o
    line = [l for l in o.splitlines() if l.startswith("1330z  paired")][0]
    assert line.split()[7] == "1.00"          # BE completion filled (traded through)


def test_checksum_mismatch(env, capsys):
    tmp, mp = env
    bucket, base, _ = run_local(tmp, mp, capsys)
    p = base / "calib/btc5m_20261213_13.jsonl"
    b = bytearray(p.read_bytes())
    b[5] ^= 1          # same size, different content
    p.write_bytes(bytes(b))
    assert load().main() == 2
    assert "sha256 mismatch" in capsys.readouterr().out


def test_missing_object(env, capsys):
    tmp, mp = env
    bucket, base, _ = run_local(tmp, mp, capsys)
    (base / "md/md_20261213T130000.jsonl.gz").unlink()
    assert load().main() == 2
    o = capsys.readouterr().out
    assert "1 of 2 manifest objects missing" in o and "Traceback" not in o


def test_gap(env, capsys):
    tmp, mp = env
    run_local(tmp, mp, capsys, gap_at=T_A + 100)
    assert load().main() == 2
    o = capsys.readouterr().out
    assert "1325z" in o and "GAP" in o and "verification: PASS" not in o


def test_moto_s3_no_secret_echo(env, capsys):
    moto = pytest.importorskip("moto")
    boto3 = pytest.importorskip("boto3")
    tmp, mp = env
    base, fp = build_export(tmp / "src")
    mp.setenv("L5_RESEARCH_FILLS_JSON", str(fp))
    secret = "SECRETvalue123xyz"
    mp.setenv("AWS_ACCESS_KEY_ID", "AKIATESTKEYID00")
    mp.setenv("AWS_SECRET_ACCESS_KEY", secret)
    mp.setenv("BUCKET", "unit-bucket")
    mp.setenv("ENDPOINT", "https://s3.amazonaws.com")
    mp.setenv("AWS_DEFAULT_REGION", "us-east-1")
    mp.setenv("S3_URL_STYLE", "path")
    with moto.mock_aws():
        c = boto3.client("s3", region_name="us-east-1")
        c.create_bucket(Bucket="unit-bucket")
        for p in (tmp / "src").rglob("*"):
            if p.is_file() and p.name != "fills.json":
                c.put_object(Bucket="unit-bucket", Key=str(p.relative_to(tmp / "src")), Body=p.read_bytes())
        before = sorted((o["Key"], o["ETag"]) for o in c.list_objects_v2(Bucket="unit-bucket")["Contents"])
        assert load().main() == 0
        after = sorted((o["Key"], o["ETag"]) for o in c.list_objects_v2(Bucket="unit-bucket")["Contents"])
        assert after == before          # read-only: no object written, changed or deleted
        st = load().S3Store()
        import pytest as _pt
        for op in (lambda: st.put("x", b"y", "text/plain"),
                   lambda: st.c.put_object(Bucket="unit-bucket", Key="x", Body=b"y"),
                   lambda: st.c.delete_object(Bucket="unit-bucket", Key=before[0][0]),
                   lambda: st.c.delete_objects(Bucket="unit-bucket", Delete={"Objects": [{"Key": before[0][0]}]}),
                   lambda: st.c.copy_object(Bucket="unit-bucket", Key="z", CopySource={"Bucket": "unit-bucket", "Key": before[0][0]})):
            with _pt.raises(PermissionError):
                op()
        assert sorted((o["Key"], o["ETag"]) for o in c.list_objects_v2(Bucket="unit-bucket")["Contents"]) == before
    o = capsys.readouterr().out
    assert secret not in o and "AKIATESTKEYID00" not in o and "unit-bucket" not in o


def test_short_markers_at_open_are_info(env, capsys):
    """Regression (run 45923216): 1-2 s recorder gap markers at each window open, max_gap_s ~1-3 s,
    were flagged GAP. They are INFO; only gaps or markers longer than 60 s fail."""
    tmp, mp = env
    marks = [(slug(T_A), T_A - 0.5, T_A + 1.2), ("*", T_A + 299.4, T_A + 301.3),
             (slug(T_A + 300), T_A + 300.2, T_A + 302.0)]
    run_local(tmp, mp, capsys, markers=marks)
    assert load().main() == 0
    o = capsys.readouterr().out
    assert "verification: PASS" in o and "GAP" not in o
    assert o.count("INFO markers<=60s") == 2


def test_long_marker_fails(env, capsys):
    tmp, mp = env
    run_local(tmp, mp, capsys, markers=[(slug(T_A), T_A + 50, T_A + 115)])
    assert load().main() == 2
    o = capsys.readouterr().out
    assert "1325z" in o and "GAP" in o and "(65.0s)" in o


def test_ablation_harness_runs_on_tapes(env, capsys):
    """Full path: tapes in temp -> pinned C6 entry point (child process) -> summary tables only."""
    tmp, mp = env
    bucket, base, _ = run_local(tmp, mp, capsys)
    mp.delenv("L5_RESEARCH_SKIP_ABLATION")
    assert load().main() == 0
    o = capsys.readouterr().out
    assert "C6 ablation harness pinned at 70ad58298e84868ea22cdf18ba7195bc6ec18b2b" in o
    assert "SIMULATOR PARITY: arm C4_parity" in o and "| 1330z |" in o and "pairing match" in o
    assert "| D |" in o and "F_acq_be01" in o and "HELD-OUT SPLIT" in o
    assert "## fill model CENTRAL" in o and "## fill model PESSIMISTIC" in o
    assert "Per window (CENTRAL), net by arm:" in o and "20261213-1330z:" in o and "C5+LAT+BE+REP" in o
    assert " passed" not in o
    assert not (bucket / "research-results").exists()


def test_vendored_ablation_script_has_no_git_calls():
    """The image has no git: _code_ref trees must come from refs/ (patch_harness.py)."""
    p = Path(__file__).resolve().parents[1] / "deploy/l5_research/c6_harness/scripts/l5_btc5m_c6_ablation.py"
    s = p.read_text()
    assert '["git"' not in s and "vendored byte-exact" in s
