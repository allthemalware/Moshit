"""End-to-end: build a real EffectCraft project headlessly, run ``moshit ec``
on it, and check the result layer, files and pixels."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "effectcraft-plugin" / "tests"))
from ec_harness import read_png  # noqa: E402

from moshit.effectcraft.bridge import RESULT_PREFIX, plan, result_name  # noqa: E402
from moshit.effectcraft.client import Session  # noqa: E402
from moshit.effectcraft.markers import MarkerError, MoshMarker  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which("effectcraft-cli") and shutil.which("ffmpeg")
         and shutil.which("ffprobe")),
    reason="needs effectcraft-cli and ffmpeg")

FPS = 24


def _ec(*args, project=None, save_as=None):
    cmd = ["effectcraft-cli", "run", *args, "--json"]
    if project:
        cmd += ["--project", str(project), "--save"]
    if save_as:
        cmd += ["--save-as", str(save_as)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout[-1500:] + p.stderr[-1500:]
    res = json.loads(p.stdout)
    return [s["result"] for s in (res["result"] if isinstance(res, dict) else res)]


def _moshit(*args):
    return subprocess.run([sys.executable, "-m", "moshit.cli", "ec", *args],
                          capture_output=True, text=True, timeout=900)


@pytest.fixture
def project(tmp_path):
    """Comp "Main" (320x240, 24 fps, 3 s): clip A (moving test pattern) 0-1.5 s,
    clip B (static bars) 1.5-3 s, solid "Map" (hidden, white, left half)."""
    a, b = tmp_path / "A.mp4", tmp_path / "B.mp4"
    for src, out in (("testsrc2=s=320x240:r=24:d=1.5", a),
                     ("smptehdbars=s=320x240:r=24:d=1.5", b)):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", src,
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
    proj = tmp_path / "proj" / "mosh.ecproj"
    proj.parent.mkdir()
    J = json.dumps
    _ec("comp.new", J({"name": "Main", "width": 320, "height": 240, "frameRate": FPS,
                       "duration": 3.0}),
        "file.import", J({"paths": [str(a), str(b)]}),
        "layer.addItem", J({"item": "A.mp4", "time": 0.0}),
        "layer.addItem", J({"item": "B.mp4", "time": 1.5}),
        "layer.newSolid", J({"name": "Map", "color": "#ffffff", "width": 160,
                             "height": 240}),
        "prop.set", J({"layer": "Map", "path": "transform/position", "value": [80, 120]}),
        "layer.setSwitch", J({"layers": ["Map"], "switch": "video", "value": False}),
        save_as=proj)
    return proj


def _add_marker(proj, comment, time=1.5):
    _ec("comp.addMarker", json.dumps({"time": time, "comment": comment}), project=proj)


def _layers(proj):
    return _ec("comp.info", "{}", project=proj)[0]["layers"]


def _frame(proj, t, out):
    p = subprocess.run(["effectcraft-cli", "render-frame", "--project", str(proj),
                        "--comp", "Main", "--time", str(t), "--out", str(out)],
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    return read_png(out)


def _diff(a, b, x0=0, x1=None):
    tot = n = 0
    for ra, rb in zip(a, b):
        for pa, pb in list(zip(ra, rb))[x0:x1]:
            tot += sum(abs(i - j) for i, j in zip(pa, pb))
            n += 3
    return tot / n


def test_result_name():
    m = MoshMarker(time=1.5, duration=0, mode="iframe_removal")
    assert result_name(m) == RESULT_PREFIX + "iframe_removal @ 1.50s"


def test_plan_reads_comp_and_layer_markers(project):
    _add_marker(project, "mosh: iframe_removal dur=1")
    _ec("layer.addMarker", json.dumps({"layers": ["A.mp4"], "time": 0.5,
                                       "comment": "mosh: pframe_duplicate"}),
        project=project)
    jobs = plan(Session(project=project))
    assert [j.marker.mode for j in jobs] == ["pframe_duplicate", "iframe_removal"]
    assert jobs[0].marker.source == "A.mp4" and jobs[1].marker.source == "comp"
    j = jobs[1]
    assert (j.comp, j.width, j.height, j.fps) == ("Main", 320, 240, 24.0)
    assert (j.span.start, j.span.end) == pytest.approx((1.0, 2.5))


@pytest.mark.parametrize("comment", ["mosh: no_such_mode", "mosh: iframe_removal bogus=1",
                                     "mosh: iframe_removal keep_first=maybe",
                                     "mosh: motion_splice motion=Nope",
                                     "mosh: iframe_removal map=Nope"])
def test_plan_rejects_bad_markers(project, comment):
    _add_marker(project, comment)
    with pytest.raises(MarkerError):
        plan(Session(project=project))
    r = _moshit("--project", str(project))
    assert r.returncode == 2 and "Traceback" not in r.stderr


def test_dry_run_changes_nothing(project):
    _add_marker(project, "mosh: iframe_removal dur=1")
    before = _layers(project)
    r = _moshit("--project", str(project), "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "iframe_removal" in r.stdout
    assert _layers(project) == before
    assert not (project.parent / "Moshit Renders").exists()


def test_round_trip_iframe_removal(project, tmp_path):
    _add_marker(project, "mosh: iframe_removal dur=1")
    ref = _frame(project, 2.0, tmp_path / "ref.png")
    r = _moshit("--project", str(project))
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    layers = _layers(project)
    top = layers[0]
    assert top["name"] == RESULT_PREFIX + "iframe_removal @ 1.50s"
    assert top["type"] == "Footage" and top["switches"]["video"]
    assert top["in"] == pytest.approx(1.0, abs=1 / FPS)
    assert top["out"] == pytest.approx(2.5, abs=1 / FPS)
    names = [l["name"] for l in layers]
    assert {"A.mp4", "B.mp4", "Map"} <= set(names)          # originals untouched
    renders = project.parent / "Moshit Renders"
    movs = sorted(p.name for p in renders.glob("*.mov"))
    assert any(n.endswith(".pre.mov") for n in movs)
    assert any(n.endswith(".post.mov") for n in movs)
    assert any(not n.endswith((".pre.mov", ".post.mov", ".motion.mov")) for n in movs)
    # B's leading I-frame is dropped: A's last pixels persist into B's span
    got = _frame(project, 2.0, tmp_path / "got.png")
    assert _diff(got, ref) > 10
    # re-running replaces rather than stacking
    r = _moshit("--project", str(project))
    assert r.returncode == 0, r.stderr[-2000:]
    assert sum(l["name"].startswith(RESULT_PREFIX) for l in _layers(project)) == 1
    # no leftover render-queue items
    assert _ec("renderQueue.list", "{}", project=project)[0]["items"] == []


def test_map_becomes_luma_matte(project, tmp_path):
    _add_marker(project, "mosh: iframe_removal dur=1 map=Map")
    ref = _frame(project, 2.0, tmp_path / "ref.png")
    r = _moshit("--project", str(project))
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    layers = {l["name"]: l for l in _layers(project)}
    res = layers[RESULT_PREFIX + "iframe_removal @ 1.50s"]
    assert res["trackMatte"] and res["trackMatte"]["kind"].lower().startswith("luma")
    assert res["trackMatte"]["layer"] == layers["Map"]["id"]
    assert layers["Map"]["switches"]["video"] is False
    got = _frame(project, 2.0, tmp_path / "got.png")
    assert _diff(got, ref, 0, 150) > 10          # left half: moshed
    assert _diff(got, ref, 170, None) < 3        # right half: original


def test_motion_source(project):
    _add_marker(project, 'mosh: motion_splice motion="A.mp4" dur=1')
    r = _moshit("--project", str(project))
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    renders = project.parent / "Moshit Renders"
    assert list(renders.glob("*.motion.mov"))
    assert _layers(project)[0]["name"] == RESULT_PREFIX + "motion_splice @ 1.50s"
