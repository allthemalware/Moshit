"""Headless EffectCraft harness for the plug-in acceptance tests.

Each call to :func:`render` starts one ``effectcraft-cli run`` session that
loads a plug-in, imports a numbered PNG sequence as footage, applies the effect,
sets its parameters and renders every frame to PNG. Frames go in and come out
as nested lists of 8-bit ``(r, g, b)`` tuples, so the tests need no numpy.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "target" / "wasm32-unknown-unknown" / "release"

Pixel = Tuple[int, int, int]
Image = List[List[Pixel]]          # rows of pixels


def have_effectcraft() -> bool:
    return shutil.which("effectcraft-cli") is not None


def build() -> None:
    """Build every plug-in in the workspace for wasm32-unknown-unknown."""
    subprocess.run(["cargo", "build", "--release", "--target",
                    "wasm32-unknown-unknown", "--workspace"],
                   cwd=ROOT, check=True)


def wasm_path(crate: str) -> Path:
    return TARGET / f"{crate.replace('-', '_')}.wasm"


# --- PNG (stdlib only) ------------------------------------------------------

def write_png(path: Path, img: Image) -> None:
    h, w = len(img), len(img[0])
    raw = b"".join(b"\x00" + bytes(c for px in row for c in px) for row in img)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw))
                     + chunk(b"IEND", b""))


def read_png(path: Path) -> Image:
    d = path.read_bytes()
    assert d[:8] == b"\x89PNG\r\n\x1a\n", path
    i, idat = 8, b""
    w = h = ct = 0
    while i < len(d):
        n = struct.unpack(">I", d[i:i + 4])[0]
        tag = d[i + 4:i + 8]
        if tag == b"IHDR":
            w, h, bd, ct = struct.unpack(">IIBB", d[i + 8:i + 18])
            assert bd == 8, f"bit depth {bd}"
        elif tag == b"IDAT":
            idat += d[i + 8:i + 8 + n]
        i += 12 + n
    bpp = {2: 3, 6: 4}[ct]
    raw = zlib.decompress(idat)
    stride = w * bpp
    rows: List[bytearray] = []
    prev = bytearray(stride)
    p = 0
    for _ in range(h):
        f = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[x] = (line[x] + pr) & 255
        rows.append(line)
        prev = line
    return [[tuple(r[x * bpp:x * bpp + 3]) for x in range(w)] for r in rows]


# --- rendering --------------------------------------------------------------

def render(wasm: Path, effect_id: str, frames: Sequence[Image],
           params: Dict[str, object] | None = None, fps: int = 24,
           workdir: Path | None = None) -> List[Image]:
    """Apply ``effect_id`` from ``wasm`` to ``frames``; return the rendered frames.

    ``params`` maps parameter ids to values: sliders/angles as numbers,
    checkboxes as bools, popups as the 0-based option index (the host passes
    it through unchecked). Raises on any engine error.
    """
    tmp = Path(workdir or tempfile.mkdtemp(prefix="ec-harness-"))
    src, out = tmp / "src", tmp / "out"
    src.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    for i, img in enumerate(frames):
        write_png(src / f"in_{i:04d}.png", img)
    h, w = len(frames[0]), len(frames[0][0])
    steps = [
        ("effect.plugins.load", {"path": str(wasm)}),
        ("comp.new", {"name": "T", "width": w, "height": h, "frameRate": fps,
                      "duration": len(frames) / fps}),
        ("file.import", {"paths": [str(src / "in_0000.png")], "sequence": len(frames) > 1,
                         "frameRate": fps, "addToComp": True}),
        ("effect.apply", {"effect": effect_id}),
    ]
    for k, v in (params or {}).items():
        steps.append(("prop.set", {"path": f"effects/#1/{k}", "value": v}))
    steps += [
        ("renderQueue.add", {"comp": "T", "format": "png",
                             "output": str(out / "f_[####].png")}),
        ("renderQueue.render", {"wait": True}),
    ]
    cmds = tmp / "steps.json"
    cmds.write_text(json.dumps([{"command": c, "params": p} for c, p in steps]))
    env = dict(os.environ)
    proc = subprocess.run(["effectcraft-cli", "run", "--commands", str(cmds), "--json"],
                          capture_output=True, text=True, timeout=300, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"effectcraft-cli failed ({proc.returncode}):\n"
                           f"{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    res = json.loads(proc.stdout)
    load = res["result"][0]["result"] if isinstance(res, dict) else res[0]["result"]
    if load.get("errors"):
        raise RuntimeError(f"plug-in failed to load: {load['errors']}")
    files = sorted(out.glob("f_*.png"))[:len(frames)]
    if len(files) != len(frames):
        raise RuntimeError(f"expected {len(frames)} frames, got {len(files)}")
    return [read_png(f) for f in files]


def load_info(wasm: Path) -> Dict[str, object]:
    """Load ``wasm`` headlessly; return its ``effect.plugins.list`` entry."""
    proc = subprocess.run(["effectcraft-cli", "run",
                           "effect.plugins.load", json.dumps({"path": str(wasm)}),
                           "effect.plugins.list", "{}", "--json"],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(proc.stdout[-2000:] + proc.stderr[-2000:])
    res = json.loads(proc.stdout)
    res = res["result"] if isinstance(res, dict) else res
    load, listing = res[0]["result"], res[1]["result"]
    if load.get("errors"):
        raise RuntimeError(f"plug-in failed to load: {load['errors']}")
    (entry,) = [p for p in listing["plugins"] if p["source"] == str(wasm)]
    entry = dict(entry)
    entry["api"] = load["loaded"][0]["api"]
    return entry


def wasm_imports_and_exports(wasm: Path) -> Tuple[int, List[str]]:
    """(number of imports, export names) parsed straight from the module."""
    d = wasm.read_bytes()
    assert d[:4] == b"\0asm", wasm

    def leb(i: int) -> Tuple[int, int]:
        v = shift = 0
        while True:
            b = d[i]
            i += 1
            v |= (b & 0x7F) << shift
            shift += 7
            if b < 0x80:
                return v, i

    i, imports, exports = 8, 0, []
    while i < len(d):
        sid = d[i]
        size, j = leb(i + 1)
        end = j + size
        if sid == 2:
            imports, _ = leb(j)
        elif sid == 7:
            n, k = leb(j)
            for _ in range(n):
                ln, k = leb(k)
                exports.append(d[k:k + ln].decode())
                k += ln + 1          # name, kind byte
                _, k = leb(k)        # index
        i = end
    return imports, exports


# --- test images ------------------------------------------------------------

def scrambled(w: int = 48, h: int = 32, seed: int = 1) -> Image:
    """Deterministic pseudo-random pixels (an LCG), so rows are unsorted."""
    s = seed
    img = []
    for _ in range(h):
        row = []
        for _ in range(w):
            px = []
            for _ in range(3):
                s = (s * 1103515245 + 12345) & 0x7FFFFFFF
                px.append(s >> 23)
            row.append(tuple(px))
        img.append(row)
    return img


def flat(value: int = 128, w: int = 48, h: int = 32) -> Image:
    return [[(value,) * 3 for _ in range(w)] for _ in range(h)]


def gradient(w: int = 48, h: int = 32) -> Image:
    """Horizontal luma ramp with a vertical hue tint: every pixel differs."""
    return [[(min(255, x * 255 // (w - 1)),
              min(255, (x * 255 // (w - 1) + y * 4) % 256),
              min(255, y * 255 // (h - 1))) for x in range(w)] for y in range(h)]


def moving_square(n: int = 6, w: int = 64, h: int = 48, size: int = 16,
                  step: int = 4) -> List[Image]:
    """``n`` frames of a white square moving right by ``step`` px over a dark
    textured background (texture gives block matching something to lock on)."""
    frames = []
    for i in range(n):
        x0 = 8 + i * step
        img = [[((x * 7 + y * 13) % 40 + 20,) * 3 for x in range(w)] for y in range(h)]
        for y in range(16, 16 + size):
            for x in range(x0, min(w, x0 + size)):
                img[y][x] = (240, 240, 240)
        frames.append(img)
    return frames
