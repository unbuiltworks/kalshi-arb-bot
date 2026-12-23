import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from scripts import l5_offline_volume_review as p


@pytest.fixture
def target(tmp_path, monkeypatch):
    for k, v in p.TARGET.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(p, "ROOT", tmp_path)
    monkeypatch.setattr(p, "mounted", lambda: True)
    monkeypatch.setattr(p.shutil, "disk_usage", lambda root: SimpleNamespace(free=2**30))
    sentinel = tmp_path / "sample"
    sentinel.write_bytes(b"unchanged")
    yield tmp_path
    assert list(tmp_path.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"unchanged"


@pytest.mark.parametrize("key", list(p.TARGET))
def test_wrong_target(key, target, monkeypatch):
    monkeypatch.setenv(key, "wrong")
    with pytest.raises(RuntimeError, match="target"):
        p.run()


@pytest.mark.parametrize("fault", ["mount", "space", "file", "dir", "replace", "timeout"])
def test_failures(fault, target, monkeypatch):
    def fail(*a):
        raise OSError("fixture")
    with monkeypatch.context() as m:
        if fault == "mount":
            m.setattr(p, "mounted", lambda: False)
        if fault == "space":
            m.setattr(p.shutil, "disk_usage", lambda root: SimpleNamespace(free=0))
        if fault in ("file", "dir"):
            calls = []
            def sync(fd):
                calls.append(fd)
                if len(calls) == (1 if fault == "file" else 2):
                    fail()
            m.setattr(p.os, "fsync", sync)
        if fault == "replace":
            m.setattr(p.os, "replace", fail)
        if fault == "timeout":
            m.setattr(p, "time", SimpleNamespace(monotonic=iter([0, 31]).__next__))
        with pytest.raises((RuntimeError, OSError)):
            p.run()


def test_success(target, capsys):
    p.run()
    lines = capsys.readouterr().out
    assert str(target) not in lines
    rows = [json.loads(line.split(" ", 1)[1]) for line in lines.splitlines()]
    assert rows.pop() == {"samples": 3, "cleaned": True}
    assert [r["ns"]["size"] for r in rows] == [4096, 4400000, 4400000]
    for row in rows:
        ns = row["ns"]
        assert sum(ns[k] for k in ("create_write_flush", "file_sync",
                                    "close_replace", "directory_sync")) == ns["total"]


def test_no_automatic_run():
    assert subprocess.run([sys.executable, "-I", p.__file__], env={}).returncode == 2
