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

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

Step = Tuple[str, Dict[str, Any]]

_STEP_RE = re.compile(r"\(step (\d+)\)")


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
        if (project is None) == (bridge_port is None):
            raise ValueError("give exactly one of project / bridge_port")
        self._project = Path(project) if project is not None else None
        self._bridge_port = bridge_port
        self._cli = cli
        self._timeout = timeout

    @property
    def project(self) -> Optional[Path]:
        return self._project

    @property
    def bridge_port(self) -> Optional[int]:
        return self._bridge_port

    def argv(self, commands_file: Path, *, save: bool) -> List[str]:
        """The CLI argument vector for one run (see module docstring).
        ``--save`` is added only for project sessions with ``save=True``."""
        args = [self._cli, "run", "--commands", str(commands_file), "--json"]
        if self._project is not None:
            args += ["--project", str(self._project)]
            if save:
                args.append("--save")
        else:
            args += ["--bridge", str(self._bridge_port)]
        return args

    def run(self, steps: Sequence[Step], *, save: bool = False) -> List[Any]:
        """Run ``steps`` in one CLI invocation; return each step's ``result``
        in order. Raises :class:`EffectCraftError` on a non-zero exit, an
        ``{"error": ...}`` reply, unparseable output or a timeout. An empty
        ``steps`` returns ``[]`` without running anything."""
        if not steps:
            return []
        payload = [{"command": command, "params": dict(params or {})}
                   for command, params in steps]
        fd, name = tempfile.mkstemp(prefix="ec-steps-", suffix=".json")
        commands_file = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            try:
                proc = subprocess.run(
                    self.argv(commands_file, save=save), stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    universal_newlines=True, timeout=self._timeout)
            except subprocess.TimeoutExpired:
                raise EffectCraftError(
                    f"{self._cli} run timed out after {self._timeout:g}s") from None
            except OSError as e:
                raise EffectCraftError(f"cannot run {self._cli}: {e}") from e
        finally:
            try:
                commands_file.unlink()
            except OSError:
                pass
        return self._parse(proc, steps)

    def _parse(self, proc: "subprocess.CompletedProcess[str]",
               steps: Sequence[Step]) -> List[Any]:
        stdout = (proc.stdout or "").strip()
        try:
            reply = json.loads(stdout)
        except ValueError:
            reply = None
        if isinstance(reply, dict) and "error" in reply:
            self._fail(str(reply["error"]), steps)
        if proc.returncode != 0:
            text = (proc.stderr or "").strip() or stdout \
                or f"{self._cli} exited with status {proc.returncode}"
            self._fail(text, steps)
        if isinstance(reply, dict):
            reply = reply.get("result")
        if (not isinstance(reply, list) or len(reply) != len(steps)
                or not all(isinstance(r, dict) and "result" in r for r in reply)):
            raise EffectCraftError(
                f"unexpected output from {self._cli}: {stdout[:200]!r}")
        return [r["result"] for r in reply]

    @staticmethod
    def _fail(message: str, steps: Sequence[Step]) -> None:
        step = command = None
        m = _STEP_RE.search(message)
        if m:
            step = int(m.group(1))
            if 1 <= step <= len(steps):
                command = steps[step - 1][0]
        raise EffectCraftError(message, step=step, command=command)

    def call(self, command: str, params: Optional[Dict[str, Any]] = None, *,
             save: bool = False) -> Any:
        """Run one command; return its result."""
        return self.run([(command, params or {})], save=save)[0]
