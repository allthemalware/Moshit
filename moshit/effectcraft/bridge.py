"""Plan and run the EffectCraft <-> Moshit round trip.

For each mosh span (see :mod:`.markers`) in a composition:

1. Delete any earlier result layer of the same name (re-running replaces).
2. Hide (video switch off) every result layer and the span's ``map`` layer.
3. Render the comp to ProRes 4444 (``renderQueue.add`` with ``format:
   prores``, ``proresProfile: 4444``, ``timeSpan: custom``, ``start``/``end``)
   in two parts split at the marker time ``t``: ``[start, t]`` as
   ``<out_dir>/<slug>.pre.mov`` (skipped when ``start == t``) and ``[t, end]``
   as ``<slug>.post.mov``. Separate parts matter: Moshit encodes each clip
   with one leading I-frame, so only a clip boundary gives a mosh like
   ``iframe_removal`` a keyframe to drop. If ``motion`` is set, also render
   ``[t, end]`` with that layer soloed to ``<slug>.motion.mov``. Remove the
   queue items after.
4. Run Moshit (:func:`moshit_render`) to ``<out_dir>/<slug>.mov``.
5. Import it, add it at the top of the stack (``index: 1``) starting at the
   span start, rename it to the job's ``name``. With ``map``, set the map
   layer as its luma track matte (the map stays hidden).
6. Restore the video switches changed in step 2, except the map's.

Result layers are named ``RESULT_PREFIX + "<mode> @ <time>s"`` with time to
two decimals; layers with that prefix are never treated as sources and their
markers are ignored. ``<slug>`` is the name made filesystem-safe.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..cli import _parse_params
from ..engine import EngineConfig, MoshEngine
from ..modes import get_mode, load_modes
from ..project import Project
from .client import EffectCraftError, Session, Step
from .markers import MarkerError, MoshMarker, Span, resolve_spans, to_marker

RESULT_PREFIX = "[moshit] "


@dataclass(frozen=True)
class Job:
    span: Span
    comp: str           # composition name
    width: int
    height: int
    fps: float
    name: str           # result layer name

    @property
    def marker(self) -> MoshMarker:
        return self.span.marker


_TRUE_WORDS = ("1", "true", "yes", "on", "y")
_FALSE_WORDS = ("0", "false", "no", "off", "n")


def result_name(marker: MoshMarker) -> str:
    """``RESULT_PREFIX + f"{marker.mode} @ {marker.time:.2f}s"``."""
    return f"{RESULT_PREFIX}{marker.mode} @ {marker.time:.2f}s"


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-") or "moshit"


def _is_result(layer: Dict[str, Any]) -> bool:
    return str(layer.get("name", "")).startswith(RESULT_PREFIX)


def _coerce_params(mode: str, params: Dict[str, str], has_motion: bool,
                   has_pre: bool = True) -> Dict[str, Any]:
    """Validate and coerce a marker's string parameters like ``moshit mosh
    --param`` does, then add the bridge's defaults (see :func:`moshit_render`).
    Raises :class:`MarkerError`."""
    load_modes()
    try:
        mode_obj = get_mode(mode)
    except KeyError:
        raise MarkerError(f"unknown mode {mode!r} (see `moshit modes`)") from None
    schema = {p.name: p for p in mode_obj.params}
    pairs = []
    for key, value in params.items():
        param = schema.get(key)
        if (param is not None and param.kind == "bool"
                and value.strip().lower() not in _TRUE_WORDS + _FALSE_WORDS):
            raise MarkerError(f"{mode}: {key}={value!r} is not a yes/no value")
        pairs.append(f"{key}={value}")
    try:
        out = _parse_params(pairs, mode)
    except SystemExit as exc:
        text = str(exc.code)
        if text.startswith("--param "):
            text = text[len("--param "):]
        raise MarkerError(f"{mode}: {text}") from None
    if "source" in schema and "source" not in out:
        if not has_motion:
            raise MarkerError(f"{mode} needs a motion source: add motion=<layer>")
        out["source"] = "motion"
    if mode == "iframe_removal" and has_pre:
        out.setdefault("keep_first", False)
    return out


def _find_layer(layers: Sequence[Dict[str, Any]], name: str, what: str) -> Dict[str, Any]:
    for layer in layers:
        if layer["name"] == name and not _is_result(layer):
            return layer
    raise MarkerError(f"{what}={name!r} names no layer of the composition")


def _run_in(session: Session, comp: str, steps: Sequence[Step], *,
            save: bool = False) -> List[Any]:
    """Run ``steps`` with ``comp`` open (layer commands act on the open comp)."""
    return session.run([("comp.open", {"comp": comp}), *steps], save=save)[1:]


def plan(session: Session, comp: Optional[str] = None) -> List[Job]:
    """Jobs for every mosh marker on ``comp`` (default: the active comp) and
    on its layers, in time order. Uses ``comp.info`` and ``markers.list``.
    Raises :class:`~moshit.effectcraft.markers.MarkerError` for an unknown
    Moshit mode, a parameter the mode does not have or an invalid value
    (Moshit's own ``--param`` validation), or a ``motion``/``map`` naming no
    layer of the comp."""
    steps: List[Step] = [("comp.info", {"comp": comp} if comp else {}),
                         ("markers.list", {})]
    info, comp_entries = (_run_in(session, comp, steps) if comp
                          else session.run(steps))
    sources = [l for l in info["layers"] if not _is_result(l)]
    found = [("comp", e) for e in comp_entries]
    if sources:
        listed = _run_in(session, info["name"],
                         [("markers.list", {"layer": l["id"]}) for l in sources])
        for layer, entries in zip(sources, listed):
            found.extend((layer["name"], e) for e in entries)

    markers: List[MoshMarker] = []
    for source, entry in found:
        try:
            marker = to_marker(entry, source)
            if marker is None:
                continue
            _coerce_params(marker.mode, marker.params, marker.motion is not None)
            if marker.motion is not None:
                _find_layer(sources, marker.motion, "motion")
            if marker.map is not None:
                _find_layer(sources, marker.map, "map")
        except MarkerError as exc:
            raise MarkerError(f"marker at {float(entry['time']):.2f}s "
                              f"({source}): {exc}") from None
        markers.append(marker)

    width, height = int(info["width"]), int(info["height"])
    fps = float(info["frameRate"])
    return [Job(span, info["name"], width, height, fps, result_name(span.marker))
            for span in resolve_spans(markers, float(info["duration"]))]


def moshit_render(pre: Optional[Path], post: Path, motion: Optional[Path],
                  mode: str, params: Dict[str, str], out: Path, *, width: int,
                  height: int, fps: float, work_dir: Optional[Path] = None) -> Path:
    """Mosh across the cut between ``pre`` and ``post`` and export ProRes
    (Moshit's ``prores_mov`` profile) to ``out``; return ``out``.

    Builds a :class:`moshit.project.Project` at the comp's geometry and frame
    rate: ``pre`` (if given) then ``post`` on the main track, ``motion`` (if
    given) on the motion track labelled ``"motion"``, and one mosh op
    ``mode(params)`` targeting the ``post`` clip, then ``Project.render(...,
    profile="prores_mov", export_path=out)``. ``params`` are coerced and
    validated exactly like ``moshit mosh --param`` (``MarkerError`` on a bad
    one). Defaults the bridge adds when the marker does not set them: a
    ``source`` parameter becomes ``"motion"`` when ``motion`` is given, and
    ``iframe_removal``'s ``keep_first`` becomes false when there is a ``pre``
    clip (the bleed across the marker is the point)."""
    mosh_params = _coerce_params(mode, params, motion is not None, pre is not None)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    own_work = work_dir is None
    work = Path(tempfile.mkdtemp(prefix="moshit_ec_")) if own_work else Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    try:
        engine = MoshEngine(EngineConfig(width=int(width), height=int(height),
                                         fps=float(fps), work_dir=str(work)))
        project = Project(name=out.stem, config=engine.config)
        if pre is not None:
            project.add_clip(project.import_media(engine, pre, label="pre").id,
                             track="main")
        post_media = project.import_media(engine, post, label="post")
        post_clip = project.add_clip(post_media.id, track="main")
        if motion is not None:
            project.add_clip(project.import_media(engine, motion, label="motion",
                                                  role="motion").id, track="motion")
        project.add_mosh(mode, mosh_params, post_clip.id)
        project.render(engine, work / f"{out.stem}.avi", profile="prores_mov",
                       export_path=out)
    finally:
        if own_work:
            shutil.rmtree(work, ignore_errors=True)
    return out


Switch = Tuple[str, List[Any], bool]        # (switch name, layer ids, value)


def _switch_steps(switches: Sequence[Switch]) -> List[Step]:
    return [("layer.setSwitch", {"layers": ids, "switch": name, "value": value})
            for name, ids, value in switches if ids]


def _render_parts(session: Session, comp: str, parts: Sequence[Tuple[Path, float, float]],
                  before: Sequence[Step] = ()) -> None:
    """Queue ``(output, start, end)`` ProRes 4444 renders of ``comp`` and
    render them (after running the ``before`` steps)."""
    steps = list(before)
    steps += [("renderQueue.add", {
        "comp": comp, "format": "prores", "proresProfile": "4444",
        "timeSpan": "custom", "start": start, "end": end, "output": str(path)})
        for path, start, end in parts]
    steps.append(("renderQueue.render", {"wait": True}))
    _run_in(session, comp, steps, save=True)
    for path, _start, _end in parts:
        if not path.is_file():
            raise EffectCraftError(f"EffectCraft did not write {path}")


def _clean_up(session: Session, comp: str, queued: Sequence[Path],
              undo: Sequence[Switch]) -> None:
    """Drop our render-queue items and put the switches back."""
    steps: List[Step] = []
    if queued:
        wanted = {str(p) for p in queued}
        items = _run_in(session, comp, [("renderQueue.list", {})])[0]["items"]
        steps += [("renderQueue.remove", {"item": item["id"]}) for item in items
                  if item.get("outputPath") in wanted]
    steps += _switch_steps(undo)
    if steps:
        _run_in(session, comp, steps, save=True)


def run_job(session: Session, job: Job, *, out_dir: Path,
            log: Callable[[str], None] = print) -> Path:
    """Run steps 1-6 for one job; return the moshed file."""
    marker = job.marker
    fps = job.fps
    start_f = round(job.span.start * fps)
    cut_f = min(max(round(marker.time * fps), start_f), round(job.span.end * fps))
    end_f = round(job.span.end * fps)
    if end_f <= cut_f:
        raise ValueError(f"{job.name}: nothing to render after the marker")
    start, cut, end = start_f / fps, cut_f / fps, end_f / fps
    _coerce_params(marker.mode, marker.params, marker.motion is not None)

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / _slug(job.name)
    pre_path = Path(f"{base}.pre.mov")
    post_path = Path(f"{base}.post.mov")
    motion_path = Path(f"{base}.motion.mov")
    out_path = Path(f"{base}.mov")
    for stale in (pre_path, post_path, motion_path, out_path):
        if stale.exists():
            stale.unlink()

    layers = _run_in(session, job.comp, [("comp.info", {"comp": job.comp})])[0]["layers"]
    sources = [l for l in layers if not _is_result(l)]
    motion_layer = (_find_layer(sources, marker.motion, "motion")
                    if marker.motion is not None else None)
    map_layer = (_find_layer(sources, marker.map, "map")
                 if marker.map is not None else None)
    results = [l for l in layers if _is_result(l)]
    stale_results = [l["id"] for l in results if l["name"] == job.name]
    visible_results = [l["id"] for l in results
                       if l["name"] != job.name and l["switches"]["video"]]

    # 1-2: replace an earlier result, hide the results and the map
    hide = list(visible_results)
    if map_layer is not None and map_layer["switches"]["video"]:
        hide.append(map_layer["id"])
    queued: List[Path] = []
    undo: List[Switch] = [("video", visible_results, True)]
    failed = True
    try:
        setup: List[Step] = []
        if stale_results:
            setup.append(("edit.clear", {"layers": stale_results}))
        setup += _switch_steps([("video", hide, False)])
        if setup:
            _run_in(session, job.comp, setup, save=True)

        # 3: render the parts
        parts = []
        if cut_f > start_f:
            parts.append((pre_path, start, cut))
        parts.append((post_path, cut, end))
        queued.extend(p for p, _s, _e in parts)
        log(f"{job.name}: rendering {start:.2f}s-{end:.2f}s")
        _render_parts(session, job.comp, parts)

        if motion_layer is not None:
            others = [l["id"] for l in layers
                      if l["switches"]["solo"] and l["id"] != motion_layer["id"]]
            before: List[Switch] = [("solo", others, False)]
            undo.append(("solo", others, True))
            if not motion_layer["switches"]["video"]:
                before.append(("video", [motion_layer["id"]], True))
                undo.append(("video", [motion_layer["id"]], False))
            before.append(("solo", [motion_layer["id"]], True))
            if not motion_layer["switches"]["solo"]:
                undo.append(("solo", [motion_layer["id"]], False))
            queued.append(motion_path)
            _render_parts(session, job.comp, [(motion_path, cut, end)],
                          _switch_steps(before))
        failed = False
    finally:
        try:
            _clean_up(session, job.comp, queued, undo)
        except EffectCraftError as exc:
            if not failed:
                raise
            log(f"warning: could not restore {job.comp!r}: {exc}")

    # 4: mosh
    log(f"{job.name}: moshing ({marker.mode})")
    moshit_render(pre_path if cut_f > start_f else None, post_path,
                  motion_path if motion_layer is not None else None,
                  marker.mode, marker.params, out_path,
                  width=job.width, height=job.height, fps=job.fps)

    # 5: put the result back above the originals, replacing earlier imports of it
    summary = session.call("project.summary", {})
    stale_items = [i["id"] for i in summary["items"]
                   if i.get("name") == out_path.name
                   and i.get("type") not in ("Folder", "Composition")]
    imported = session.run(
        ([("project.delete", {"items": stale_items})] if stale_items else [])
        + [("file.import", {"paths": [str(out_path)]})], save=True)
    item = imported[-1]["items"][0]
    place: List[Step] = [
        ("layer.addItem", {"item": item, "time": start, "index": 1}),
        ("layer.rename", {"layer": "#1", "name": job.name})]
    if map_layer is not None:
        place.append(("layer.setTrackMatte",
                      {"layer": "#1", "matte": map_layer["id"], "kind": "luma"}))
    try:
        _run_in(session, job.comp, place, save=True)
    except EffectCraftError:
        try:                    # the item goes with any layer already made from it
            session.call("project.delete", {"items": [item]}, save=True)
        except EffectCraftError:
            pass
        raise
    log(f"{job.name}: done -> {out_path}")
    return out_path


def run(session: Session, comp: Optional[str] = None, *,
        out_dir: Optional[Path] = None, dry_run: bool = False,
        log: Callable[[str], None] = print) -> List[Path]:
    """Plan and run every job. ``out_dir`` defaults to ``<project dir>/Moshit
    Renders`` for project sessions and is required (``ValueError``) for bridge
    sessions. ``dry_run`` logs the plan and returns ``[]`` without rendering.
    Project sessions save the project after each job."""
    if out_dir is None and not dry_run:
        if session.project is None:
            raise ValueError("out_dir is required when running against the bridge")
        out_dir = session.project.resolve().parent / "Moshit Renders"
    jobs = plan(session, comp)
    if not jobs:
        log("no mosh markers found")
        return []
    if dry_run:
        for job in jobs:
            log(f"{job.marker.mode}  source={job.marker.source}  "
                f"span={job.span.start:.2f}-{job.span.end:.2f}s  -> {job.name}")
        return []
    return [run_job(session, job, out_dir=Path(out_dir), log=log) for job in jobs]
