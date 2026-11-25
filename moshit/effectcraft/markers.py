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
if > 0, else up to the next mosh marker (any source), else ``default``
seconds; clamped to ``[0, comp_duration]``. The span starts at
``max(0, t - pre)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

RESERVED = ("motion", "map", "pre", "dur")
DEFAULT_PRE = 0.5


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
    raise NotImplementedError


def to_marker(entry: Dict[str, Any], source: str = "comp") -> Optional[MoshMarker]:
    """Build a :class:`MoshMarker` from one ``markers.list`` entry
    (``{"time", "duration", "comment", ...}``); ``None`` if it is not a mosh
    marker. ``pre``/``dur`` must parse as non-negative floats (else
    :class:`MarkerError`)."""
    raise NotImplementedError


def resolve_spans(markers: Sequence[MoshMarker], comp_duration: float,
                  default: float = 2.0) -> List[Span]:
    """Spans for ``markers`` sorted by time (stable for equal times), per the
    module docstring. Spans of zero length are dropped."""
    raise NotImplementedError
