"""Acceptance tests: every effect is built to wasm, loaded into a headless
EffectCraft and rendered; outputs are checked against Python references of
the Moshit behaviour each plug-in ports.

Run from the repo root: ``.venv/bin/python -m pytest -q effectcraft-plugin/tests``.
Tests for an effect whose crate does not exist yet are skipped.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ec_harness as h  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

# crate -> (effect id, ABI, parameter ids in manifest order)
EFFECTS = {
    "rgb_shift": ("org.moshit.rgb-shift", 1, ["amount"]),
    "pixelate": ("org.moshit.pixelate", 1, ["block"]),
    "noise": ("org.moshit.noise", 1, ["amount", "seed"]),
    "pixel_sort": ("org.moshit.pixel-sort", 1, ["axis", "by", "lo", "hi", "order"]),
    "rgb_recurse": ("org.moshit.rgb-recurse", 1,
                    ["iterations", "shift_x", "shift_y", "swap", "decay"]),
    "rgb_iterative_shift": ("org.moshit.rgb-iterative-shift", 1,
                            ["iterations", "shift_horizontal", "shift_vertical",
                             "recursive", "seed", "animate"]),
    "flow_mosh": ("org.moshit.flow-mosh", 2,
                  ["block", "search", "intensity", "residual"]),
}


def _have_wasm_target() -> bool:
    try:
        out = subprocess.run(["rustc", "--print", "sysroot"], capture_output=True,
                             text=True, check=True).stdout.strip()
    except Exception:
        return False
    return (Path(out) / "lib" / "rustlib" / "wasm32-unknown-unknown").is_dir()


pytestmark = pytest.mark.skipif(
    not (h.have_effectcraft() and shutil.which("cargo") and _have_wasm_target()),
    reason="needs effectcraft-cli, cargo and the wasm32-unknown-unknown target")


@pytest.fixture(scope="session")
def built():
    h.build()
    return True


def need(crate: str) -> Path:
    if not (ROOT / "effects" / crate / "Cargo.toml").exists():
        pytest.skip(f"effects/{crate} not written yet")
    return h.wasm_path(crate)


def run(crate, frames, params=None):
    return h.render(h.wasm_path(crate), EFFECTS[crate][0], frames, params)


def close(a, b, tol=2):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def assert_img_close(out, ref, tol=2):
    bad = [(x, y, out[y][x], ref[y][x]) for y in range(len(ref))
           for x in range(len(ref[0])) if not close(out[y][x], ref[y][x], tol)]
    assert not bad, f"{len(bad)} pixels off, first: {bad[:4]}"


# --- every effect -----------------------------------------------------------

@pytest.mark.parametrize("crate", sorted(EFFECTS))
def test_manifest_abi_and_sandbox(built, crate):
    wasm = need(crate)
    eid, api, pids = EFFECTS[crate]
    imports, exports = h.wasm_imports_and_exports(wasm)
    assert imports == 0, "plug-ins may not import anything"
    assert {"memory", "ec_api_version", "ec_manifest_ptr", "ec_manifest_len",
            "ec_alloc"} <= set(exports)
    assert ("ec_render2" if api == 2 else "ec_render") in exports
    info = h.load_info(wasm)
    assert info["id"] == eid
    assert info["api"] == api
    assert info["category"] == "Moshit"
    assert info["name"].startswith("Moshit ")
    assert info["params"] == pids
    assert info["error"] is None


@pytest.mark.parametrize("crate", sorted(EFFECTS))
def test_deterministic(built, crate):
    need(crate)
    frames = h.moving_square(3)
    assert run(crate, frames) == run(crate, frames)


# --- rgb_shift ----------------------------------------------------------------

def test_rgb_shift(built):
    need("rgb_shift")
    g = h.gradient()
    H, W = len(g), len(g[0])
    out = run("rgb_shift", [g], {"amount": 2})[0]
    cl = lambda v, n: max(0, min(n - 1, v))  # noqa: E731
    ref = [[(g[cl(y - 1, H)][cl(x - 2, W)][0], g[y][x][1], g[cl(y + 1, H)][cl(x + 2, W)][2])
            for x in range(W)] for y in range(H)]
    assert_img_close(out, ref, 1)
    assert_img_close(run("rgb_shift", [g], {"amount": 0})[0], g, 1)


# --- pixelate -----------------------------------------------------------------

def test_pixelate_cells_are_cell_means(built):
    need("pixelate")
    g = h.scrambled(48, 32)
    for b in (8, 5):
        out = run("pixelate", [g], {"block": b})[0]
        for cy in range(0, 32, b):
            for cx in range(0, 48, b):
                cell = [(x, y) for y in range(cy, min(32, cy + b))
                        for x in range(cx, min(48, cx + b))]
                mean = [sum(g[y][x][c] for x, y in cell) / len(cell) for c in range(3)]
                for x, y in cell:
                    assert close(out[y][x], mean, 2), (b, x, y, out[y][x], mean)


# --- noise --------------------------------------------------------------------

def test_noise_amount_zero_is_identity(built):
    need("noise")
    g = h.gradient()
    assert_img_close(run("noise", [g], {"amount": 0})[0], g, 1)


def test_noise_strength_and_temporal(built):
    need("noise")
    frames = [h.flat(128)] * 3
    outs = run("noise", frames, {"amount": 60})
    for o in outs:
        diffs = [abs(px[c] - 128) for row in o for px in row for c in range(3)]
        mean = sum(diffs) / len(diffs)
        # uniform in +-amount/200 of full scale: +-76.5 levels, mean |d| ~ 38
        assert 28 < mean < 48, mean
        assert max(diffs) <= 78
    assert outs[0] != outs[1] != outs[2], "grain must re-roll every frame"
    other = run("noise", frames, {"amount": 60, "seed": 7})
    assert other[0] != outs[0], "seed must change the grain"


# --- pixel_sort -----------------------------------------------------------------

def _luma(px):
    return (0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]) / 255.0


def _check_sorted(src, out, lo, hi, descending, vertical):
    if vertical:
        src = [list(c) for c in zip(*src)]
        out = [list(c) for c in zip(*out)]
    for s_line, o_line in zip(src, out):
        band = [lo - 1e-6 <= _luma(p) <= hi + 1e-6 for p in s_line]
        x = 0
        while x < len(s_line):
            if not band[x]:
                assert close(o_line[x], s_line[x], 1), "out-of-band pixel moved"
                x += 1
                continue
            e = x
            while e < len(s_line) and band[e]:
                e += 1
            span_in = sorted(s_line[x:e])
            span_out = o_line[x:e]
            assert all(close(a, b, 1) for a, b in zip(sorted(span_out), span_in)), \
                "a span must keep its pixels"
            keys = [_luma(p) for p in span_out]
            pairs = list(zip(keys, keys[1:]))
            if descending:
                assert all(a >= b - 2e-3 for a, b in pairs), keys
            else:
                assert all(a <= b + 2e-3 for a, b in pairs), keys
            x = e


@pytest.mark.parametrize("axis,order", [(0, 0), (1, 0), (0, 1)])
def test_pixel_sort_spans(built, axis, order):
    need("pixel_sort")
    g = h.scrambled(40, 24, seed=3)
    out = run("pixel_sort", [g], {"axis": axis, "order": order, "lo": 0.25, "hi": 0.8})[0]
    _check_sorted(g, out, 0.25, 0.8, bool(order), bool(axis))
    assert out != g


def test_pixel_sort_by_hue_changes_order(built):
    need("pixel_sort")
    g = h.scrambled(40, 24, seed=5)
    by_luma = run("pixel_sort", [g], {"lo": 0.0, "hi": 1.0})[0]
    by_hue = run("pixel_sort", [g], {"by": 1, "lo": 0.0, "hi": 1.0})[0]
    assert by_luma != by_hue


# --- rgb_recurse --------------------------------------------------------------

PERMS = [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)]


def _recurse_ref(img, iterations, shift_x, shift_y, swap, decay):
    sx, sy = shift_x, shift_y
    H, W = len(img), len(img[0])
    cur = [[[float(c) for c in px] for px in row] for row in img]
    perm = PERMS[swap]
    for _ in range(iterations):
        nxt = []
        for y in range(H):
            row = []
            for x in range(W):
                r = cur[(y - sy) % H][(x - sx) % W][0]       # np.roll(+)
                g = cur[y][x][1]
                b = cur[(y + sy) % H][(x + sx) % W][2]       # np.roll(-)
                sh = (r, g, b)
                sh = [sh[perm[0]], sh[perm[1]], sh[perm[2]]]
                row.append([cur[y][x][c] * (1 - decay) + sh[c] * decay for c in range(3)])
            nxt.append(row)
        cur = nxt
    return [[tuple(int(min(255, max(0, v))) for v in px) for px in row] for row in cur]


@pytest.mark.parametrize("prm", [
    dict(iterations=4, shift_x=3, shift_y=0, swap=0, decay=0.6),
    dict(iterations=6, shift_x=-2, shift_y=2, swap=3, decay=0.8),
])
def test_rgb_recurse_matches_reference(built, prm):
    need("rgb_recurse")
    g = h.gradient(32, 24)
    out = run("rgb_recurse", [g], prm)[0]
    assert_img_close(out, _recurse_ref(g, **prm), 2)


# --- rgb_iterative_shift ------------------------------------------------------

M64 = (1 << 64) - 1


def _mix(z):
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M64
    return z ^ (z >> 31)


class _Rng:  # mirror of ec_sdk::rng::Rng
    def __init__(self, seed):
        self.s = (seed ^ 0x9E3779B97F4A7C15) & M64

    def next_u64(self):
        self.s = (self.s + 0x9E3779B97F4A7C15) & M64
        return _mix(self.s)

    def below(self, n):
        return 0 if n == 0 else self.next_u64() % n


def _shift_ref(img, iterations, horiz, vert, recursive, seed):
    H, W = len(img), len(img[0])
    rng = _Rng(seed)
    ops = []
    for _ in range(iterations):
        sc, tc = rng.below(3), rng.below(3)
        hs = rng.below(W) if horiz else 0
        vs = rng.below(H) if vert else 0
        ops.append((sc, tc, vs, hs))
    src = [list(map(list, row)) for row in img]
    tgt = [list(map(list, row)) for row in img]
    for sc, tc, vs, hs in ops:
        for y in range(H):
            for x in range(W):
                tgt[y][x][tc] = src[(y + vs) % H][(x + hs) % W][sc]
        if recursive:
            src = [list(map(list, row)) for row in tgt]
    return [[tuple(px) for px in row] for row in tgt]


@pytest.mark.parametrize("prm", [
    dict(iterations=5, horiz=True, vert=False, recursive=False, seed=1),
    dict(iterations=9, horiz=True, vert=True, recursive=True, seed=42),
])
def test_rgb_iterative_shift_matches_reference(built, prm):
    need("rgb_iterative_shift")
    g = h.scrambled(32, 24, seed=9)
    out = run("rgb_iterative_shift", [g], {
        "iterations": prm["iterations"], "shift_horizontal": prm["horiz"],
        "shift_vertical": prm["vert"], "recursive": prm["recursive"],
        "seed": prm["seed"]})[0]
    assert_img_close(out, _shift_ref(g, **prm), 1)


def test_rgb_iterative_shift_animate(built):
    need("rgb_iterative_shift")
    frames = [h.scrambled(32, 24, seed=9)] * 3
    fixed = run("rgb_iterative_shift", frames)
    assert fixed[0] == fixed[1] == fixed[2]
    anim = run("rgb_iterative_shift", frames, {"animate": True})
    assert not (anim[0] == anim[1] == anim[2])
    # animated frame i uses seed + round(time_i * 1000), time_i = i / 24
    for i in range(3):
        t_ms = int(math.floor(i / 24 * 1000 + 0.5))
        ref = _shift_ref(frames[i], 5, True, False, False, 1 + t_ms)
        assert_img_close(anim[i], ref, 1)


# --- flow_mosh ----------------------------------------------------------------

def _q(px):
    return (299 * px[0] + 587 * px[1] + 114 * px[2] + 500) // 1000


def _rnd(v):
    return int(math.copysign(math.floor(abs(v) + 0.5), v))


def _flow_ref(prev, cur, block, search, intensity, residual):
    H, W = len(cur), len(cur[0])
    cl = lambda v, n: max(0, min(n - 1, v))  # noqa: E731
    qp = [[_q(p) for p in row] for row in prev]
    qc = [[_q(p) for p in row] for row in cur]
    cands = sorted(((dx, dy) for dy in range(-search, search + 1)
                    for dx in range(-search, search + 1)),
                   key=lambda d: (abs(d[0]) + abs(d[1]), d[1], d[0]))
    out = [[None] * W for _ in range(H)]
    for by in range(0, H, block):
        for bx in range(0, W, block):
            pix = [(x, y) for y in range(by, min(H, by + block))
                   for x in range(bx, min(W, bx + block))]
            best, bd = None, (0, 0)
            for dx, dy in cands:
                sad = sum(abs(qc[y][x] - qp[cl(y + dy, H)][cl(x + dx, W)]) for x, y in pix)
                if best is None or sad < best:
                    best, bd = sad, (dx, dy)
            ox, oy = _rnd(bd[0] * intensity), _rnd(bd[1] * intensity)
            for x, y in pix:
                p = prev[cl(y + oy, H)][cl(x + ox, W)]
                c = cur[y][x]
                out[y][x] = tuple(p[k] + (c[k] - p[k]) * residual for k in range(3))
    return out


@pytest.mark.parametrize("intensity", [1.0, 2.0])
def test_flow_mosh_matches_reference(built, intensity):
    need("flow_mosh")
    frames = h.moving_square(4)
    prm = {"block": 16, "search": 6, "intensity": intensity, "residual": 0.0}
    outs = run("flow_mosh", frames, prm)
    assert_img_close(outs[0], frames[0], 1)       # first frame: prev is a copy
    for i in (1, 2, 3):
        ref = _flow_ref(frames[i - 1], frames[i], 16, 6, intensity, 0.0)
        assert_img_close(outs[i], ref, 2)


def test_flow_mosh_residual_one_is_identity(built):
    need("flow_mosh")
    frames = h.moving_square(3)
    outs = run("flow_mosh", frames, {"residual": 1.0})
    for o, f in zip(outs, frames):
        assert_img_close(o, f, 1)


def test_flow_mosh_intensity_changes_result(built):
    need("flow_mosh")
    frames = h.moving_square(3)
    a = run("flow_mosh", frames, {"intensity": 1.0})
    b = run("flow_mosh", frames, {"intensity": 3.0})
    assert a[2] != b[2]
