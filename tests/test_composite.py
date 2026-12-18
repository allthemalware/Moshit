"""Multi-track compositing through the real pixel compositor (ffmpeg-gated)."""
import shutil

import pytest

from moshit.ffmpeg import BLEND_MODES

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="ffmpeg/ffprobe not on PATH")


def _two_track(project, engine, make_clip, *, opacity=1.0, blend="normal",
               top_start=0):
    """Bottom track = full-frame red; a new top track = full-frame blue."""
    red = make_clip("red.mp4", color="red")
    blue = make_clip("blue.mp4", color="blue")
    mr = project.import_media(engine, red, label="red", role="main")
    mb = project.import_media(engine, blue, label="blue", role="main")
    project.add_clip(mr.id, "main")
    v2 = project.add_track()
    cb = project.add_clip(mb.id, v2.id)
    cb.start, cb.opacity, cb.blend_mode = top_start, opacity, blend
    return project


def test_opacity_blends_layers(project, engine, make_clip, tmp_path, probe):
    _two_track(project, engine, make_clip, opacity=0.5)
    out = tmp_path / "o.avi"
    r = project.render(engine, out)
    assert r["frames"] == 24                          # both clips 0..24
    px = probe.pixel(out, 12, 80, 60)
    assert px[0] > 80 and px[2] > 80 and px[1] < 70    # red+blue mix, low green


def test_screen_blend_brightens(project, engine, make_clip, tmp_path, probe):
    _two_track(project, engine, make_clip, blend="screen")
    out = tmp_path / "s.avi"
    project.render(engine, out)
    px = probe.pixel(out, 12, 80, 60)
    assert px[0] > 150 and px[2] > 150 and px[1] < 70  # screen(red,blue)=magenta


def test_gap_shows_lower_track(project, engine, make_clip, tmp_path, probe):
    _two_track(project, engine, make_clip, top_start=12)
    out = tmp_path / "g.avi"
    r = project.render(engine, out)
    assert r["frames"] == 36                           # blue (len 24) starts at 12
    early = probe.pixel(out, 2, 80, 60)
    late = probe.pixel(out, 20, 80, 60)
    assert early[0] > 150 and early[2] < 80            # red before the top clip
    assert late[2] > 150 and late[0] < 80              # blue once it starts


def test_intra_track_crossfade_dissolves(project, engine, make_clip, tmp_path, probe):
    # two clips on an upper track that overlap in time should cross-dissolve
    mr = project.import_media(engine, make_clip("red.mp4", color="red"),
                              label="red", role="main")
    mg = project.import_media(engine, make_clip("green.mp4", color="green"),
                              label="green", role="main")
    mb = project.import_media(engine, make_clip("blue.mp4", color="blue"),
                              label="blue", role="main")
    project.add_clip(mr.id, "main")                  # spine -> composite (2 tracks)
    v2 = project.add_track()
    project.add_clip(mg.id, v2.id)                   # green 0..24
    cb = project.add_clip(mb.id, v2.id)
    cb.start = 18                                     # overlap green's tail by 6
    out = tmp_path / "x.avi"
    project.render(engine, out)
    px = probe.pixel(out, 20, 80, 60)                # inside the 18..24 dissolve
    assert px[1] > 40 and px[2] > 60                 # green AND blue both present


def test_free_position_gap_renders_black(project, engine, make_clip, tmp_path, probe):
    # a free-positioned gap on the main track shows black and lengthens the output
    mr = project.import_media(engine, make_clip("red.mp4", color="red"),
                              label="red", role="main")
    c = project.add_clip(mr.id, "main")
    c.start = 6                                       # 6-frame leading gap
    out = tmp_path / "g.avi"
    r = project.render(engine, out)
    assert r["frames"] == 30                          # 6 gap + 24
    assert sum(probe.pixel(out, 2, 80, 60)) < 40      # black in the gap
    assert probe.pixel(out, 15, 80, 60)[0] > 150      # red after it


def test_single_track_keeps_fast_path(project, engine, make_clip, tmp_path, probe):
    # one clean main-track clip -> flat/fast path, geometry + count unchanged
    src = make_clip("a.mp4")
    m = project.import_media(engine, src, role="main")
    project.add_clip(m.id, "main")
    out = tmp_path / "f.avi"
    r = project.render(engine, out)
    assert r["frames"] == 24 and probe.dims(out) == "160x120"


def _stack(project, engine, make_clip, colors, blend):
    """One clip per track, bottom to top; every track above the first uses
    *blend*."""
    for i, color in enumerate(colors):
        m = project.import_media(engine, make_clip(f"{color}.mp4", color=color),
                                 label=color, role="main")
        track = "main" if i == 0 else project.add_track().id
        c = project.add_clip(m.id, track)
        if i:
            c.blend_mode = blend
    return project


@pytest.mark.parametrize("ntracks", [2, 3])
@pytest.mark.parametrize("blend", sorted(BLEND_MODES))
def test_blend_modes_render_multi_track(project, engine, make_clip, tmp_path,
                                        probe, blend, ntracks):
    # every blend mode must render with two and three stacked tracks
    _stack(project, engine, make_clip, ["red", "green", "blue"][:ntracks], blend)
    out = tmp_path / f"{blend}{ntracks}.avi"
    r = project.render(engine, out)
    assert r["frames"] == 24 and probe.dims(out) == "160x120"


def test_blend_three_tracks_sees_whole_stack(project, engine, make_clip,
                                            tmp_path, probe):
    # the top blend must see the composite of both tracks below it, so adding a
    # red bottom track under green+blue has to change the result
    from moshit.project import Project
    _stack(project, engine, make_clip, ["red", "green", "blue"], "screen")
    three = tmp_path / "s3.avi"
    project.render(engine, three)
    pair = Project(name="pair", config=engine.config,
                   assets_dir=str(tmp_path / "pair"))
    _stack(pair, engine, make_clip, ["green", "blue"], "screen")
    two = tmp_path / "s2.avi"
    pair.render(engine, two)
    a, b = probe.pixel(three, 12, 80, 60), probe.pixel(two, 12, 80, 60)
    assert max(abs(x - y) for x, y in zip(a, b)) > 40
