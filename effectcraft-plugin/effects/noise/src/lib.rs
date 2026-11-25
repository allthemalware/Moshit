//! Moshit `noise`: animated grain / static.
//!
//! Port of FFmpeg's `noise=alls=N:allf=t`: uniform noise added to every colour
//! channel, re-rolled each frame. The grain comes from a hash of the seed
//! parameter, the layer time and the pixel position, so a given frame always
//! renders the same way.

use ec_sdk::{color, export_effect, rng, Effect, Frame, Neighbors, Params};

pub struct Noise;

impl Effect for Noise {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.moshit.noise",
  "name": "Moshit Noise",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Add animated grain / static.",
  "params": [
    {"id": "amount", "name": "Amount", "type": "slider", "default": 20,
     "min": 0, "max": 100, "decimals": 0},
    {"id": "seed", "name": "Seed", "type": "slider", "default": 0,
     "min": 0, "max": 99999, "decimals": 0}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let amount = params.f(0).clamp(0.0, 100.0) as f32;
        let seed = params.int(1).max(0) as u64;
        grain(frame, amount, seed);
        true
    }
}

/// Add uniform noise of total width `amount` percent of full scale to the
/// straight colour of every pixel; alpha is unchanged.
pub fn grain(frame: &mut Frame, amount: f32, seed: u64) {
    if amount <= 0.0 {
        return;
    }
    let strength = amount / 100.0;
    let t = frame.time_seed();
    for p in 0..frame.width * frame.height {
        let (x, y) = (p % frame.width, p / frame.width);
        let px = frame.get(x, y);
        let alpha = px[3];
        let mut rgb = color::unpremul(px);
        for (k, c) in rgb.iter_mut().enumerate() {
            let bits = rng::hash3(seed, t, p as u64 * 4 + k as u64) >> 40;
            let u = bits as f32 / (1u64 << 24) as f32;
            *c = (*c + (u - 0.5) * strength).clamp(0.0, 1.0);
        }
        frame.set(x, y, color::premul(rgb, alpha));
    }
}

export_effect!(abi1, Noise);

#[cfg(test)]
mod tests {
    use super::*;

    fn flat(n: usize, v: f32, a: f32) -> Vec<f32> {
        (0..n).flat_map(|_| [v * a, v * a, v * a, a]).collect()
    }

    fn frame_of(px: &mut [f32], n: usize, time: f64) -> Frame<'_> {
        Frame {
            pixels: px,
            width: n,
            height: 1,
            time,
            scale: 1.0,
        }
    }

    #[test]
    fn amount_zero_is_identity() {
        let mut px = flat(16, 0.4, 0.75);
        let src = px.clone();
        grain(&mut frame_of(&mut px, 16, 0.0), 0.0, 3);
        assert_eq!(px, src);
    }

    #[test]
    fn grain_is_bounded_and_keeps_alpha() {
        let n = 2048;
        let mut px = flat(n, 0.5, 0.5);
        grain(&mut frame_of(&mut px, n, 0.0), 60.0, 0);
        let mut changed = 0;
        for p in px.chunks(4) {
            assert_eq!(p[3], 0.5);
            for &c in &p[..3] {
                let straight = c / 0.5;
                assert!((straight - 0.5).abs() <= 0.3 + 1e-5, "{straight}");
                changed += usize::from((straight - 0.5).abs() > 1e-6);
            }
        }
        assert!(changed > n * 3 / 2, "grain should touch most channels");
    }

    #[test]
    fn grain_depends_on_time_and_seed_but_is_repeatable() {
        let render = |time: f64, seed: u64| {
            let mut px = flat(64, 0.5, 1.0);
            grain(&mut frame_of(&mut px, 64, time), 50.0, seed);
            px
        };
        assert_eq!(render(0.0, 1), render(0.0, 1));
        assert_ne!(render(0.0, 1), render(0.04, 1));
        assert_ne!(render(0.0, 1), render(0.0, 2));
    }

    #[test]
    fn transparent_pixels_stay_transparent() {
        let mut px = vec![0.0f32; 8 * 4];
        grain(&mut frame_of(&mut px, 8, 0.0), 100.0, 0);
        assert!(px.iter().all(|&v| v == 0.0));
    }
}
