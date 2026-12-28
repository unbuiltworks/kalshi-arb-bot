"""BTC5m SETTINGS FINGERPRINT: the lane's boot line carries the admission preflight's two digests.

Offline. Reporting only: nothing here is read by a decision. Hashes, counts and names only.
"""
import inspect
import io
import json
import os
import contextlib
import pathlib
import re
import subprocess
import sys

import pytest

from scripts import l5_btc5m_admission_preflight as PF
from scripts import l5_btc5m_settings_fingerprint as TOOL
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_stage_limits as FP
from tests import l5_btc5m_admission_check as A
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_independent_admission as TA

SENTINEL = "sentinel-value-93f1c2"


def package_file(tmp_path, extra=None):
    env = dict(TA.env(), **(extra or {}))
    p = tmp_path / "arm.json"
    p.write_text(json.dumps(env))
    return str(p), env


def test_one_algorithm_two_callers():
    """The preflight's digest function IS the lane's: the admission module holds no copy of it."""
    assert IFA.lane_digest is FP.lane_digest and IFA.lane_env is FP.lane_env
    assert IFA._limits is FP.judged_limits and IFA.HARNESS_ONLY is FP.HARNESS_ONLY          # noqa: SLF001
    assert A.DOC_KEYS is FP.DOC_KEYS and A.campaign_cap is FP.campaign_cap
    src = inspect.getsource(IFA)
    assert "hashlib" not in src and "def lane_digest" not in src and "def _limits" not in src
    assert RUN.SFP is FP and FP.FINGERPRINT_EVENT == "L5_BTC5M_SETTINGS_FINGERPRINT"


def test_the_boot_line_carries_the_preflights_two_digests_for_the_same_variable_set(tmp_path, monkeypatch):
    """THE EQUALITY. The set the preflight is handed (the exact package of the package tool), placed in a
    process environment next to variables that are not the lane's: the line the lane logs at boot carries
    INVENTORY_FIRST_LANE_SHA256 and INVENTORY_FIRST_LANE_ALL_SHA256 of the preflight, and its counts."""
    path, env = package_file(tmp_path)
    pre = IFA.lane_digest(PF._load(path))                    # what the preflight prints  # noqa: SLF001
    assert all(FP.in_scope(k) for k in env), sorted(k for k in env if not FP.in_scope(k))
    for k in list(os.environ):
        if k.startswith(("L5_", "PMUS_")):
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # not the lane's: the interpreter's and the platform's own, and credentials (never hashed)
    monkeypatch.setenv("PMUS_API_KEY_ID", SENTINEL)
    monkeypatch.setenv("PMUS_Q1_SOME_TOKEN", SENTINEL)
    monkeypatch.setenv("L5_A_SECRET", SENTINEL)
    monkeypatch.setenv("RAILWAY_DEPLOYMENT_ID", SENTINEL)
    got = []
    FP.emit_boot_line(lambda kind, doc: got.append((kind, doc)))
    assert len(got) == 1 and got[0][0] == "L5_BTC5M_SETTINGS_FINGERPRINT"
    line = got[0][1]
    assert line["ok"] is True
    assert (line["sha256"], line["variables"]) == (pre["sha256"], pre["variables"])
    assert (line["all_sha256"], line["all_variables"]) == (pre["all_sha256"], pre["all_variables"])
    assert line["secret_named_excluded"] == 2                # the two in-prefix credentials: counted only
    assert line["names"] == sorted(env) and line["empty"] == sum(1 for v in env.values() if v == "")
    assert SENTINEL not in json.dumps(line)
    # one value changed, one variable added, one removed: each is a different line
    monkeypatch.setenv("L5_BTC5M_STRADDLE_MAX_SIDE_USD", "0.31")
    assert FP.boot_line()["sha256"] != pre["sha256"] and FP.boot_line()["names_sha256"] == line["names_sha256"]
    monkeypatch.setenv("L5_BTC5M_STRADDLE_MAX_SIDE_USD", env["L5_BTC5M_STRADDLE_MAX_SIDE_USD"])
    assert FP.boot_line()["sha256"] == pre["sha256"]
    monkeypatch.setenv("L5_SOMETHING_ELSE", "x")
    other = FP.boot_line()
    assert other["all_sha256"] != pre["all_sha256"] and other["names_sha256"] != line["names_sha256"]
    assert other["all_variables"] == pre["all_variables"] + 1


def test_the_boot_line_prints_no_value(tmp_path):
    path, env = package_file(tmp_path)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        FP.emit_boot_line(RUN.emit, env)                     # the runner's own emit: one printed line
    text = buf.getvalue()
    assert text.startswith("L5_BTC5M_SETTINGS_FINGERPRINT {") and text.count("\n") == 1
    # every value long enough not to be a name fragment or a count is absent from the line
    for k, v in env.items():
        if len(v) >= 12 and v not in k:
            assert v not in text, k
    line = json.loads(text.split(" ", 1)[1])
    assert set(line) == {"ok", "sha256", "variables", "all_sha256", "all_variables", "names_sha256", "names",
                         "empty", "empty_absent", "scope", "secret_named_excluded", "compare_with"}
    assert "limits" not in line and "limits" not in line["empty_absent"]


def test_empty_variables_absent_or_present_are_both_comparable(tmp_path):
    """A platform that does not pass an empty variable on: the `empty_absent` block of the line it logs
    equals the `empty_absent` block the tool prints for the package."""
    path, env = package_file(tmp_path)
    full = FP.boot_line(env)
    dropped = FP.boot_line({k: v for k, v in env.items() if v != ""})
    assert full["empty"] > 0 and dropped["empty"] <= len(FP.HARNESS_ONLY)
    assert dropped["empty_absent"] == full["empty_absent"]
    assert dropped["all_sha256"] != full["all_sha256"]


class Unreadable(dict):
    def __iter__(self):
        raise RuntimeError("scripted: the environment cannot be read")

    def items(self):
        raise RuntimeError("scripted")


def test_the_boot_line_cannot_stop_the_lane():
    assert FP.boot_line(Unreadable()) == {"ok": False, "error": "RuntimeError"}
    assert FP.boot_line({"L5_BTC5M_STAGE_LIMITS": "{not json", "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "abc"}) in (
        {"ok": False, "error": "InvalidOperation"}, {"ok": False, "error": "ValueError"}) or \
        FP.boot_line({"L5_BTC5M_STAGE_LIMITS": "{not json"})["ok"] in (True, False)

    def boom(kind, doc):
        raise OSError("scripted: stdout closed")
    assert FP.emit_boot_line(boom, {}) is None
    assert FP.emit_boot_line(None, {}) is None               # not even a callable
    assert FP.emit_boot_line(boom, Unreadable()) is None

    def stop(kind, doc):
        raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        FP.emit_boot_line(stop, {})

    def leave(kind, doc):
        raise SystemExit(3)
    with pytest.raises(SystemExit):
        FP.emit_boot_line(leave, {})


def test_the_lane_logs_it_first_before_anything_can_arm():
    src = inspect.getsource(RUN.main)
    at = src.index("settings_fingerprint_line()")
    assert src.count("settings_fingerprint_line()") == 1
    assert inspect.getsource(RUN.settings_fingerprint_line).count("SFP.emit_boot_line(emit)") == 1
    for later in ("PMODE.", "enter_armed", "Session(", "arm_fn", "OSTREAM.mode()", "os.getenv(", "os.environ"):
        assert later in src and at < src.index(later), later
    # nothing but local imports and comments precedes it
    head = [ln.strip() for ln in src[:at].splitlines()[1:] if ln.strip() and not ln.strip().startswith("#")]
    assert all(ln.startswith("from src import ") for ln in head), head


def test_the_fingerprint_adds_no_module_to_the_lane_image():
    """REVIEW FINDING (blocker): the lane image copies src files ONE BY ONE and the fingerprint first lived
    in a module of its own that no COPY line named, imported by the runner at module level: an image built
    from that tree did not start (ImportError before main()). It now lives in the stage-limits module, which
    the image already ships and which imports nothing of src, so the runner's import closure holds no file
    the signed predecessor's image does not copy."""
    root = pathlib.Path(RUN.__file__).resolve().parents[1]
    assert not (root / "src" / "l5_btc5m_settings_fingerprint.py").exists()
    assert RUN.SFP is FP and FP.__name__ == "src.l5_btc5m_stage_limits" and RUN.SFP_IMPORT_ERROR is None
    stage = (root / "src" / "l5_btc5m_stage_limits.py").read_text()
    assert not re.search(r"^\s*(?:from src\b|import src\b)", stage, re.M)       # it reaches no other src file
    # third-party: none (the image installs websockets and cryptography only)
    mods = set(re.findall(r"^(?:import|from)\s+([A-Za-z0-9_]+)", stage, re.M))
    assert mods <= {"__future__", "hashlib", "json", "os", "re", "decimal", "typing"}, mods
    # every src module the RUNNER names at module level besides it was already named by the predecessor;
    # the fingerprint's one is the stage-limits module
    lines = [ln.strip() for ln in inspect.getsource(RUN).splitlines() if "stage_limits as SFP" in ln]
    assert lines == ["from src import l5_btc5m_stage_limits as SFP"]
    # where the checkout carries the image definition (a sparse checkout may not), it copies that module
    dockerfile = root / "deploy" / "l5_btc5m_live" / "Dockerfile"
    if dockerfile.exists():
        assert "COPY src/l5_btc5m_stage_limits.py src/l5_btc5m_stage_limits.py" in dockerfile.read_text()


def test_the_runner_starts_and_says_so_when_the_fingerprint_cannot_be_imported(tmp_path):
    """Requirement: the fingerprint must not be able to stop the lane -- its IMPORT included. A tree in which
    importing the stage-limits module fails: the runner still imports, the boot line is logged as
    {"ok": false, ...} and nothing is raised."""
    root = pathlib.Path(RUN.__file__).resolve().parents[1]
    code = (
        "import sys, importlib.abc\n"
        "class Refuse(importlib.abc.MetaPathFinder):\n"
        "    armed = True\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if self.armed and name == 'src.l5_btc5m_stage_limits':\n"
        "            raise ImportError('scripted: the module is not in the image')\n"
        "        return None\n"
        "r = Refuse(); sys.meta_path.insert(0, r)\n"
        "from src import l5_btc5m_runner as RUN\n"
        "assert RUN.SFP is None and RUN.SFP_IMPORT_ERROR == 'ImportError', RUN.SFP_IMPORT_ERROR\n"
        "assert RUN.settings_fingerprint_line() is None\n"
        "print('IMPORTED_AND_LOGGED')\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("L5_", "PMUS_"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(root))
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(tmp_path),
                          env=env, timeout=120)
    assert done.returncode == 0, done.stderr[-800:]
    out = done.stdout.splitlines()
    line = next(ln for ln in out if ln.startswith("L5_BTC5M_SETTINGS_FINGERPRINT "))
    assert json.loads(line.split(" ", 1)[1]) == {"ok": False,
                                                 "error": "FINGERPRINT_MODULE_NOT_IMPORTED:ImportError"}
    assert out[-1] == "IMPORTED_AND_LOGGED"


def test_the_runners_boot_call_swallows_everything_but_a_stop(monkeypatch, capsys):
    class Broken:
        @staticmethod
        def emit_boot_line(emit):
            raise RuntimeError("scripted")
    monkeypatch.setattr(RUN, "SFP", Broken)
    assert RUN.settings_fingerprint_line() is None
    assert json.loads(capsys.readouterr().out.split(" ", 1)[1]) == {"ok": False, "error": "RuntimeError"}

    def refuse(kind, doc):
        raise OSError("scripted: stdout closed")
    monkeypatch.setattr(RUN, "emit", refuse)
    assert RUN.settings_fingerprint_line() is None            # not even the failure line can be written
    monkeypatch.setattr(RUN, "SFP", None)
    assert RUN.settings_fingerprint_line() is None

    class Stop:
        @staticmethod
        def emit_boot_line(emit):
            raise KeyboardInterrupt()
    monkeypatch.setattr(RUN, "SFP", Stop)
    with pytest.raises(KeyboardInterrupt):
        RUN.settings_fingerprint_line()


def test_the_offline_tool_prints_what_the_lane_will_log(tmp_path, capsys):
    path, env = package_file(tmp_path)
    assert TOOL.main([path]) == 0
    text = capsys.readouterr().out
    doc = json.loads(text)
    pre = IFA.lane_digest(PF._load(path))                                                 # noqa: SLF001
    assert doc["preflight"] == {"INVENTORY_FIRST_LANE_SHA256": pre["sha256"], "variables": pre["variables"],
                                "INVENTORY_FIRST_LANE_ALL_SHA256": pre["all_sha256"],
                                "all_variables": pre["all_variables"]}
    assert doc["lane_will_log"] == FP.boot_line(env) and doc["equal_to_preflight"] is True
    assert doc["package_names_out_of_scope"] == [] and doc["values_printed"] is False
    for k, v in env.items():
        if len(v) >= 12 and v not in k:
            assert v not in text, k
    # a file carrying a variable outside the lane's scope: said so by name, and the two differ
    path2, _ = package_file(tmp_path, {"SOMETHING_OUTSIDE": SENTINEL})
    doc2 = TOOL.report(path2)
    assert doc2["equal_to_preflight"] is False and doc2["package_names_out_of_scope"] == ["SOMETHING_OUTSIDE"]
    assert doc2["lane_will_log"]["sha256"] == pre["sha256"]
    assert TOOL.main([str(tmp_path / "absent.json")]) == 2
    assert SENTINEL not in capsys.readouterr().out


def test_the_offline_tool_compares_the_deployed_set_by_name_only(tmp_path, capsys):
    path, env = package_file(tmp_path)
    name = "L5_BTC5M_STRADDLE_MAX_SIDE_USD"
    empty = next(k for k, v in env.items() if v == "")
    gone = next(k for k, v in env.items() if v != "" and k != name)
    dep = {k: v for k, v in env.items() if k not in (empty, gone)}
    dep.update({name: SENTINEL, "L5_BTC5M_LEDGER": SENTINEL, "PATH": SENTINEL, "PMUS_API_KEY_ID": SENTINEL})
    d = tmp_path / "deployed.json"
    d.write_text(json.dumps(dep))
    assert TOOL.main([path, "--deployed", str(d)]) == 0
    text = capsys.readouterr().out
    got = json.loads(text)["deployed"]
    assert got["package_names_with_another_value"] == [name]
    assert got["package_names_absent"] == [gone]
    assert got["package_names_absent_and_empty_in_package"] == [empty]
    assert got["in_scope_names_not_in_package"] == ["L5_BTC5M_LEDGER"]
    assert got["package_carried_verbatim"] is False
    assert got["lane_will_log"] == FP.boot_line(dep) and SENTINEL not in text
    # the same set plus what the service holds besides: carried verbatim, and the line for THAT set
    d.write_text(json.dumps(dict(env, L5_BTC5M_LEDGER="/data/x", PATH="/bin")))
    assert TOOL.main([path, "--deployed", str(d)]) == 0
    got = json.loads(capsys.readouterr().out)["deployed"]
    assert got["package_carried_verbatim"] is True and got["in_scope_names_not_in_package"] == ["L5_BTC5M_LEDGER"]
    assert got["lane_will_log"]["all_variables"] == FP.boot_line(env)["all_variables"] + 1


def test_scope():
    assert FP.in_scope("L5_BTC5M_PRIVATE_ORDER_STREAM") and FP.in_scope("PMUS_Q1_ARM")
    for name in ("PMUS_API_KEY_ID", "PMUS_PRIVATE_KEY", "L5_X_TOKEN", "L5_PASSWORD", "PMUS_Q1_SECRET_X",
                 "PATH", "RAILWAY_DEPLOYMENT_ID", "l5_lower", 5, None):
        assert not FP.in_scope(name), name
