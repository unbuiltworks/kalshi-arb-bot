from src import pmus_btc5m_calib_capture as capture


def test_recount_after_external_archive(tmp_path, monkeypatch):
    sink = capture.Sink(tmp_path, 40, 10, free_fn=lambda _: 10)
    sink.dir.mkdir()
    old = sink.dir / 'btc5m_20261201_00.jsonl'
    old.write_bytes(b'x' * 40)
    clock = [100.]
    monkeypatch.setattr(capture.time, 'monotonic', lambda: clock[0])
    assert not sink.write({'n': 1})
    assert old.read_bytes() == b'x' * 40
    old.rename(tmp_path / 'archived')
    clock[0] += 59
    assert not sink.write({'n': 2})
    clock[0] += 1
    assert sink.write({'n': 3})
    assert sink._usage() == 8
    assert not sink.write({'n': 'x' * 40})
    sink.free_fn = lambda _: 9
    assert not sink.write({'n': 4})
    assert (sink.written, sink.refused) == (1, 4)
