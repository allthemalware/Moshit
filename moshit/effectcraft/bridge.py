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

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .client import Session
from .markers import MoshMarker, Span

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


def result_name(marker: MoshMarker) -> str:
    """``RESULT_PREFIX + f"{marker.mode} @ {marker.time:.2f}s"``."""
    raise NotImplementedError


def plan(session: Session, comp: Optional[str] = None) -> List[Job]:
    """Jobs for every mosh marker on ``comp`` (default: the active comp) and
    on its layers, in time order. Uses ``comp.info`` and ``markers.list``.
    Raises :class:`~moshit.effectcraft.markers.MarkerError` for an unknown
    Moshit mode, a parameter the mode does not have or an invalid value
    (Moshit's own ``--param`` validation), or a ``motion``/``map`` naming no
    layer of the comp."""
    raise NotImplementedError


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
    ``iframe_removal``'s ``keep_first`` becomes false (the bleed across the
    marker is the point)."""
    raise NotImplementedError


def run_job(session: Session, job: Job, *, out_dir: Path,
            log: Callable[[str], None] = print) -> Path:
    """Run steps 1-6 for one job; return the moshed file."""
    raise NotImplementedError


def run(session: Session, comp: Optional[str] = None, *,
        out_dir: Optional[Path] = None, dry_run: bool = False,
        log: Callable[[str], None] = print) -> List[Path]:
    """Plan and run every job. ``out_dir`` defaults to ``<project dir>/Moshit
    Renders`` for project sessions and is required (``ValueError``) for bridge
    sessions. ``dry_run`` logs the plan and returns ``[]`` without rendering.
    Project sessions save the project after each job."""
    raise NotImplementedError
