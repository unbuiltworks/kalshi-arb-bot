import importlib.util, json, os, socket
import pytest

P = os.path.join(os.path.dirname(__file__), '..', 'deploy', 'l5_research_storage_check', 'storage_check.py')


def load():
    s = importlib.util.spec_from_file_location('sc', P); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m


@pytest.fixture
def mod(monkeypatch):
    conn, cc = socket.socket.connect, socket.create_connection
    m = load(); m.FIX_MB = 1
    yield m
    socket.socket.connect, socket.create_connection = conn, cc


def test_first_then_persist(tmp_path, mod):
    (tmp_path / 'existing').mkdir(); (tmp_path / 'existing' / 'a.txt').write_text('x')
    r1 = mod.run(str(tmp_path))
    assert r1['ok'] and r1['readback_ok'] and r1['prior_runs'] == [] and not r1['persistence_proven']
    assert r1['existing_entries']['existing']['files'] == 1
    r2 = mod.run(str(tmp_path))
    assert r2['ok'] and r2['persistence_proven'] and len(r2['prior_runs']) == 1
    assert (tmp_path / 'existing' / 'a.txt').read_text() == 'x'   # untouched


def test_writes_only_under_fixture_dir(tmp_path, mod):
    before = {p for p in tmp_path.rglob('*')}
    mod.run(str(tmp_path))
    new = {p for p in tmp_path.rglob('*')} - before
    assert new and all(str(p).startswith(str(tmp_path / 'pmdata')) for p in new)


def test_corrupt_prior_fails(tmp_path, mod):
    mod.run(str(tmp_path))
    b = next((tmp_path / 'pmdata' / '_storage_check').glob('*.bin')); b.write_bytes(b'tamper')
    assert not mod.run(str(tmp_path))['ok']


def test_no_network_and_no_key_value(tmp_path, mod, monkeypatch, capsys):
    monkeypatch.setenv('PMDATA_API_KEY', 'SECRET-123')
    r = mod.run(str(tmp_path))
    assert r['pmdata_key_present'] is True and 'SECRET-123' not in json.dumps(r)
    with pytest.raises(RuntimeError):
        socket.create_connection(('example.com', 443))


def test_missing_root(tmp_path, mod):
    assert mod.run(str(tmp_path / 'nope'))['error'] == 'root_missing'
