# Moshit plug-ins for EffectCraft

Moshit's pixel-domain effects, rebuilt as **EffectCraft effect plug-ins**:
small WebAssembly modules, written in Rust, that EffectCraft loads and runs in
its sandbox. They import nothing from the host, so they cannot touch files, the
network or the clock. Once installed they appear in EffectCraft's effect list
under the **Moshit** category and are applied like any other effect.

The pack has six ports of effects Moshit already has (RGB shift, pixelate, noise,
pixel sort, RGB recurse, RGB iterative shift) and one new effect, **Flow Mosh**,
that imitates the look of a datamosh from pixels alone. Real, codec-level
moshing — dropping keyframes, transferring motion — still happens in Moshit
itself; `moshit ec` connects the two (see **EffectCraft** in the
[top-level README](../README.md#effectcraft)).

## Requirements

- Rust, 1.82 or newer, with the `wasm32-unknown-unknown` target:
  `rustup target add wasm32-unknown-unknown`. On Arch without rustup:
  `sudo pacman -S rust rust-wasm`.
- EffectCraft, to use the plug-ins. The ABI notes in `ec-sdk` were measured
  against EffectCraft 0.25.
- `effectcraft-cli` (it ships with EffectCraft) — only for the tests.

## Build

```sh
cd effectcraft-plugin
cargo build --release --target wasm32-unknown-unknown --workspace
```

Each effect lands in `target/wasm32-unknown-unknown/release/` as one `.wasm`
file named after its crate under `effects/`: `rgb_shift.wasm`, `pixelate.wasm`,
`noise.wasm`, `pixel_sort.wasm`, `rgb_recurse.wasm`, `rgb_iterative_shift.wasm`
and `flow_mosh.wasm`. (`ec-sdk` is a library and produces no `.wasm`.)

## Install

In EffectCraft choose **Effect ▸ Install Effect Plug-in…** and pick a `.wasm`
file. The file is copied into EffectCraft's Plug-ins folder, which lives in its
settings folder, so the effect is there on every start. Repeat for each effect
you want.

To try a build without installing it, load it for the current session only:

```sh
effectcraft-cli exec effect.plugins.load '{"path": "target/wasm32-unknown-unknown/release/flow_mosh.wasm"}'
```

`{"folder": "target/wasm32-unknown-unknown/release"}` loads every `.wasm` in a
folder instead. A load lasts only as long as the process that made it, so in a
scripted render put `effect.plugins.load` first in the same
`effectcraft-cli run` as the steps that use the effect, as
`tests/ec_harness.py` does.

## The effects

| effect | id | ABI | what it does |
|--------|----|-----|--------------|
| Moshit RGB Shift           | `org.moshit.rgb-shift`           | 1 | pull red and blue apart (chromatic-aberration fringing) |
| Moshit Pixelate            | `org.moshit.pixelate`            | 1 | mosaic blocks |
| Moshit Noise               | `org.moshit.noise`               | 1 | animated grain, re-rolled every frame |
| Moshit Pixel Sort          | `org.moshit.pixel-sort`          | 1 | sort pixels inside brightness-banded spans of each row or column |
| Moshit RGB Recurse         | `org.moshit.rgb-recurse`         | 1 | recursive RGB channel shift and swap; compounding colour trails |
| Moshit RGB Iterative Shift | `org.moshit.rgb-iterative-shift` | 1 | copy random channels onto random channels at random wrapped offsets |
| Moshit Flow Mosh           | `org.moshit.flow-mosh`           | 2 | rebuild each frame from the previous one using its block motion |

The ABI is the plug-in interface version. An ABI 1 effect gets the current frame
only; an ABI 2 effect is also handed the previous and next input frame
(`flow_mosh` uses the previous one).

Parameters, as they appear in EffectCraft (all numeric controls are sliders):

| effect | parameter (id) | range | default |
|--------|----------------|-------|---------|
| RGB Shift | Shift px (`amount`) | 0 – 40 | 4 |
| Pixelate | Block px (`block`) | 2 – 64 | 8 |
| Noise | Amount (`amount`) | 0 – 100 | 20 |
| | Seed (`seed`) | 0 – 99999 | 0 |
| Pixel Sort | Axis (`axis`) | Horizontal, Vertical | Horizontal |
| | Sort by (`by`) | Brightness, Hue, Saturation | Brightness |
| | Threshold lo (`lo`) | 0 – 1 | 0.25 |
| | Threshold hi (`hi`) | 0 – 1 | 0.8 |
| | Order (`order`) | Ascending, Descending | Ascending |
| RGB Recurse | Iterations (`iterations`) | 1 – 64 | 4 |
| | Shift X px (`shift_x`) | -128 – 128 | 3 |
| | Shift Y px (`shift_y`) | -128 – 128 | 0 |
| | Channel swap (`swap`) | rgb, rbg, grb, gbr, brg, bgr | rgb |
| | Feedback (`decay`) | 0 – 1 | 0.6 |
| RGB Iterative Shift | Iterations (`iterations`) | 1 – 64 | 5 |
| | Shift horizontally (`shift_horizontal`) | checkbox | on |
| | Shift vertically (`shift_vertical`) | checkbox | off |
| | Recursive (`recursive`) | checkbox | off |
| | Seed (`seed`) | 0 – 99999 | 1 |
| | Animate (`animate`) | checkbox | off |
| Flow Mosh | Block px (`block`) | 4 – 64 | 16 |
| | Search px (`search`) | 0 – 32 | 8 |
| | Intensity (`intensity`) | 0 – 4 | 1 |
| | Residual (`residual`) | 0 – 1 | 0 |

A few notes on how they behave:

- **RGB Shift**: red moves right and down, blue left and up; the vertical shift
  is half the horizontal one. Edges smear.
- **Noise**: the grain depends on Seed and on the layer time, so a given frame
  always renders the same way but every frame differs.
- **Pixel Sort**: a pixel is in the band when its luma lies between the two
  thresholds (if Threshold hi is below Threshold lo they are swapped). Each
  unbroken run of in-band pixels is sorted by the chosen key; everything else
  stays put.
- **RGB Recurse**: each of the Iterations passes shifts red and blue in opposite
  directions (wrapping around the edges), reorders the channels as chosen by
  Channel swap and mixes the result over the previous pass by Feedback.
- **RGB Iterative Shift**: each iteration picks a source and a target channel
  and a random offset (wrapping around the edges). Recursive makes later
  iterations read the result of earlier ones. Animate re-rolls the glitch on
  every frame; otherwise Seed fixes it.
- **Flow Mosh**: the frame is cut into Block px squares. For each, it finds the
  offset into the previous frame (up to Search px in each direction) that looks
  most like it, then rebuilds the block from the *previous* frame's pixels at
  that offset. The difference between the real frame and that prediction — the
  residual — is thrown away, which is what a P-frame decoded against the wrong
  reference does. Intensity scales every block's offset; Residual mixes the real
  frame back in (1 gives the original frame). The first frame of footage has no
  previous frame and is left alone.

## Limitations

- **Pixels only.** A plug-in sees the decoded pixels of the frame being
  rendered (Flow Mosh also sees the previous input frame). It never sees the
  compressed video, nor its own earlier output: every frame is rendered on its
  own, deterministically. So these effects imitate a mosh over one frame step.
  Flow Mosh rebuilds each frame from the previous *input* frame, so the damage
  does not build up from frame to frame the way a real mosh does. For that,
  mosh in Moshit and bring the result back with `moshit ec`.
- **Flow Mosh is slow.** Block matching runs in interpreted WebAssembly. At the
  defaults it costs roughly 0.2–0.4 s per 1080p frame on ordinary footage, but
  several seconds on a frame with no matching content in the previous one (a
  hard cut), because every candidate offset has to be scored in full. Lower
  **Search px**, or preview at reduced resolution; the number of offsets tried
  grows with the square of Search px.
- **Previews at reduced resolution.** Pixel-distance parameters (shifts, block
  and search sizes) are scaled with the preview resolution. RGB Iterative Shift
  draws its offsets from the size of the frame, so a reduced preview shows a
  different glitch than the full render from the same seed.

## Writing a new effect

Effects are built on `ec-sdk`. An effect is a type that implements the `Effect`
trait — a JSON manifest and a `render` function — exported with
`export_effect!`. Make a crate under `effects/` (the workspace picks up
`effects/*`), compile it as a `cdylib`, and depend on `ec-sdk`:

```toml
[package]
name = "invert"
version.workspace = true
edition.workspace = true
license.workspace = true

[lib]
crate-type = ["cdylib", "rlib"]

[dependencies]
ec-sdk = { path = "../../ec-sdk" }
```

```rust
use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct Invert;

impl Effect for Invert {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.example.invert",
  "name": "Example Invert",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Example",
  "description": "Invert the colour channels.",
  "params": [
    {"id": "amount", "name": "Amount", "type": "slider", "default": 1,
     "min": 0, "max": 1, "decimals": 2}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let amount = params.f(0).clamp(0.0, 1.0) as f32;
        for px in frame.pixels.chunks_exact_mut(4) {
            let alpha = px[3];
            for c in &mut px[..3] {
                // pixels are premultiplied, so the inverse of c is alpha - c
                *c += (alpha - *c - *c) * amount;
            }
        }
        true
    }
}

export_effect!(abi1, Invert);
```

Things the SDK expects, taken from `ec-sdk/src/lib.rs`:

- `export_effect!(abi1, T)` exports the version 1 interface; `export_effect!(abi2,
  T)` the version 2 one, which also fills in `Neighbors` with the previous and
  next frame (`None` when the host did not supply a real one). The `api` field
  of the manifest must match.
- Pixels are premultiplied RGBA `f32`, row-major, display-referred (the 0–1
  encoded colour, not linear light), edited in place through `frame.pixels`.
  `render` returns `false` to leave the frame unchanged.
- Parameters arrive as a flat list of numbers in manifest order. Sliders,
  angles, checkboxes and popups take one value each (a checkbox is 0 or 1, a
  popup is the 0-based option index, which the host does not range-check), points
  take two, colours four. `Params` reads them by index: `f`, `int`, `bool`,
  `popup`.
- Rendering must be deterministic: no clocks, no host randomness. Seed any
  randomness from parameters and `frame.time_seed()`; `ec_sdk::rng` has a small
  seeded generator.
- Scale parameters given in pixels by `frame.scale`, which is below 1 in a
  reduced-resolution preview.

Build and load it as above. To have the test suite cover it, add it to the
`EFFECTS` table in `tests/test_plugins.py` and write a reference check next to
the existing ones.

## Tests

The Rust unit tests run on the host:

```sh
cd effectcraft-plugin
cargo test --workspace
```

The acceptance tests build every plug-in, load it into a headless EffectCraft,
render a few frames and compare the output with Python reference
implementations of the Moshit effects the plug-ins port. From the repository
root:

```sh
.venv/bin/python -m pytest -q effectcraft-plugin/tests
```

They need `effectcraft-cli`, `cargo` and the `wasm32-unknown-unknown` target on
the machine, and skip themselves if any is missing.
