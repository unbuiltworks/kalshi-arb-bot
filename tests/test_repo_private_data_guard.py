"""Regression guard: no real venue order ids, account identifiers, credentials
or private execution records may be committed to this (public) repository.

Background: docs/SECURITY_EXPOSURE_20261215.md.  Scanner: tools/private_data_guard.py.

Every sample below is assembled at runtime from fragments so that this file
does not itself contain anything the guard would flag.
"""
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tools import private_data_guard as g  # noqa: E402


# ---------------------------------------------------------------- helpers

def _rand(alphabet, n, seed):
    r = random.Random(seed)
    return "".join(r.choice(alphabet) for _ in range(n))


def _venue_id(seed=1):
    """A token with the venue order-id shape (12 upper alnum, interleaved)."""
    r = random.Random(seed)
    letters, digits = "BCDFGHJKLMNPQRSTVWXZ", "23456789"
    body = [r.choice(letters if i % 2 == 0 else digits) for i in range(12)]
    return "".join(body)


HEX = "0123456789abcdef"
B62 = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"


def _rules(text, deny=frozenset(), salt=b""):
    return dict(g.scan_text("sample.json", text, salt, deny).counts)


# ---------------------------------------------------------------- the tree

def test_tracked_tree_has_no_new_private_data():
    """Scans every git-tracked file.  Fails on any finding that is not pinned
    (path + blob + count) in tools/private_data_guard_baseline.json."""
    rep = g.check_tree(REPO)
    assert not rep.violations, (
        "private data guard failed (values are deliberately not shown):\n"
        + g.format_report(rep)
        + "\nReplace real identifiers with synthetic ones (SYN000000001 ...). "
        "See docs/SECURITY_EXPOSURE_20261215.md."
    )
    # binary files are the only thing skipped; make that visible, not silent
    assert all(why == "binary" for _p, why in rep.skipped), rep.skipped


def test_known_leaked_ids_absent_from_tracked_tree_even_if_baselined():
    """The denylist check ignores the blob shortcut for the three files that
    carried the leaked ids."""
    salt, deny = g.load_denylist(REPO)
    assert len(deny) == 222 and salt
    for rel in (
        "tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json",
        "tests/test_l5_acct_fresh_position.py",
        "reports/l5_acct_cost_basis_block_rootcause_20261204.md",
    ):
        res = g.scan_path(rel, str(REPO), salt, deny)
        assert res.skipped is None
        assert res.counts.get("LEAKED_ID", 0) == 0, rel


def test_denylist_holds_hashes_only():
    doc = json.loads((REPO / g.DENYLIST_PATH).read_text())
    assert doc["count"] == len(doc["sha256"]) == len(set(doc["sha256"])) == 222
    assert all(len(h) == 64 and set(h) <= set(HEX) for h in doc["sha256"])
    assert set(doc) == {"_comment", "salt", "count", "sha256"}


def test_baseline_carries_no_values_and_no_hard_rules():
    doc = json.loads((REPO / g.BASELINE_PATH).read_text())
    for path, entry in doc["files"].items():
        assert set(entry) == {"blob", "findings"}, path
        assert len(entry["blob"]) == 40
        assert all(isinstance(v, int) for v in entry["findings"].values()), path  # counts, never values
        for rule, n in entry["findings"].items():
            assert rule in g.RULES and rule not in g.NEVER_BASELINE, (path, rule)
            assert isinstance(n, int) and n > 0


def test_fixture_ids_are_synthetic():
    doc = json.loads((REPO / "tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json").read_text())
    ids = [o[0] for inc in doc["incidents"] for o in inc["orders"]]
    assert ids and all(i.startswith("SYN") and i[3:].isdigit() for i in ids)


# ---------------------------------------------------------------- rule (a)

def test_denylisted_id_is_detected_by_hash_only():
    leaked = _venue_id(7)
    salt = b"unit-salt"
    deny = frozenset({hashlib.sha256(salt + leaked.encode()).hexdigest()})
    # unkeyed, inside an array, exactly how the original leak looked
    text = json.dumps({"orders": [[leaked, "buy", "0.55", "3"]]})
    assert _rules(text, deny, salt).get("LEAKED_ID") == 1
    # lower-cased copy is still caught
    assert _rules("see order " + leaked.lower() + " in the log", deny, salt).get("LEAKED_ID") == 1
    # a different id of the same shape is not on the denylist
    assert "LEAKED_ID" not in _rules(json.dumps([_venue_id(8)]), deny, salt)


def test_leaked_id_can_never_be_baselined(tmp_path):
    root = _mini_repo(tmp_path)
    leaked = _venue_id(11)
    salt = "s"
    (root / "tools").mkdir()
    (root / g.DENYLIST_PATH).write_text(json.dumps(
        {"salt": salt, "sha256": [hashlib.sha256((salt + leaked).encode()).hexdigest()]}))
    (root / "fx.json").write_text(json.dumps({"orders": [[leaked]]}))
    _git(root, "add", "-A")
    blob = g.tracked_files(root)["fx.json"]
    (root / g.BASELINE_PATH).write_text(json.dumps(
        {"files": {"fx.json": {"blob": "0" * 40, "findings": {"LEAKED_ID": 5}}}}))
    rep = g.check_tree(root, jobs=1)
    assert [(v[0], v[1]) for v in rep.violations] == [("fx.json", "LEAKED_ID")]
    with pytest.raises(SystemExit):
        g.write_baseline(root, jobs=1)
    assert blob


# ---------------------------------------------------------------- rule (b)

@pytest.mark.parametrize("key", ["venue_order_id", "order_id", "orderId", "client_order_id",
                                 "account", "account_id", "wallet", "address"])
def test_real_looking_ids_under_identifier_keys(key):
    for value in (_venue_id(3), _rand("0123456789", 18, 3), "0x" + _rand(HEX, 40, 3),
                  _rand(HEX, 8, 1) + "-" + _rand(HEX, 4, 2) + "-" + _rand(HEX, 4, 3) + "-"
                  + _rand(HEX, 4, 4) + "-" + _rand(HEX, 12, 5)):
        as_json = json.dumps({key: value})
        as_py = "place(%s=%r)" % (key, value)
        for text in (as_json, as_py):
            found = _rules(text)
            assert found.get("KEYED_ID") or found.get("VENUE_ID_TOKEN") or found.get("WALLET"), (
                key, len(value), text[:12])


def test_numeric_unquoted_order_id_in_json():
    text = '{"orderId": ' + _rand("123456789", 18, 5) + ', "price": 0.5}'
    assert _rules(text).get("KEYED_ID") == 1


def test_bare_venue_shaped_token_without_a_key():
    assert _rules("| " + _venue_id(21) + " | filled 3 @ 0.42 |").get("VENUE_ID_TOKEN") == 1


@pytest.mark.parametrize("value", [
    "SYN000000001", "SYN000000222", "A1", "v-1", "o1", "oid-1", "V1", "order-123", "test-order-0001",
    "venue-abc", "FAKE0000000001", "acct-test", "000000000000000000", "111111111111111111",
    "1234567890123456", "0x" + "0" * 40, "0x" + "ab" * 20, "0x" + "1" * 40, "ABCDEFGHIJKL", "AAAAAAAAAAA1",
    "KXBTCUSD2609", "", "none",
])
def test_synthetic_and_test_literals_pass(value):
    text = json.dumps({"venue_order_id": value, "order_id": value, "account": value, "address": value})
    assert _rules(text) == {}, value
    assert _rules("track(venue_order_id=%r)" % value) == {}


def test_ordinary_code_and_market_data_pass():
    text = "\n".join([
        'ticker = "KXBTC15M-26DEC041500-T95999.99"',
        '{"price": "0.5500", "size": 3, "ts": 1796400000123, "side": "buy"}',
        'sha256 = "' + hashlib.sha256(b"x").hexdigest() + '"',
        'conditionId = "0x' + hashlib.sha256(b"y").hexdigest() + '"',
        "def order_id(self): return self._order_id",
        'order_id = row["order_id"]',
        'API_KEY = os.environ["GEMINI_API_KEY"]',
        "token = ${{ secrets.RAILWAY_TOKEN }}",
        'KEY_NAME = "kalshi_private_key_path"',
        'if "-----BEGIN PRIVATE KEY-----" in text: raise ValueError',
    ])
    assert _rules(text) == {}


# ---------------------------------------------------------------- rule (c)

def test_pem_private_key_block():
    for kind in ("", "RSA ", "EC ", "OPENSSH "):
        pem = "-----BEGIN " + kind + "PRIVATE KEY-----\n" + _rand(B62, 64, 2) + "\n" + _rand(B62, 64, 3)
        assert _rules(pem).get("PRIVATE_KEY_PEM") == 1, kind
    # escaped newline form inside a JSON/env string
    one_line = '{"k": "-----BEGIN ' + 'PRIVATE KEY-----\\n' + _rand(B62, 64, 4) + '"}'
    assert _rules(one_line).get("PRIVATE_KEY_PEM") == 1
    # a public key is not a finding
    assert _rules("-----BEGIN PUBLIC" + " KEY-----\n" + _rand(B62, 64, 2)) == {}


@pytest.mark.parametrize("make", [
    lambda: "AK" + "IA" + _rand("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", 16, 1),
    lambda: "gh" + "p_" + _rand(B62, 36, 2),
    lambda: "github" + "_pat_" + _rand(B62, 50, 3),
    lambda: "s" + "k-" + _rand(B62, 48, 4),
    lambda: "s" + "k-ant-" + _rand(B62, 40, 5),
    lambda: "xo" + "xb-" + _rand("0123456789", 12, 6) + "-" + _rand(B62, 24, 7),
])
def test_api_token_shapes(make):
    assert _rules("auth = '" + make() + "'").get("CREDENTIAL") == 1


@pytest.mark.parametrize("name", ["GEMINI_API_SECRET", "RAILWAY_TOKEN", "DB_PASSWORD", "KALSHI_API_KEY",
                                  "api_key", "signing_key", "access-key"])
def test_long_secret_assigned_to_secretish_name(name):
    b64 = _rand(B62, 40, 9)
    uuid = "-".join(_rand(HEX, n, i) for i, n in enumerate((8, 4, 4, 4, 12)))
    for value in (b64, uuid, _rand(HEX, 48, 3)):
        for text in ('%s="%s"' % (name, value), "%s=%s" % (name, value), json.dumps({name: value}),
                     "%s: %s" % (name, value)):
            assert _rules(text).get("CREDENTIAL") == 1, (name, text[:16])


@pytest.mark.parametrize("text", [
    'API_KEY = "your-api-key-goes-here-123"', 'TOKEN = "REPLACE_WITH_REAL_TOKEN_VALUE"',
    'PASSWORD = "xxxxxxxxxxxxxxxxxxxxxxxx"', 'approval_token_sha256 = "' + "a1" * 32 + '"',
    'SECRET_NAME = "gemini_api_secret_production"', "max_tokens = 4096",
    'token_id = "' + "7" * 30 + '"',
])
def test_placeholders_and_non_secrets_pass(text):
    assert "CREDENTIAL" not in _rules(text) and "PRIVKEY_HEX" not in _rules(text)


def test_wallet_address_and_private_key_hex():
    addr = "0x" + _rand(HEX, 40, 12)
    assert _rules("sent from " + addr + " today").get("WALLET") == 1
    assert _rules("sent from " + addr.upper().replace("0X", "0x")).get("WALLET") == 1
    key = _rand(HEX, 64, 13)
    for name in ("PRIVATE_KEY", "wallet_private_key", "SIGNING_KEY", "eth_secret"):
        assert _rules('%s = "0x%s"' % (name, key)).get("PRIVKEY_HEX") == 1, name
    # an unlabelled 64-hex digest (sha256, condition id) is not a private key
    assert _rules('digest = "' + key + '"') == {}
    # 0x + 64 hex (tx hash / condition id) is not a 40-hex wallet
    assert "WALLET" not in _rules("tx 0x" + key)


# ---------------------------------------------------------------- rule (d)

def test_production_export_needs_marker_and_real_ids():
    marker = "Production 2026-12-04, read-only. account service export"
    real = {"_source": marker, "fills": [{"venue_order_id": _venue_id(31), "qty": "3"}]}
    assert _rules(json.dumps(real)).get("PROD_EXPORT") == 1
    array_form = {"_source": marker, "incidents": [{"orders": [[_venue_id(32), "buy"]]}]}
    assert _rules(json.dumps(array_form)).get("PROD_EXPORT") == 1
    # same provenance, synthetic ids: allowed (this is what 5a1d52f3 produced)
    synthetic = {"_source": marker, "incidents": [{"orders": [["SYN000000001", "buy"]]}]}
    assert _rules(json.dumps(synthetic)) == {}
    # real-shaped id without a production marker is an id finding, not an export
    assert "PROD_EXPORT" not in _rules(json.dumps({"_source": "unit test", "id": _venue_id(33)}))
    # a data file NAMED as a production export, holding real-shaped ids
    body = json.dumps({"rows": [[_venue_id(34)]]})
    for path in ("tests/data/l5_production_audit_20990101.json", "exports/prod/fills.csv",
                 "data/account_export_20990101.jsonl"):
        assert g.scan_text(path, body).counts.get("PROD_EXPORT") == 1, path
    assert "PROD_EXPORT" not in g.scan_text("src/l5_production_guard.py", body).counts
    assert "PROD_EXPORT" not in g.scan_text("data/product_catalog.json", body).counts
    assert g.scan_text("tests/data/l5_production_audit_20990101.json", '{"rows": [["SYN000000001"]]}').counts == {}


# ---------------------------------------------------------------- ratchet

def _git(root, *args):
    subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
                   cwd=root, check=True, capture_output=True)


def _mini_repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    return root


def test_ratchet_baseline_then_new_finding(tmp_path):
    root = _mini_repo(tmp_path)
    (root / "tools").mkdir()
    (root / "legacy.json").write_text(json.dumps({"order_id": _venue_id(41)}))
    (root / "clean.py").write_text("x = 1\n")
    (root / "blob.bin").write_bytes(b"\0\1\2" + _venue_id(42).encode())
    _git(root, "add", "-A")
    rep = g.check_tree(root, jobs=1)
    assert [(v[0], v[1], v[2], v[3]) for v in rep.violations] == [("legacy.json", "VENUE_ID_TOKEN", 1, 0)]
    assert rep.skipped == [("blob.bin", "binary")]
    # the report never contains the value
    assert _venue_id(41) not in g.format_report(rep)

    g.write_baseline(root, jobs=1)
    assert _venue_id(41) not in (root / g.BASELINE_PATH).read_text()
    rep = g.check_tree(root, jobs=1)
    assert not rep.violations and rep.reused == 1  # unchanged baselined blob is not rescanned

    # one more id in the baselined file -> fails, with the old count as the cap
    (root / "legacy.json").write_text(json.dumps([{"order_id": _venue_id(41)}, {"order_id": _venue_id(43)}]))
    rep = g.check_tree(root, jobs=1)
    assert [(v[0], v[1], v[2], v[3]) for v in rep.violations] == [("legacy.json", "VENUE_ID_TOKEN", 2, 1)]

    # a new file with a credential -> fails; staged mode sees it too
    (root / "legacy.json").write_text(json.dumps({"order_id": _venue_id(41)}))
    (root / "new.env").write_text("GEMINI_API_SECRET=" + _rand(B62, 40, 44) + "\n")
    _git(root, "add", "-A")
    assert [(v[0], v[1]) for v in g.check_tree(root, jobs=1).violations] == [("new.env", "CREDENTIAL")]
    assert [(v[0], v[1]) for v in g.check_tree(root, staged=True, jobs=1).violations] == [("new.env", "CREDENTIAL")]
    assert g.main(["--root", str(root), "--jobs", "1"]) == 1

    # removing findings never fails (ratchet only tightens)
    (root / "new.env").write_text("GEMINI_API_SECRET=\n")
    (root / "legacy.json").write_text("{}")
    assert not g.check_tree(root, jobs=1).violations


def test_gzip_content_is_scanned(tmp_path):
    import gzip
    root = _mini_repo(tmp_path)
    with gzip.open(root / "tape.jsonl.gz", "wb") as fh:
        fh.write((json.dumps({"venue_order_id": _venue_id(51)}) + "\n").encode())
    _git(root, "add", "-A")
    rep = g.check_tree(root, jobs=1)
    assert [(v[0], v[1]) for v in rep.violations] == [("tape.jsonl.gz", "VENUE_ID_TOKEN")]
