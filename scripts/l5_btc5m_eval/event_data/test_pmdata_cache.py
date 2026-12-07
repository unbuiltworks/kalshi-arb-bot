import hashlib
import subprocess

import pytest

import pmdata_cache as C


def _f(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p), hashlib.sha256(data).hexdigest()


def test_put_lookup_dedup_push(tmp_path, monkeypatch):
    remote = tmp_path / 'r.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True)
    root = str(tmp_path / 'c')
    C.ensure_local(root, remote=str(remote))
    f, sha = _f(tmp_path, 'a.parquet', b'PAR1abcPAR1')
    monkeypatch.delenv(C.PUSH_ENV, raising=False)
    r = C.put(f, 'trades', '2026-11-14', 's1', sha, ledger_row_id=7, root=root)
    assert r['pushed'] is False and r['local_path'].endswith('polymarket_us/trades/2026/11/14/s1.parquet')
    assert set(C.MANIFEST_FIELDS) <= set(C.read_manifest(root)[0])
    assert C.put(f, 'trades', '2026-11-14', 's1', sha, root=root)['dedup'] is True
    assert len(C.read_manifest(root)) == 1
    f2, sha2 = _f(tmp_path, 'b.parquet', b'PAR1otherPAR1')
    with pytest.raises(C.CacheError):
        C.put(f2, 'trades', '2026-11-14', 's1', sha2, root=root)     # same key, different content
    assert C.push(root, sleep=lambda s: None)
    root2 = str(tmp_path / 'c2')
    C.ensure_local(root2, remote=str(remote))
    assert not C.local_hit('trades', '2026-11-14', 's1', root2)        # sparse: blob not checked out yet
    hit = C.lookup('trades', '2026-11-14', 's1', root2)
    assert hit and hit['sha256'] == sha and C.lookup('l2', '2026-11-14', 's1', root2) is None


def test_lookup_detects_tampering(tmp_path):
    remote = tmp_path / 'r.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True)
    root = str(tmp_path / 'c')
    C.ensure_local(root, remote=str(remote))
    f, sha = _f(tmp_path, 'a.parquet', b'PAR1abcPAR1')
    r = C.put(f, 'l2', '2026-11-14', 's1', sha, root=root, do_push=False)
    open(r['local_path'], 'ab').write(b'x')
    assert C.local_hit('l2', '2026-11-14', 's1', root) is None
    assert C.lookup('l2', '2026-11-14', 's1', root)['sha256'] == sha   # self-heals from the committed blob
    assert C.local_hit('l2', '2026-11-14', 's1', root)
    with pytest.raises(C.CacheError):
        C.rel_path('l2', '2026-11-14', '../x')
