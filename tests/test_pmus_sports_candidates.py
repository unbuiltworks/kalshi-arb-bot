import json
import socket
import time

from src import pmus_sports_candidates as SC
from src import pmus_ws_evidence_recorder as R


def _reset():
    SC._last_write.update(t=-1e18, sig=None)
    SC._fetch_cache.update(t=-1e18, url=None, raw=None)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_file_roundtrip_and_stale(tmp_path, monkeypatch):
    _reset()
    monkeypatch.delenv(SC.URL_ENV, raising=False)
    f = tmp_path / "c.json"
    now = time.time()
    assert SC.write(["a", "b"], ["t1"], path=str(f), now=now, force=True)
    t = SC.recorder_targets(path=str(f), now=now)
    assert [x["slug"] for x in t] == ["t1", "a", "b"]
    assert t[0]["market_meta"]["candidates_source"] == "file"
    assert SC.recorder_targets(path=str(f), now=now + 10_000) is None


def test_http_transport_preferred_then_file_fallback(tmp_path):
    _reset()
    port = _free_port()
    srv = SC.serve(port=port, host="127.0.0.1")
    assert srv is not None
    try:
        now = time.time()
        assert SC.write(["m1", "m2"], ["tr"], path="", now=now, force=True)
        url = f"http://127.0.0.1:{port}{SC.ROUTE}"
        doc = SC.read(path="", now=now, url=url)
        assert doc["source"] == "url" and doc["tracked"] == ["tr"]
        _reset()
        assert SC.read(path="", now=now, url=url + "x") is None  # 404
        _reset()
        f = tmp_path / "c.json"
        f.write_text(json.dumps({"v": 1, "t": now, "candidates": ["z"],
                                 "tracked": []}))
        dead = f"http://127.0.0.1:{_free_port()}{SC.ROUTE}"
        doc = SC.read(path=str(f), now=now, url=dead)
        assert doc["source"] == "file" and doc["candidates"] == ["z"]
        _reset()
        assert SC.read(path=str(tmp_path / "nope"), now=now, url=dead) is None
    finally:
        srv.shutdown()
        srv.server_close()
        SC._served.pop("server", None)
        SC._served["body"] = None


def test_stale_http_falls_back():
    _reset()
    SC._fetch_cache.update(t=time.time(), url="u",
                           raw=json.dumps({"v": 1, "t": 0, "candidates": ["a"]}))
    assert SC.read(path="", url="u") is None


def test_malformed_slugs_dropped():
    assert SC._clean(["ok-1", "bad slug", "x/y", "ok-1", ""]) == ["ok-1"]


def test_frame_limit_batched_within_ten():
    slugs = [f"s{i}" for i in range(200)]
    max_subs = 10
    chunk = R.DEFAULT_SUB_CHUNK
    assert R.sub_frames_for(len(slugs), chunk) > max_subs
    fit = -(-len(slugs) // (max_subs // 2))
    frames = R.subscribe_frames(slugs, fit)
    assert len(frames) <= max_subs
    got = set()
    for fr in frames:
        if fr["subscribe"]["subscription_type"] == R.SUB_MARKET_DATA:
            got.update(fr["subscribe"]["market_slugs"])
    assert got == set(slugs)
