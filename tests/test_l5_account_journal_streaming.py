"""The journal opens without holding the events file in memory.

The previous loader read the whole file, kept every entry and re-read the
file to trim it. A restart of the account service then needed more memory
than its container had. These tests pin the replacement to the previous
loader's results, file by file, and bound what opening costs.
"""
import json
import os
import random
import tracemalloc

import pytest

from src import l5_account_journal as AJ
from src import l5_account_snapshot as SNAP


# ---- the previous loader, kept here as the reference
def _old_read_chain(path):
    if not os.path.exists(path):
        return [], False
    with open(path, "r", encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    out, prev, torn = [], AJ.GENESIS, False
    for i, line in enumerate(lines):
        last = i == len(lines) - 1
        try:
            e = json.loads(line)
            body = {k: v for k, v in e.items() if k != "hash"}
            ok = (isinstance(e, dict) and e.get("prev") == prev
                  and e.get("hash")
                  == AJ._sha(prev + SNAP.canonical_json(body)))
        except (ValueError, AttributeError, TypeError):
            ok, e = False, None
        if not ok:
            if last:
                torn = True
                break
            raise AJ.JournalCorrupt(
                "%s line %d" % (os.path.basename(path), i + 1))
        out.append(e)
        prev = e["hash"]
    return out, torn


def _old_trimmed_bytes(path, n):
    with open(path, "r", encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    return "".join(l + "\n" for l in lines[:n]).encode("utf-8")


def _rows(n, keys, seed=0):
    rnd = random.Random(seed)
    return [{"type": "ACTIVITY_TYPE_TRADE",
             "trade": {"id": "T-%d" % rnd.randrange(keys),
                       "marketSlug": "m-%d" % rnd.randrange(5),
                       "price": "0.%02d" % rnd.randrange(1, 99),
                       "qty": str(rnd.randrange(1, 9)),
                       "note": "x" * rnd.randrange(0, 40),
                       "createTime": "2026-12-01T00:00:%02dZ" % (i % 60)}}
            for i in range(n)]


def _build(tmp_path, n=60, keys=12, seed=0):
    d = str(tmp_path / ("j%d" % seed))
    j = AJ.Journal(d)
    j.ingest(_rows(n, keys, seed))
    return d, os.path.join(d, AJ.EVENTS_FILE)


def _state(j):
    return (len(j.events), j.head, j.torn_tail, j.corrupt,
            {k: v["hash"] for k, v in j.by_key.items()},
            [e["hash"] for e in j.current()])


def _damage(kind, raw, rnd):
    lines = raw.split(b"\n")[:-1]
    if kind == "intact":
        return raw
    if kind == "no_final_newline":
        return raw[:-1]
    if kind == "torn_tail":
        return raw[:-rnd.randrange(2, len(lines[-1]))]
    if kind == "garbage_tail":
        return raw + b'{"half":'
    if kind == "blank_tail":
        return raw + b"\n"
    if kind == "two_blank_tail":
        return raw + b"\n\n"
    if kind == "edited_middle":
        i = rnd.randrange(0, len(lines) - 1)
        lines[i] = lines[i].replace(b'"seq":', b'"seq": ', 1) \
            if rnd.random() < 0.5 else lines[i][:-3] + b'"}'
        return b"\n".join(lines) + b"\n"
    if kind == "deleted_middle":
        del lines[rnd.randrange(0, len(lines) - 1)]
        return b"\n".join(lines) + b"\n"
    if kind == "swapped":
        i = rnd.randrange(0, len(lines) - 2)
        lines[i], lines[i + 1] = lines[i + 1], lines[i]
        return b"\n".join(lines) + b"\n"
    if kind == "blank_middle":
        i = rnd.randrange(1, len(lines) - 1)
        lines.insert(i, b"")
        return b"\n".join(lines) + b"\n"
    if kind == "edited_last":
        lines[-1] = lines[-1][:-3] + b'"}'
        return b"\n".join(lines) + b"\n"
    if kind == "empty":
        return b""
    raise AssertionError(kind)


KINDS = ["intact", "no_final_newline", "torn_tail", "garbage_tail",
         "blank_tail", "two_blank_tail", "edited_middle", "deleted_middle",
         "swapped", "blank_middle", "edited_last", "empty"]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("seed", range(6))
def test_open_matches_the_previous_loader(tmp_path, kind, seed):
    d, path = _build(tmp_path, seed=seed)
    rnd = random.Random(seed * 31 + KINDS.index(kind))
    with open(path, "rb") as fh:
        raw = fh.read()
    with open(path, "wb") as fh:
        fh.write(_damage(kind, raw, rnd))
    with open(path, "rb") as fh:
        before = fh.read()
    try:
        old, old_torn = _old_read_chain(path)
        old_corrupt = None
    except AJ.JournalCorrupt as exc:
        old, old_torn, old_corrupt = [], False, str(exc)
    want_bytes = before if old_corrupt else _old_trimmed_bytes(path, len(old))

    j = AJ.Journal(d)
    assert j.corrupt == old_corrupt
    assert len(j.events) == len(old)
    assert j.torn_tail == old_torn
    assert j.head == (old[-1]["hash"] if old else AJ.GENESIS)
    latest = {}
    for e in old:
        latest[e["key"]] = e
    assert j.by_key == latest
    assert [e for e in j.events] == old
    with open(path, "rb") as fh:
        assert fh.read() == want_bytes
    if old_corrupt:
        with pytest.raises(AJ.JournalCorrupt):
            j.ingest(_rows(1, 1))
    else:
        #: the chain continues and a second open agrees with the first
        j.ingest([{"type": "ACTIVITY_TYPE_TRADE",
                   "trade": {"id": "T-NEW", "marketSlug": "m", "price": "0.5",
                             "qty": "1"}}])
        j2 = AJ.Journal(d)
        assert j2.corrupt is None and not j2.torn_tail
        assert _state(j2)[:2] == (len(old) + 1, j.head)
        assert _old_read_chain(path)[0][-1]["hash"] == j.head


def test_an_intact_file_is_not_rewritten(tmp_path):
    d, path = _build(tmp_path)
    ino, size = os.stat(path).st_ino, os.path.getsize(path)
    mtime = os.stat(path).st_mtime_ns
    AJ.Journal(d)
    st = os.stat(path)
    assert (st.st_ino, st.st_size, st.st_mtime_ns) == (ino, size, mtime)
    assert not os.path.exists(path + ".tmp")


def test_a_torn_tail_is_repaired_by_atomic_replace(tmp_path, monkeypatch):
    d, path = _build(tmp_path)
    with open(path, "rb") as fh:
        raw = fh.read()
    with open(path, "ab") as fh:
        fh.write(b'{"torn":')
    torn = raw + b'{"torn":'
    #: a crash before the replace leaves the original untouched
    real = os.replace

    def crash(a, b):
        raise OSError("crash before replace")
    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        AJ.Journal(d)
    with open(path, "rb") as fh:
        assert fh.read() == torn
    monkeypatch.setattr(os, "replace", real)
    j = AJ.Journal(d)
    assert j.torn_tail and j.corrupt is None
    with open(path, "rb") as fh:
        assert fh.read() == raw
    assert not os.path.exists(path + ".tmp")


def test_no_repair_until_both_chains_verify(tmp_path):
    """A torn events tail is left alone when the corrections file is
    damaged: nothing is rewritten on a journal that will refuse."""
    d, path = _build(tmp_path)
    with open(path, "ab") as fh:
        fh.write(b'{"torn":')
    with open(path, "rb") as fh:
        torn = fh.read()
    cpath = os.path.join(d, AJ.CORRECTIONS_FILE)
    bad = b'{"bad": 1}\n{"bad": 2}\n'
    with open(cpath, "wb") as fh:
        fh.write(bad)
    j = AJ.Journal(d)
    assert j.corrupt
    with open(path, "rb") as fh:
        assert fh.read() == torn
    with open(cpath, "rb") as fh:
        assert fh.read() == bad


def test_corrections_damage_keeps_the_events_view(tmp_path):
    d, path = _build(tmp_path)
    cpath = os.path.join(d, AJ.CORRECTIONS_FILE)
    with open(cpath, "wb") as fh:
        fh.write(b'{"bad": 1}\n{"bad": 2}\n')
    j = AJ.Journal(d)
    old, _ = _old_read_chain(path)
    assert j.corrupt and len(j.events) == len(old) and j.corrections == []
    assert len(j.by_key) == len({e["key"] for e in old})


def test_events_log_indexing(tmp_path):
    d, path = _build(tmp_path)
    old, _ = _old_read_chain(path)
    j = AJ.Journal(d)
    assert j.events[-1] == old[-1] and j.events[len(old) - 1] == old[-1]
    assert j.events[0] == old[0] and j.events[-2] == old[-2]
    with pytest.raises(IndexError):
        j.events[len(old)]
    assert bool(j.events) and not bool(AJ.Journal(str(tmp_path / "e")).events)


def test_opening_costs_the_latest_versions_not_the_file(tmp_path):
    """Many revisions of few keys: opening must hold about one version per
    key, however long the file is."""
    d = str(tmp_path / "big")
    j = AJ.Journal(d)
    pad = "p" * 4000
    for rev in range(400):
        j.ingest([{"type": "ACTIVITY_TYPE_TRADE",
                   "trade": {"id": "T-%d" % k, "marketSlug": "m",
                             "price": "0.5", "qty": "1",
                             "note": "%d-%s" % (rev, pad)}}
                  for k in range(5)])
    path = os.path.join(d, AJ.EVENTS_FILE)
    size = os.path.getsize(path)
    assert len(j.events) == 2000 and size > 8_000_000
    del j
    tracemalloc.start()
    j2 = AJ.Journal(d)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(j2.events) == 2000 and len(j2.by_key) == 5
    #: the previous loader peaked above 3x the file size here
    assert peak < size / 10, (peak, size)
