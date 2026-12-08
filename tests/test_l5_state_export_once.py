import hashlib
import io
import json
import os
import re

import pytest

from src import l5_state_export_once as SEX
from scripts import l5_state_export_reassemble as RA

NONCE = "rehearsal-20261208-a1"


@pytest.fixture(autouse=True)
def _reset():
    SEX._done = False
    yield
    SEX._done = False


def _export(path, env):
    buf = io.StringIO()
    kind = SEX.maybe_export(str(path), environ=env, write=buf.write)
    return kind, buf.getvalue()


@pytest.mark.parametrize("size", [0, 1 << 20, 3 << 20])
def test_round_trip_and_source_unchanged(tmp_path, size):
    p = tmp_path / "inventory.json"
    data = os.urandom(size // 2) + b'{"positions":{}}' * (size // 32)
    p.write_bytes(data)
    st = os.stat(p)
    kind, out = _export(p, {SEX.ENV_VAR: NONCE})
    assert kind == "STATE_EXPORT_END"
    for line in out.splitlines():
        assert len(line.encode()) < SEX.MAX_LINE_BYTES
    # wrap like a log dump to exercise the JSON walker
    dump = json.dumps([{"message": l, "severity": "info"}
                       for l in out.splitlines()])
    raw = RA.reassemble(dump, NONCE)
    assert raw == data
    assert hashlib.sha256(raw).hexdigest() == hashlib.sha256(data).hexdigest()
    assert p.read_bytes() == data
    assert os.stat(p).st_mtime_ns == st.st_mtime_ns
    assert json.loads(out.splitlines()[-1])["unchanged"] is True
    assert sorted(os.listdir(tmp_path)) == ["inventory.json"]  # nothing written


def test_reassemble_cli_writes_out(tmp_path):
    p = tmp_path / "inventory.json"
    p.write_bytes(b'{"a":1}')
    _, out = _export(p, {SEX.ENV_VAR: NONCE})
    logs = tmp_path / "logs.txt"
    logs.write_text(out)
    dst = tmp_path / "o" / "inv.json"
    assert RA.main([str(logs), "--nonce", NONCE, "--out", str(dst)]) == 0
    assert dst.read_bytes() == b'{"a":1}'


def test_reassemble_rejects_tampered_chunk(tmp_path):
    p = tmp_path / "inventory.json"
    p.write_bytes(os.urandom(100000))
    _, out = _export(p, {SEX.ENV_VAR: NONCE})
    lines = out.splitlines()
    rec = json.loads(lines[1]); rec["d"] = "A" + rec["d"][1:]
    lines[1] = json.dumps(rec)
    with pytest.raises(SystemExit):
        RA.reassemble("\n".join(lines), NONCE)
    with pytest.raises(SystemExit):           # missing chunk
        RA.reassemble("\n".join(lines[:1] + lines[2:]), NONCE)


def test_inert_when_unset(tmp_path, monkeypatch):
    monkeypatch.delenv(SEX.ENV_VAR, raising=False)
    opened = []
    monkeypatch.setattr("builtins.open", lambda *a, **k: opened.append(a))
    buf = io.StringIO()
    assert SEX.maybe_export(str(tmp_path / "x"), write=buf.write) is None
    assert SEX.maybe_export(str(tmp_path / "x"), environ={},
                            write=buf.write) is None
    assert buf.getvalue() == "" and opened == [] and SEX._done is False


def test_once_per_process(tmp_path):
    p = tmp_path / "inventory.json"; p.write_bytes(b"{}")
    assert _export(p, {SEX.ENV_VAR: NONCE})[0] == "STATE_EXPORT_END"
    assert _export(p, {SEX.ENV_VAR: NONCE}) == (None, "")


def test_failure_non_fatal(tmp_path):
    kind, out = _export(tmp_path / "missing.json", {SEX.ENV_VAR: NONCE})
    assert kind == "STATE_EXPORT_FAILED"
    assert json.loads(out)["kind"] == "STATE_EXPORT_FAILED"
    SEX._done = False

    def boom(_):
        raise IOError("stdout gone")
    p = tmp_path / "i.json"; p.write_bytes(b"{}")
    assert SEX.maybe_export(str(p), environ={SEX.ENV_VAR: NONCE},
                            write=boom) == "STATE_EXPORT_FAILED"


def test_bad_nonce_refused_and_not_echoed(tmp_path):
    p = tmp_path / "i.json"; p.write_bytes(b"{}")
    bad = "sk-live-" + "x" * 80
    kind, out = _export(p, {SEX.ENV_VAR: bad})
    assert kind == "STATE_EXPORT_FAILED" and bad not in out and "{}" not in out


def test_no_env_values_emitted(tmp_path):
    p = tmp_path / "i.json"; p.write_bytes(b'{"positions":{"m":1}}')
    secrets = {"POLYMARKET_API_KEY": "SECRETKEYVALUE123456",
               "PRIVATE_KEY": "0xdeadbeefcafebabe0011",
               "RAILWAY_TOKEN": "tok_abcdefghijklmnop"}
    env = dict(secrets, **{SEX.ENV_VAR: NONCE})
    _, out = _export(p, env)
    for k, v in secrets.items():
        assert k not in out and v not in out
    keys = set()
    for l in out.splitlines():
        keys |= set(json.loads(l))
    assert keys <= {"kind", "nonce", "path", "size", "sha256", "encoding",
                    "chunks", "chunk_chars", "payload_sha256", "i", "n", "d",
                    "sha256_reread", "unchanged"}


def test_boot_order_before_repairs():
    src = open(os.path.join(os.path.dirname(__file__), "..", "src",
                            "l5_pmus_live_runner.py")).read().splitlines()
    idx = {k: next(i for i, l in enumerate(src) if k in l) for k in (
        'self.store = LX.InventoryStore(os.path.join(root, "inventory.json"))',
        "_SEX.maybe_export(", "repair_orphaned_keys(self.store)",
        "self.maybe_attest_venue_costs(now)")}
    v = list(idx.values())
    assert v == sorted(v)
