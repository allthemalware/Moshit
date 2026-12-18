"""Filter-graph wiring checks that need no ffmpeg binary.

An ffmpeg pad can feed exactly one filter input; reusing a label fails the whole
render ("matches no streams"). These build the graphs and check every label is
produced once and consumed once."""
import re
from collections import Counter

import pytest

from moshit.ffmpeg import BLEND_MODES, MASK_MODES, FFmpeg

_LABEL = re.compile(r"\[([^\]]+)\]")


class _Capture(FFmpeg):
    def __init__(self):                    # no binary lookup
        self.args = None

    def _run(self, args, desc):
        self.args = list(args)
        return ""


def _graph(ff):
    return ff.args[ff.args.index("-filter_complex") + 1]


def _check_labels(graph, final):
    produced, consumed = Counter(), Counter()
    for chain in graph.split(";"):
        head = re.match(r"^((?:\[[^\]]+\])*)", chain).group(1)
        tail = re.search(r"((?:\[[^\]]+\])*)$", chain).group(1)
        consumed.update(_LABEL.findall(head))
        produced.update(_LABEL.findall(tail))
    streams = {k for k in consumed if re.fullmatch(r"\d+:v", k)}
    assert all(n == 1 for k, n in consumed.items() if k not in streams), \
        {k: n for k, n in consumed.items() if n > 1}
    assert all(n == 1 for n in produced.values()), \
        {k: n for k, n in produced.items() if n > 1}
    assert set(produced) - set(consumed) == {final}
    assert set(consumed) - streams <= set(produced)


@pytest.mark.parametrize("nlayers", [1, 2, 3])
@pytest.mark.parametrize("blend", ["normal"] + sorted(BLEND_MODES))
@pytest.mark.parametrize("mask", [None, {"source": "luma", "lo": 0.3, "hi": 0.6}])
def test_composite_labels_used_once(blend, nlayers, mask):
    ff = _Capture()
    layers = [{"input": f"l{i}.avi", "start": i, "length": 24,
               "opacity": 0.8, "blend": blend if i else "normal",
               "head_fade": 2, "mask": mask} for i in range(nlayers)]
    ff.composite_video(layers, "out.avi", total_frames=30, width=160,
                       height=120, fps=24)
    _check_labels(_graph(ff), f"acc{nlayers}")


@pytest.mark.parametrize("mode", MASK_MODES)
def test_finish_fx_matte_labels_used_once(mode):
    ff = _Capture()
    meta = [{"n": 24, "pixel": ["rgbashift=rh=8"],
             "fx_mask": {"source": "luma", "lo": 0.3, "hi": 0.6, "mode": mode}}]
    ff.finish_video(["a.avi"], meta, "out.avi", fps=24, width=160, height=120)
    graph = _graph(ff)
    _check_labels(graph, ff.args[ff.args.index("-map") + 1].strip("[]"))
