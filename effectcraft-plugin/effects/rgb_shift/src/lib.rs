//! Moshit `rgb_shift`: pull red and blue apart (chromatic-aberration fringing).
//!
//! Port of the FFmpeg chain `rgbashift=rh=a:bh=-a:rv=a/2:bv=-(a/2)`: red moves
//! right/down, blue left/up, edges smear (clamped sampling). The vertical split
//! is half the horizontal one, as in Moshit.

use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct RgbShift;

impl Effect for RgbShift {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.moshit.rgb-shift",
  "name": "Moshit RGB Shift",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Offset the red and blue channels (chromatic-aberration fringing).",
  "params": [
    {"id": "amount", "name": "Shift px", "type": "slider", "default": 4,
     "min": 0, "max": 40, "decimals": 0}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let a = (params.int(0).max(0) as f64 * frame.scale).round() as i64;
        if a == 0 {
            return true;
        }
        shift(frame, a, a / 2);
        true
    }
}

/// Red sampled from (x - dx, y - dy), blue from (x + dx, y + dy), clamped.
pub fn shift(frame: &mut Frame, dx: i64, dy: i64) {
    let (w, h) = (frame.width as i64, frame.height as i64);
    let src = frame.pixels.to_vec();
    let at = |x: i64, y: i64| ((y.clamp(0, h - 1) * w + x.clamp(0, w - 1)) * 4) as usize;
    for y in 0..h {
        for x in 0..w {
            let i = ((y * w + x) * 4) as usize;
            frame.pixels[i] = src[at(x - dx, y - dy)];
            frame.pixels[i + 2] = src[at(x + dx, y + dy) + 2];
        }
    }
}

export_effect!(abi1, RgbShift);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn red_moves_right_blue_moves_left() {
        // 5x1: a single white pixel at x=2 on black, opaque.
        let mut px = vec![0.0f32; 5 * 4];
        for x in 0..5 {
            px[x * 4 + 3] = 1.0;
        }
        px[8..11].copy_from_slice(&[1.0, 1.0, 1.0]);
        let mut f = Frame {
            pixels: &mut px,
            width: 5,
            height: 1,
            time: 0.0,
            scale: 1.0,
        };
        shift(&mut f, 1, 0);
        assert_eq!(f.get(3, 0)[0], 1.0); // red one right
        assert_eq!(f.get(1, 0)[2], 1.0); // blue one left
        assert_eq!(f.get(2, 0)[1], 1.0); // green stays
        assert_eq!(f.get(2, 0)[0], 0.0);
    }
}
