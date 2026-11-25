//! Moshit `pixel_sort`: sort threshold-banded spans of each row or column.
//!
//! Port of `_sort_frame` / `PixelSort` in `moshit/modes/raw.py`. A pixel is
//! in-band when its luma lies in `[lo, hi]`; every maximal run of in-band pixels
//! within one line is sorted (stably) by the chosen key, while out-of-band
//! pixels stay where they are.

use ec_sdk::color::{hue, luma, saturation, unpremul};
use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct PixelSort;

/// What each span is ordered by. The band test always uses luma.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SortKey {
    Brightness,
    Hue,
    Saturation,
}

impl SortKey {
    fn of(self, rgb: [f32; 3]) -> f32 {
        match self {
            SortKey::Brightness => luma(rgb),
            SortKey::Hue => hue(rgb),
            SortKey::Saturation => saturation(rgb),
        }
    }
}

impl Effect for PixelSort {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.moshit.pixel-sort",
  "name": "Moshit Pixel Sort",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Sort pixels within brightness-banded spans of each row or column.",
  "params": [
    {"id": "axis", "name": "Axis", "type": "popup", "default": 0,
     "options": ["Horizontal", "Vertical"]},
    {"id": "by", "name": "Sort by", "type": "popup", "default": 0,
     "options": ["Brightness", "Hue", "Saturation"]},
    {"id": "lo", "name": "Threshold lo", "type": "slider", "default": 0.25,
     "min": 0, "max": 1, "decimals": 2},
    {"id": "hi", "name": "Threshold hi", "type": "slider", "default": 0.8,
     "min": 0, "max": 1, "decimals": 2},
    {"id": "order", "name": "Order", "type": "popup", "default": 0,
     "options": ["Ascending", "Descending"]}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let vertical = params.popup(0, 2) == 1;
        let by = match params.popup(1, 3) {
            1 => SortKey::Hue,
            2 => SortKey::Saturation,
            _ => SortKey::Brightness,
        };
        let (mut lo, mut hi) = (params.f(2) as f32, params.f(3) as f32);
        if hi < lo {
            std::mem::swap(&mut lo, &mut hi);
        }
        let descending = params.popup(4, 2) == 1;
        sort(frame, vertical, by, lo, hi, descending);
        true
    }
}

/// Sort the in-band spans of every row (or column when `vertical`) by `by`.
///
/// Whole premultiplied pixels move; the band and the keys are computed on the
/// straight colour. Equal keys keep their original order, also when
/// `descending`.
pub fn sort(frame: &mut Frame, vertical: bool, by: SortKey, lo: f32, hi: f32, descending: bool) {
    let (w, h) = (frame.width, frame.height);
    let n = w * h;

    let mut in_band = vec![false; n];
    let mut keys = vec![0.0f32; n];
    for i in 0..n {
        let p = &frame.pixels[i * 4..i * 4 + 4];
        let rgb = unpremul([p[0], p[1], p[2], p[3]]);
        let l = luma(rgb);
        in_band[i] = lo <= l && l <= hi;
        let k = by.of(rgb);
        // Descending sorts the negated key; `+ 0.0` turns -0.0 into 0.0 so that
        // equal keys always compare equal.
        keys[i] = if descending { -k } else { k } + 0.0;
    }

    // (number of lines, pixels per line, index step between lines, index step
    // along a line)
    let (lines, len, line_step, step) = if vertical { (w, h, 1, w) } else { (h, w, w, 1) };

    let src = frame.pixels.to_vec();
    let mut span: Vec<usize> = Vec::new();
    for line in 0..lines {
        let base = line * line_step;
        let mut pos = 0;
        while pos < len {
            if !in_band[base + pos * step] {
                pos += 1;
                continue;
            }
            span.clear();
            while pos < len && in_band[base + pos * step] {
                span.push(base + pos * step);
                pos += 1;
            }
            if span.len() < 2 {
                continue;
            }
            let mut order = span.clone();
            order.sort_by(|&a, &b| keys[a].total_cmp(&keys[b]));
            for (&dst, &from) in span.iter().zip(&order) {
                frame.pixels[dst * 4..dst * 4 + 4].copy_from_slice(&src[from * 4..from * 4 + 4]);
            }
        }
    }
}

export_effect!(abi1, PixelSort);

#[cfg(test)]
mod tests {
    use super::*;

    /// Opaque grey pixel with the given level.
    fn grey(v: f32) -> [f32; 4] {
        [v, v, v, 1.0]
    }

    fn frame_of<'a>(px: &'a mut Vec<f32>, cells: &[[f32; 4]], w: usize, h: usize) -> Frame<'a> {
        px.clear();
        for c in cells {
            px.extend_from_slice(c);
        }
        Frame {
            pixels: px,
            width: w,
            height: h,
            time: 0.0,
            scale: 1.0,
        }
    }

    fn levels(f: &Frame) -> Vec<f32> {
        f.pixels.chunks(4).map(|p| p[0]).collect()
    }

    #[test]
    fn horizontal_sorts_each_span_and_pins_out_of_band() {
        // One row; band is [0.2, 0.8]. 0.0, 1.0 and 0.9 are out of band, so the
        // row holds two real spans and a lone 0.25 (a span of one).
        let row = [0.6, 0.3, 0.5, 0.0, 0.7, 0.2, 0.4, 1.0, 0.9, 0.25];
        let cells: Vec<_> = row.iter().map(|&v| grey(v)).collect();
        let mut px = Vec::new();
        let mut f = frame_of(&mut px, &cells, row.len(), 1);
        sort(&mut f, false, SortKey::Brightness, 0.2, 0.8, false);
        assert_eq!(
            levels(&f),
            vec![0.3, 0.5, 0.6, 0.0, 0.2, 0.4, 0.7, 1.0, 0.9, 0.25]
        );

        let mut px = Vec::new();
        let mut f = frame_of(&mut px, &cells, row.len(), 1);
        sort(&mut f, false, SortKey::Brightness, 0.2, 0.8, true);
        assert_eq!(
            levels(&f),
            vec![0.6, 0.5, 0.3, 0.0, 0.7, 0.4, 0.2, 1.0, 0.9, 0.25]
        );
    }

    #[test]
    fn vertical_sorts_columns_independently() {
        // 2x4, row-major; column 0 is 0.7, 0.2, 0.5, 0.3 and column 1 is
        // 0.4, 0.0, 0.6, 0.5 (0.0 splits it).
        let cells: Vec<_> = [0.7, 0.4, 0.2, 0.0, 0.5, 0.6, 0.3, 0.5]
            .iter()
            .map(|&v| grey(v))
            .collect();
        let mut px = Vec::new();
        let mut f = frame_of(&mut px, &cells, 2, 4);
        sort(&mut f, true, SortKey::Brightness, 0.1, 0.9, false);
        assert_eq!(levels(&f), vec![0.2, 0.4, 0.3, 0.0, 0.5, 0.5, 0.7, 0.6]);
    }

    #[test]
    fn equal_keys_keep_their_order_and_pixels_stay_whole() {
        // Same luma, different colour and alpha: nothing may be reordered,
        // ascending or descending.
        let a = [0.3, 0.3, 0.3, 1.0];
        let b = [0.15, 0.15, 0.15, 0.5]; // straight 0.3, half transparent
        let c = [0.3, 0.3, 0.3, 1.0];
        for descending in [false, true] {
            let mut px = Vec::new();
            let mut f = frame_of(&mut px, &[a, b, c], 3, 1);
            sort(&mut f, false, SortKey::Brightness, 0.0, 1.0, descending);
            assert_eq!(f.get(1, 0), b);
        }
    }

    #[test]
    fn hue_key_orders_by_hue_while_the_band_uses_luma() {
        let red = [1.0, 0.0, 0.0, 1.0]; // hue 0, luma 0.299
        let green = [0.0, 1.0, 0.0, 1.0]; // hue 1/3, luma 0.587
        let blue = [0.0, 0.0, 1.0, 1.0]; // hue 2/3, luma 0.114
        let mut px = Vec::new();
        let mut f = frame_of(&mut px, &[blue, green, red], 3, 1);
        sort(&mut f, false, SortKey::Hue, 0.0, 1.0, false);
        assert_eq!([f.get(0, 0), f.get(1, 0), f.get(2, 0)], [red, green, blue]);

        // Blue's luma (0.114) is below the band, so it stays put.
        let mut px = Vec::new();
        let mut f = frame_of(&mut px, &[blue, green, red], 3, 1);
        sort(&mut f, false, SortKey::Hue, 0.25, 1.0, false);
        assert_eq!([f.get(0, 0), f.get(1, 0), f.get(2, 0)], [blue, red, green]);
    }
}
