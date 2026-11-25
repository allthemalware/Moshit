"""Run EffectCraft engine commands via ``effectcraft-cli run``.

One :class:`Session` targets either a saved project file (headless; changes
are saved back with ``--save``) or the running EffectCraft app over its control
port (``effectcraft --control PORT``; the CLI's ``--bridge PORT``).

The CLI is invoked as::

    <cli> run --commands <steps.json> --json --project <file> [--save]
    <cli> run --commands <steps.json> --json --bridge <port>

``steps.json`` is a JSON array of ``{"command": id, "params": {...}}``. On
success stdout is JSON: either ``{"result": [{"command", "result"}, ...],
"saved": path}`` or a bare list of ``{"command", "result"}``. On failure the
exit code is non-zero and stdout/stderr carry ``{"error": "..."}`` /
``effectcraft-cli run: ...``; the message names the failing step as
``(step N)`` (1-based) when it can.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

Step = Tuple[str, Dict[str, Any]]


class EffectCraftError(RuntimeError):
    """An engine command (or the CLI itself) failed.

    ``step`` is the 1-based index of the failing step when known, else None;
    ``command`` is that step's command id when known."""

    def __init__(self, message: str, *, step: Optional[int] = None,
                 command: Optional[str] = None):
        super().__init__(message)
        self.step = step
        self.command = command


class Session:
    """Exactly one of ``project`` / ``bridge_port`` must be given (else
    ``ValueError``)."""

    def __init__(self, *, project: Union[str, Path, None] = None,
                 bridge_port: Optional[int] = None,
                 cli: str = "effectcraft-cli", timeout: float = 900.0):
        raise NotImplementedError

    @property
    def project(self) -> Optional[Path]:
        raise NotImplementedError

    @property
    def bridge_port(self) -> Optional[int]:
        raise NotImplementedError

    def argv(self, commands_file: Path, *, save: bool) -> List[str]:
        """The CLI argument vector for one run (see module docstring).
        ``--save`` is added only for project sessions with ``save=True``."""
        raise NotImplementedError

    def run(self, steps: Sequence[Step], *, save: bool = False) -> List[Any]:
        """Run ``steps`` in one CLI invocation; return each step's ``result``
        in order. Raises :class:`EffectCraftError` on a non-zero exit, an
        ``{"error": ...}`` reply, unparseable output or a timeout. An empty
        ``steps`` returns ``[]`` without running anything."""
        raise NotImplementedError

    def call(self, command: str, params: Optional[Dict[str, Any]] = None, *,
             save: bool = False) -> Any:
        """Run one command; return its result."""
        raise NotImplementedError
