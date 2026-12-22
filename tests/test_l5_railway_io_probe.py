import json
import os
from types import SimpleNamespace

import pytest

from deploy.l5_research_storage_check import io_probe as io


def test_real_io(tmp_path):
    f = tmp_path / "sentinel"
    f.write_text("keep")
    rows = io.measure(tmp_path)
    assert list(tmp_path.iterdir()) == [f] and f.read_text() == "keep"
    assert [r["case"] for r in rows] == ["early_1", "late_retry", "early_2"]
    for row, expected in zip(rows, [12, 31, 12]):
        ms = row["ms"]
        assert sum(len(v) for k,v in ms.items() if k.endswith((".sync",".dir"))) == expected
        assert len(ms["L.sync"]) == len(ms["L.dir"]) == (8 if expected == 31 else 2)
        assert len(json.dumps(row)) < 3500


@pytest.mark.parametrize("error", ["file", "directory", "rename", "timeout"])
def test_cleanup(tmp_path, monkeypatch, error):
    old = os.fsync
    def fail(*args):
        raise OSError("blocked")
    if error == "timeout":
        monkeypatch.setattr(io.time, "monotonic", iter([0,121]).__next__)
    elif error == "rename":
        monkeypatch.setattr(os, "replace", fail)
    else:
        def bad(fd):
            import stat
            if stat.S_ISDIR(os.fstat(fd).st_mode) == (error == "directory"):
                fail()
            old(fd)
        monkeypatch.setattr(os, "fsync", bad)
    with pytest.raises(OSError):
        io.measure(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("why", ["service", "environment", "mount", "space", "link"])
def test_refuse(tmp_path, monkeypatch, why, capsys):
    monkeypatch.setenv("RAILWAY_SERVICE_ID", "other" if why == "service" else io.SERVICE)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "other" if why == "environment" else io.ENVIRONMENT)
    root = tmp_path
    if why == "link":
        root = tmp_path / "link"
        root.symlink_to(tmp_path)
    monkeypatch.setattr(io, "ROOT", root)
    monkeypatch.setattr(io.Path, "is_mount", lambda _: why != "mount")
    monkeypatch.setattr(io.shutil, "disk_usage", lambda _: SimpleNamespace(
        free=0 if why == "space" else 2**30))
    monkeypatch.setattr(io, "measure", lambda _: pytest.fail("must not write"))
    assert io.main() == 1
    assert '"done": false' in capsys.readouterr().out


def test_output_and_image(tmp_path, monkeypatch, capsys):
    docker = io.Path(io.__file__).with_name("Dockerfile").read_text()
    assert docker.splitlines()[2:] == [
        "COPY deploy/l5_research_storage_check/io_probe.py /app/storage_check.py",
        'CMD ["python3", "-I", "/app/storage_check.py"]',
    ]
    monkeypatch.setattr(io, "ROOT", tmp_path)
    monkeypatch.setenv("RAILWAY_SERVICE_ID", io.SERVICE)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", io.ENVIRONMENT)
    monkeypatch.setattr(io.Path, "is_mount", lambda _: True)
    monkeypatch.setattr(io.shutil, "disk_usage", lambda _: SimpleNamespace(free=2**30))
    monkeypatch.setenv("PMDATA_API_KEY", "hidden-test-value")
    assert io.main() == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 4
    assert all(line.startswith(io.LABEL + " ") and "hidden-test-value" not in line
               for line in lines)
    assert json.loads(lines[-1].split(" ", 1)[1]) == {"done": True, "cleaned": True}
