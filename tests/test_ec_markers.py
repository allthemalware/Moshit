import pytest

from moshit.effectcraft.markers import (DEFAULT_PRE, MarkerError, MoshMarker,
                                        parse_comment, resolve_spans, to_marker)


def test_parse_basic_and_case():
    assert parse_comment("mosh: iframe_removal") == ("iframe_removal", {})
    assert parse_comment("MOSH:pframe_drop  every=3") == ("pframe_drop", {"every": "3"})
    assert parse_comment("  Mosh : surge intensity=0.5 map=Matte") == \
        ("surge", {"intensity": "0.5", "map": "Matte"})


def test_parse_quoted_values():
    assert parse_comment('mosh: motion_splice motion="Clip B" loop_motion=true') == \
        ("motion_splice", {"motion": "Clip B", "loop_motion": "true"})


@pytest.mark.parametrize("c", ["cut", "", "moshing is fun", "note: mosh: x", "mosh"])
def test_not_a_mosh_marker(c):
    assert parse_comment(c) is None


@pytest.mark.parametrize("c", ["mosh:", "mosh:   ", "mosh: m stray", "mosh: m =1",
                               "mosh: m a=1 a=2", 'mosh: m motion="Clip B'])
def test_bad_mosh_comments(c):
    with pytest.raises(MarkerError):
        parse_comment(c)


def test_to_marker_splits_reserved_keys():
    m = to_marker({"time": 1.5, "duration": 0.0, "index": 0, "label": "Red",
                   "comment": 'mosh: motion_splice motion="B" map=M pre=0.25 dur=1 '
                              'loop_motion=true'}, source="A")
    assert m == MoshMarker(time=1.5, duration=0.0, mode="motion_splice",
                           params={"loop_motion": "true"}, motion="B", map="M",
                           pre=0.25, dur=1.0, source="A")
    assert to_marker({"time": 0, "duration": 0, "comment": "cut"}) is None
    d = to_marker({"time": 2, "duration": 0.5, "comment": "mosh: surge"})
    assert d.pre == DEFAULT_PRE and d.dur is None and d.source == "comp"


@pytest.mark.parametrize("bad", ["pre=-1", "pre=abc", "dur=-0.5", "dur=x"])
def test_to_marker_rejects_bad_timing(bad):
    with pytest.raises(MarkerError):
        to_marker({"time": 1, "duration": 0, "comment": f"mosh: surge {bad}"})


def _m(t, dur=0.0, **kw):
    return MoshMarker(time=t, duration=dur, mode="surge", **kw)


def test_resolve_spans_rules():
    a = _m(1.0)                    # point marker -> until next marker
    b = _m(2.0, dur=0.75)          # own duration
    c = _m(4.0, dur=1.0)
    spans = resolve_spans([b, a, c], comp_duration=10.0)
    assert [s.marker for s in spans] == [a, b, c]
    assert (spans[0].start, spans[0].end) == pytest.approx((0.5, 2.0))
    assert (spans[1].start, spans[1].end) == pytest.approx((1.5, 2.75))
    assert (spans[2].start, spans[2].end) == pytest.approx((3.5, 5.0))


def test_resolve_spans_default_override_and_clamp():
    last = _m(9.0)                              # nothing after -> default 2s, clamped
    over = _m(1.0, dur=5.0, pre=2.0)            # pre clamps at 0
    spans = resolve_spans([over, last], comp_duration=10.0)
    assert (spans[0].start, spans[0].end) == pytest.approx((0.0, 6.0))
    assert (spans[1].start, spans[1].end) == pytest.approx((8.5, 10.0))
    d = resolve_spans([MoshMarker(time=1.0, duration=3.0, mode="surge", dur=0.5)], 10.0)
    assert d[0].end == pytest.approx(1.5)
    assert resolve_spans([_m(10.0, pre=0.0)], comp_duration=10.0) == []
    only = resolve_spans([_m(3.0)], comp_duration=10.0, default=1.25)
    assert only[0].end == pytest.approx(4.25)
