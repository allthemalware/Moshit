//! Moshit `rgb_iterative_shift`: the classic channel-shifting glitch.
//!
//! Every iteration picks a random source colour channel and a random target
//! channel, then copies the source channel, displaced by a random horizontal
//! and/or vertical offset that wraps around the edges, into the target channel.
//! Layering several copies tears the red, green and blue planes apart into
//! drifting ghost registrations. The offsets come from a seeded generator, so a
//! given seed always gives the same glitch; with `animate` the seed also follows
//! the layer time and the glitch re-rolls on every frame. Colour channels are
//! moved as stored (premultiplied) and alpha is left alone.

use ec_sdk::rng::Rng;
use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct RgbIterativeShift;

impl Effect for RgbIterativeShift {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.moshit.rgb-iterative-shift",
  "name": "Moshit RGB Iterative Shift",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Channel-shifting glitch: copy random RGB channels to random channels at random wrapped offsets.",
  "params": [
    {"id": "iterations", "name": "Iterations", "type": "slider", "default": 5,
     "min": 1, "max": 64, "decimals": 0},
    {"id": "shift_horizontal", "name": "Shift horizontally", "type": "checkbox",
     "default": true},
    {"id": "shift_vertical", "name": "Shift vertically", "type": "checkbox",
     "default": false},
    {"id": "recursive", "name": "Recursive", "type": "checkbox", "default": false},
    {"id": "seed", "name": "Seed", "type": "slider", "default": 1,
     "min": 0, "max": 99999, "decimals": 0},
    {"id": "animate", "name": "Animate", "type": "checkbox", "default": false}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let iterations = params.int(0).clamp(1, 64) as usize;
        let horizontal = params.bool(1);
        let vertical = params.bool(2);
        let recursive = params.bool(3);
        let mut seed = params.int(4).max(0) as u64;
        if params.bool(5) {
            seed = seed.wrapping_add(frame.time_seed());
        }
        let ops = plan(
            &mut Rng::new(seed),
            iterations,
            (frame.width, frame.height),
            (horizontal, vertical),
        );
        shift(frame, &ops, recursive);
        true
    }
}

/// One channel copy: `dst` channel at (x, y) takes the `src` channel from
/// (x + `dx`, y + `dy`), wrapped.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Op {
    pub src: usize,
    pub dst: usize,
    pub dx: usize,
    pub dy: usize,
}

/// Roll the operations for `iterations` passes over a `width` x `height`
/// buffer. Per pass the generator is drawn in a fixed order: source channel,
/// target channel, then the horizontal offset (only when `horizontal`) and the
/// vertical offset (only when `vertical`); a disabled direction stays at 0.
pub fn plan(
    rng: &mut Rng,
    iterations: usize,
    (width, height): (usize, usize),
    (horizontal, vertical): (bool, bool),
) -> Vec<Op> {
    (0..iterations)
        .map(|_| {
            let src = rng.below(3) as usize;
            let dst = rng.below(3) as usize;
            let dx = if horizontal {
                rng.below(width as u64)
            } else {
                0
            };
            let dy = if vertical {
                rng.below(height as u64)
            } else {
                0
            };
            Op {
                src,
                dst,
                dx: dx as usize,
                dy: dy as usize,
            }
        })
        .collect()
}

/// Apply `ops` in order to the colour channels of `frame`. Copies read from the
/// untouched input, or from the result so far when `recursive` is set.
pub fn shift(frame: &mut Frame, ops: &[Op], recursive: bool) {
    let (w, h) = (frame.width, frame.height);
    if w == 0 || h == 0 {
        return;
    }
    let mut src = frame.pixels.to_vec();
    for op in ops {
        for y in 0..h {
            let sy = (y + op.dy) % h;
            for x in 0..w {
                let sx = (x + op.dx) % w;
                frame.pixels[(y * w + x) * 4 + op.dst] = src[(sy * w + sx) * 4 + op.src];
            }
        }
        if recursive {
            src.copy_from_slice(frame.pixels);
        }
    }
}

export_effect!(abi1, RgbIterativeShift);

#[cfg(test)]
mod tests {
    use super::*;

    fn frame_of(px: &mut [f32], width: usize, height: usize) -> Frame<'_> {
        Frame {
            pixels: px,
            width,
            height,
            time: 0.0,
            scale: 1.0,
        }
    }

    /// An opaque `w` x `h` image whose channels are all distinct per pixel.
    fn image(w: usize, h: usize) -> Vec<f32> {
        let mut px = Vec::with_capacity(w * h * 4);
        for p in 0..w * h {
            let v = p as f32;
            px.extend_from_slice(&[v, v + 0.25, v + 0.5, 1.0]);
        }
        px
    }

    #[test]
    fn plan_is_repeatable_and_in_range() {
        let a = plan(&mut Rng::new(5), 40, (7, 3), (true, true));
        let b = plan(&mut Rng::new(5), 40, (7, 3), (true, true));
        assert_eq!(a, b);
        assert_ne!(a, plan(&mut Rng::new(6), 40, (7, 3), (true, true)));
        for op in &a {
            assert!(op.src < 3 && op.dst < 3 && op.dx < 7 && op.dy < 3);
        }
        assert!(a.iter().any(|op| op.dx > 0) && a.iter().any(|op| op.dy > 0));
    }

    #[test]
    fn plan_only_moves_along_enabled_axes() {
        let h = plan(&mut Rng::new(1), 30, (16, 16), (true, false));
        assert!(h.iter().all(|op| op.dy == 0) && h.iter().any(|op| op.dx > 0));
        let v = plan(&mut Rng::new(1), 30, (16, 16), (false, true));
        assert!(v.iter().all(|op| op.dx == 0) && v.iter().any(|op| op.dy > 0));
        let none = plan(&mut Rng::new(1), 30, (16, 16), (false, false));
        assert!(none.iter().all(|op| op.dx == 0 && op.dy == 0));
    }

    #[test]
    fn plan_draws_channels_then_offsets_in_order() {
        let mut rng = Rng::new(11);
        let expect = (
            rng.below(3) as usize,
            rng.below(3) as usize,
            rng.below(9) as usize,
            rng.below(4) as usize,
        );
        let op = plan(&mut Rng::new(11), 1, (9, 4), (true, true))[0];
        assert_eq!((op.src, op.dst, op.dx, op.dy), expect);
    }

    #[test]
    fn copy_wraps_and_touches_one_channel_only() {
        let mut px = image(4, 2);
        let src = px.clone();
        let op = Op {
            src: 0,
            dst: 2,
            dx: 3,
            dy: 1,
        };
        shift(&mut frame_of(&mut px, 4, 2), &[op], false);
        for y in 0..2 {
            for x in 0..4 {
                let i = (y * 4 + x) * 4;
                let s = (((y + 1) % 2) * 4 + (x + 3) % 4) * 4;
                assert_eq!(px[i + 2], src[s]);
                assert_eq!(&px[i..i + 2], &src[i..i + 2]);
                assert_eq!(px[i + 3], 1.0);
            }
        }
    }

    #[test]
    fn recursive_feeds_the_result_back() {
        let ops = [
            Op {
                src: 0,
                dst: 1,
                dx: 1,
                dy: 0,
            },
            Op {
                src: 1,
                dst: 2,
                dx: 1,
                dy: 0,
            },
        ];
        let src = image(5, 1);
        let mut plain = src.clone();
        shift(&mut frame_of(&mut plain, 5, 1), &ops, false);
        let mut chained = src.clone();
        shift(&mut frame_of(&mut chained, 5, 1), &ops, true);
        // Blue reads green of the original, or the red that green just took.
        assert_eq!(plain[2], src[4 + 1]);
        assert_eq!(chained[2], src[8]);
        assert_ne!(plain, chained);
    }

    #[test]
    fn identity_op_and_empty_plan_change_nothing() {
        let src = image(3, 3);
        let mut px = src.clone();
        let same = Op {
            src: 1,
            dst: 1,
            dx: 2,
            dy: 2,
        };
        shift(&mut frame_of(&mut px, 3, 3), &[], true);
        assert_eq!(px, src);
        let zero = Op {
            dx: 0,
            dy: 0,
            ..same
        };
        shift(&mut frame_of(&mut px, 3, 3), &[zero], true);
        assert_eq!(px, src);
    }

    #[test]
    fn animate_changes_the_pattern_with_time() {
        let run = |animate: f64, time: f64| {
            let mut px = image(16, 4);
            let mut f = frame_of(&mut px, 16, 4);
            f.time = time;
            let raw = [8.0, 1.0, 1.0, 0.0, 3.0, animate];
            let p = Params::new(&raw);
            assert!(RgbIterativeShift::render(&mut f, &p, &Neighbors::default()));
            px
        };
        assert_eq!(run(0.0, 0.0), run(0.0, 0.5));
        assert_eq!(run(1.0, 0.5), run(1.0, 0.5));
        assert_ne!(run(1.0, 0.0), run(1.0, 0.5));
    }
}
