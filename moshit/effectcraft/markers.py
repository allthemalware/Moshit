"""The ``mosh:`` marker grammar.

A marker comment ``mosh: <mode> [key=value ...]`` (``mosh`` case-insensitive,
whitespace around ``:`` optional) asks for Moshit mode ``<mode>`` over a span.
Tokens after the mode are split shell-style (:func:`shlex.split`), so values
with spaces are quoted: ``motion="Clip B"``. Every token must be ``key=value``.

Reserved keys (consumed by the bridge, not passed to Moshit):

* ``motion=<layer>`` -- layer rendered on its own as the mode's motion source.
* ``map=<layer>``    -- layer used as a luma track matte for the result
  (white = moshed, black = original), like a mosh map.
* ``pre=<seconds>``  -- lead-in rendered before the marker (default 0.5).
* ``dur=<seconds>``  -- span length after the marker; overrides the marker's
  own duration.

All other pairs are Moshit mode parameters, kept as strings (validated and
coerced later against the mode's schema).

Span after a marker at time ``t``: ``dur`` if given, else the marker duration
if > 0, else up to the next mosh marker (any source) strictly later than
``t``, else ``default`` seconds; clamped to ``[0, comp_duration]``. The span
starts at ``max(0, t - pre)``. A span with nothing after the marker is dropped.
"""
from __future__ import annotations

import math
import re
import shlex
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

RESERVED = ("motion", "map", "pre", "dur")
DEFAULT_PRE = 0.5

_PREFIX_RE = re.compile(r"\s*mosh\s*:(.*)", re.IGNORECASE | re.DOTALL)


class MarkerError(ValueError):
    """A ``mosh:`` comment that cannot be understood."""


@dataclass(frozen=True)
class MoshMarker:
    time: float                     # comp seconds
    duration: float                 # the marker's own duration (0 = point)
    mode: str
    params: Dict[str, str] = field(default_factory=dict)
    motion: Optional[str] = None
    map: Optional[str] = None
    pre: float = DEFAULT_PRE
    dur: Optional[float] = None
    source: str = "comp"            # "comp" or the name of the marked layer


@dataclass(frozen=True)
class Span:
    marker: MoshMarker
    start: float
    end: float


def parse_comment(comment: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """``(mode, pairs)`` for a ``mosh:`` comment (``pairs`` includes reserved
    keys), ``None`` for any other comment. Raises :class:`MarkerError` for a
    ``mosh:`` comment with no mode, a token without ``=``, an empty key, a
    duplicate key or unbalanced quotes."""
    m = _PREFIX_RE.match(comment)
    if m is None:
        return None
    try:
        tokens = shlex.split(m.group(1))
    except ValueError as e:
        raise MarkerError(f"bad mosh comment {comment!r}: {e}") from e
    if not tokens:
        raise MarkerError(f"mosh comment has no mode: {comment!r}")
    mode = tokens[0]
    if "=" in mode:
        raise MarkerError(f"mosh comment has no mode before {mode!r}")
    pairs: Dict[str, str] = {}
    for token in tokens[1:]:
        key, sep, value = token.partition("=")
        if not sep:
            raise MarkerError(f"expected key=value, got {token!r}")
        if not key:
            raise MarkerError(f"empty key in {token!r}")
        if key in pairs:
            raise MarkerError(f"duplicate key {key!r}")
        pairs[key] = value
    return mode, pairs


def _seconds(key: str, text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise MarkerError(f"{key}={text!r} is not a number of seconds") from None
    if not math.isfinite(value) or value < 0:
        raise MarkerError(f"{key}={text!r} must be a finite number >= 0")
    return value


def to_marker(entry: Dict[str, Any], source: str = "comp") -> Optional[MoshMarker]:
    """Build a :class:`MoshMarker` from one ``markers.list`` entry
    (``{"time", "duration", "comment", ...}``); ``None`` if it is not a mosh
    marker. ``pre``/``dur`` must parse as non-negative floats (else
    :class:`MarkerError`)."""
    comment = entry.get("comment")
    if not isinstance(comment, str):
        return None
    parsed = parse_comment(comment)
    if parsed is None:
        return None
    mode, pairs = parsed
    params = {k: v for k, v in pairs.items() if k not in RESERVED}
    pre = _seconds("pre", pairs["pre"]) if "pre" in pairs else DEFAULT_PRE
    dur = _seconds("dur", pairs["dur"]) if "dur" in pairs else None
    return MoshMarker(
        time=float(entry["time"]), duration=float(entry.get("duration") or 0.0),
        mode=mode, params=params, motion=pairs.get("motion") or None,
        map=pairs.get("map") or None, pre=pre, dur=dur, source=source)


def resolve_spans(markers: Sequence[MoshMarker], comp_duration: float,
                  default: float = 2.0) -> List[Span]:
    """Spans for ``markers`` sorted by time (stable for equal times), per the
    module docstring. "Next mosh marker" means the first marker strictly later
    in time, so markers sharing a time share the same end. A span with no part
    after its marker (its clamped end is not past the marker time) is dropped,
    even when its lead-in is not empty."""
    ordered = sorted(markers, key=lambda m: m.time)
    spans: List[Span] = []
    for i, marker in enumerate(ordered):
        t = marker.time
        if marker.dur is not None:
            length = marker.dur
        elif marker.duration > 0:
            length = marker.duration
        else:
            later = next((m.time for m in ordered[i + 1:] if m.time > t), None)
            length = default if later is None else later - t
        start = min(max(0.0, t - marker.pre), comp_duration)
        end = min(max(0.0, t + length), comp_duration)
        if end > min(max(0.0, t), comp_duration):
            spans.append(Span(marker, start, end))
    return spans
