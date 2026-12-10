"""Every src module the BTC5m lane can import (lazily too) is in its image.

The lane Dockerfile copies files one by one. On 2026-12-10 a campaign armed
on an image without src/l5_btc5m_fill_ev.py and l5_btc5m_fill_prob.py, and
every step failed closed with CONTROLLER_ERROR (ImportError)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "deploy" / "l5_btc5m_live" / "Dockerfile"
IMPORT = re.compile(r"^\s*(?:from src import ([A-Za-z0-9_]+)|from src\.([A-Za-z0-9_]+) import|import src\.([A-Za-z0-9_]+))", re.M)


def _copied():
    out = set()
    for line in DOCKERFILE.read_text().splitlines():
        m = re.match(r"\s*COPY\s+src/([A-Za-z0-9_]+)\.py\s", line)
        if m:
            out.add(m.group(1))
    return out


def _entry_modules():
    text = DOCKERFILE.read_text()
    return set(re.findall(r"src[./]([A-Za-z0-9_]+)", " ".join(
        l for l in text.splitlines() if l.strip().startswith(("CMD", "ENTRYPOINT"))))) | {"l5_btc5m_runner"}


def test_every_transitive_src_import_is_copied():
    copied = _copied()
    todo, seen = list(_entry_modules()), set()
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        p = ROOT / "src" / (m + ".py")
        if not p.exists():
            continue
        for g in IMPORT.findall(p.read_text()):
            dep = next(x for x in g if x)
            if (ROOT / "src" / (dep + ".py")).exists():
                todo.append(dep)
    #: scope: the lane's own l5_btc5m_* modules (other packages reach
    #: modules only on paths this lane never runs)
    missing = sorted(m for m in seen if m.startswith("l5_btc5m_")
                     and (ROOT / "src" / (m + ".py")).exists()
                     and m not in copied)
    assert not missing, missing
