//! Moshit `rgb_recurse`: recursive RGB channel shift and swap.
//!
//! Each pass pulls red and blue apart in opposite directions (the image wraps
//! around its edges), permutes the channels and cross-fades the result over the
//! previous pass. Feeding the output back in `iterations` times compounds the
//! fringing into deep colour trails. Alpha is left alone and the colour
//! channels are processed as stored (premultiplied).

use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct RgbRecurse;

/// The six channel orders offered by the `swap` popup.
pub const PERMS: [[usize; 3]; 6] = [
    [0, 1, 2],
    [0, 2, 1],
    [1, 0, 2],
    [1, 2, 0],
    [2, 0, 1],
    [2, 1, 0],
];

impl Effect for RgbRecurse {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.moshit.rgb-recurse",
  "name": "Moshit RGB Recurse",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Recursive RGB channel shift + swap (compounding colour trails).",
  "params": [
    {"id": "iterations", "name": "Iterations", "type": "slider", "default": 4,
     "min": 1, "max": 64, "decimals": 0},
    {"id": "shift_x", "name": "Shift X px", "type": "slider", "default": 3,
     "min": -128, "max": 128, "decimals": 0},
    {"id": "shift_y", "name": "Shift Y px", "type": "slider", "default": 0,
     "min": -128, "max": 128, "decimals": 0},
    {"id": "swap", "name": "Channel swap", "type": "popup",
     "options": ["rgb", "rbg", "grb", "gbr", "brg", "bgr"], "default": 0},
    {"id": "decay", "name": "Feedback", "type": "slider", "default": 0.6,
     "min": 0, "max": 1, "decimals": 2}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let iterations = params.int(0).clamp(1, 64) as usize;
        let sx = (params.int(1) as f64 * frame.scale).round() as i64;
        let sy = (params.int(2) as f64 * frame.scale).round() as i64;
        let perm = PERMS[params.popup(3, PERMS.len())];
        let decay = params.f(4).clamp(0.0, 1.0) as f32;
        recurse(frame, iterations, (sx, sy), perm, decay);
        true
    }
}

/// Run `iterations` passes of shift, swap and cross-fade over the colour
/// channels of `frame`.
///
/// One pass reads, for the pixel at (x, y), red from (x - sx, y - sy), green
/// from (x, y) and blue from (x + sx, y + sy), all wrapped; `perm` then picks
/// which of those three goes into which channel, and the result is mixed over
/// the previous pass with weight `decay`.
pub fn recurse(
    frame: &mut Frame,
    iterations: usize,
    (sx, sy): (i64, i64),
    perm: [usize; 3],
    decay: f32,
) {
    let (w, h) = (frame.width, frame.height);
    if w == 0 || h == 0 {
        return;
    }
    let wrap = |v: i64, n: usize| v.rem_euclid(n as i64) as usize;
    // Source column / row of the red and blue samples for every output one.
    let red_x: Vec<usize> = (0..w).map(|x| wrap(x as i64 - sx, w)).collect();
    let blue_x: Vec<usize> = (0..w).map(|x| wrap(x as i64 + sx, w)).collect();
    let red_y: Vec<usize> = (0..h).map(|y| wrap(y as i64 - sy, h)).collect();
    let blue_y: Vec<usize> = (0..h).map(|y| wrap(y as i64 + sy, h)).collect();

    let mut cur = vec![0.0f32; w * h * 3];
    for p in 0..w * h {
        cur[p * 3..p * 3 + 3].copy_from_slice(&frame.pixels[p * 4..p * 4 + 3]);
    }
    let mut next = cur.clone();
    let keep = 1.0 - decay;
    for _ in 0..iterations {
        for y in 0..h {
            for x in 0..w {
                let shifted = [
                    cur[(red_y[y] * w + red_x[x]) * 3],
                    cur[(y * w + x) * 3 + 1],
                    cur[(blue_y[y] * w + blue_x[x]) * 3 + 2],
                ];
                let i = (y * w + x) * 3;
                for c in 0..3 {
                    next[i + c] = cur[i + c] * keep + shifted[perm[c]] * decay;
                }
            }
        }
        std::mem::swap(&mut cur, &mut next);
    }
    for p in 0..w * h {
        for c in 0..3 {
            frame.pixels[p * 4 + c] = cur[p * 3 + c].clamp(0.0, 1.0);
        }
    }
}

export_effect!(abi1, RgbRecurse);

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

    /// An opaque `w` x `h` image whose pixel (x, y) is `f(x, y)`.
    fn image(w: usize, h: usize, f: impl Fn(usize, usize) -> [f32; 3]) -> Vec<f32> {
        let mut px = Vec::with_capacity(w * h * 4);
        for y in 0..h {
            for x in 0..w {
                let c = f(x, y);
                px.extend_from_slice(&[c[0], c[1], c[2], 1.0]);
            }
        }
        px
    }

    /// 5x1: a single white pixel at x=2 on black.
    fn dot() -> Vec<f32> {
        image(5, 1, |x, _| if x == 2 { [1.0; 3] } else { [0.0; 3] })
    }

    #[test]
    fn red_moves_right_and_blue_left_with_wraparound() {
        let mut px = dot();
        recurse(&mut frame_of(&mut px, 5, 1), 1, (1, 0), PERMS[0], 1.0);
        let f = frame_of(&mut px, 5, 1);
        assert_eq!(f.get(3, 0)[0], 1.0);
        assert_eq!(f.get(1, 0)[2], 1.0);
        assert_eq!(f.get(2, 0)[1], 1.0);
        assert_eq!(f.get(2, 0)[0], 0.0);
        assert_eq!(f.get(2, 0)[2], 0.0);

        // The dot at the right edge wraps round to the left edge.
        let mut px = image(5, 1, |x, _| if x == 4 { [1.0; 3] } else { [0.0; 3] });
        recurse(&mut frame_of(&mut px, 5, 1), 1, (1, 0), PERMS[0], 1.0);
        let f = frame_of(&mut px, 5, 1);
        assert_eq!(f.get(0, 0)[0], 1.0);
        assert_eq!(f.get(3, 0)[2], 1.0);
    }

    #[test]
    fn vertical_shift_moves_red_down_and_blue_up() {
        let mut px = image(1, 5, |_, y| if y == 2 { [1.0; 3] } else { [0.0; 3] });
        recurse(&mut frame_of(&mut px, 1, 5), 1, (0, 1), PERMS[0], 1.0);
        let f = frame_of(&mut px, 1, 5);
        assert_eq!(f.get(0, 3)[0], 1.0);
        assert_eq!(f.get(0, 1)[2], 1.0);
        assert_eq!(f.get(0, 2)[1], 1.0);
    }

    #[test]
    fn zero_decay_is_identity() {
        let mut px = image(6, 4, |x, y| [x as f32 / 6.0, y as f32 / 4.0, 0.5]);
        let src = px.clone();
        recurse(&mut frame_of(&mut px, 6, 4), 8, (2, 1), PERMS[5], 0.0);
        assert_eq!(px, src);
    }

    #[test]
    fn swap_reorders_the_shifted_channels() {
        // Unshifted: only the permutation acts.
        let mut px = image(2, 2, |_, _| [0.1, 0.2, 0.3]);
        recurse(&mut frame_of(&mut px, 2, 2), 1, (0, 0), PERMS[3], 1.0); // gbr
        assert_eq!(&px[..3], &[0.2, 0.3, 0.1]);
        let mut px = image(2, 2, |_, _| [0.1, 0.2, 0.3]);
        recurse(&mut frame_of(&mut px, 2, 2), 1, (0, 0), PERMS[5], 1.0); // bgr
        assert_eq!(&px[..3], &[0.3, 0.2, 0.1]);
    }

    #[test]
    fn passes_compound_and_blend_by_decay() {
        let mut px = dot();
        recurse(&mut frame_of(&mut px, 5, 1), 2, (1, 0), PERMS[0], 0.5);
        let f = frame_of(&mut px, 5, 1);
        // Pass 1 leaves red 0.5 at x=2 and x=3, blue 0.5 at x=2 and x=1. Pass 2
        // keeps half of that and pulls the other half one pixel along.
        let red: Vec<f32> = (0..5).map(|x| f.get(x, 0)[0]).collect();
        let blue: Vec<f32> = (0..5).map(|x| f.get(x, 0)[2]).collect();
        assert_eq!(red, [0.0, 0.0, 0.25, 0.5, 0.25]);
        assert_eq!(blue, [0.25, 0.5, 0.25, 0.0, 0.0]);
        assert_eq!(f.get(2, 0)[1], 1.0);
    }

    #[test]
    fn alpha_is_untouched_and_output_is_clamped() {
        let mut px = vec![0.0f32; 4 * 4];
        for (i, a) in [1.0f32, 0.5, 0.25, 0.0].into_iter().enumerate() {
            px[i * 4..i * 4 + 4].copy_from_slice(&[a, a, a, a]);
        }
        let alpha: Vec<f32> = px.iter().skip(3).step_by(4).copied().collect();
        recurse(&mut frame_of(&mut px, 4, 1), 5, (1, 0), PERMS[4], 0.9);
        let after: Vec<f32> = px.iter().skip(3).step_by(4).copied().collect();
        assert_eq!(alpha, after);
        assert!(px.iter().all(|v| (0.0..=1.0).contains(v)));
    }

    #[test]
    fn a_shift_by_the_image_size_does_nothing() {
        let mut px = image(4, 3, |x, y| [x as f32 / 4.0, y as f32 / 3.0, 0.25]);
        let src = px.clone();
        recurse(&mut frame_of(&mut px, 4, 3), 3, (4, -3), PERMS[0], 0.7);
        for (a, b) in px.iter().zip(&src) {
            assert!((a - b).abs() < 1e-6);
        }
    }

    #[test]
    fn shifts_follow_the_preview_scale() {
        let mut px = dot();
        let mut f = frame_of(&mut px, 5, 1);
        f.scale = 0.5;
        let p = Params::new(&[1.0, 2.0, 0.0, 0.0, 1.0]);
        assert!(RgbRecurse::render(&mut f, &p, &Neighbors::default()));
        assert_eq!(f.get(3, 0)[0], 1.0); // 2 px at half scale is 1 px
    }
}
