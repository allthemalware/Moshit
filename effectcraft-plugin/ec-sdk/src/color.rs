//! Pixel helpers mirroring Moshit's numpy keys (`moshit/modes/raw.py`).

/// Straight (un-premultiplied) RGB of a premultiplied pixel; alpha 0 → black.
#[inline]
pub fn unpremul(px: [f32; 4]) -> [f32; 3] {
    let a = px[3];
    if a > 1e-6 {
        [px[0] / a, px[1] / a, px[2] / a]
    } else {
        [0.0; 3]
    }
}

/// Premultiplied pixel from straight RGB and alpha.
#[inline]
pub fn premul(rgb: [f32; 3], a: f32) -> [f32; 4] {
    [rgb[0] * a, rgb[1] * a, rgb[2] * a, a]
}

/// Rec. 601 luma (`0.299 R + 0.587 G + 0.114 B`), as Moshit's `_luma`.
#[inline]
pub fn luma(c: [f32; 3]) -> f32 {
    0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
}

/// HSV saturation `(max - min) / max`, 0 for black, as Moshit's `_saturation`.
#[inline]
pub fn saturation(c: [f32; 3]) -> f32 {
    let mx = c[0].max(c[1]).max(c[2]);
    let mn = c[0].min(c[1]).min(c[2]);
    if mx > 1e-6 {
        (mx - mn) / mx
    } else {
        0.0
    }
}

/// HSV hue in `0..1`, 0 for greys, as Moshit's `_hue`.
#[inline]
pub fn hue(c: [f32; 3]) -> f32 {
    let [r, g, b] = c;
    let mx = r.max(g).max(b);
    let mn = r.min(g).min(b);
    let d = mx - mn;
    if d <= 1e-6 {
        return 0.0;
    }
    let h = if mx == r {
        ((g - b) / d).rem_euclid(6.0)
    } else if mx == g {
        (b - r) / d + 2.0
    } else {
        (r - g) / d + 4.0
    };
    h / 6.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_match_moshit() {
        assert!((luma([1.0, 1.0, 1.0]) - 1.0).abs() < 1e-6);
        assert_eq!(saturation([0.0, 0.0, 0.0]), 0.0);
        assert!((saturation([1.0, 0.5, 0.0]) - 1.0).abs() < 1e-6);
        assert!((hue([0.0, 1.0, 0.0]) - 1.0 / 3.0).abs() < 1e-6);
        assert!((hue([1.0, 0.0, 1.0]) - 5.0 / 6.0).abs() < 1e-6);
        let p = premul([0.5, 0.25, 1.0], 0.5);
        let u = unpremul(p);
        assert!((u[0] - 0.5).abs() < 1e-6 && (u[2] - 1.0).abs() < 1e-6);
    }
}
