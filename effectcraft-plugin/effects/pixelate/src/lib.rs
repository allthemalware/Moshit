//! Moshit `pixelate`: mosaic blocks.
//!
//! Port of the FFmpeg chain that downscales and then upscales with nearest
//! neighbour. Here every cell of a grid anchored at the top-left corner is
//! filled with the mean of its pixels; cells cut off by the right or bottom
//! edge are cells too, averaged over the pixels they do contain.

use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct Pixelate;

impl Effect for Pixelate {
    const MANIFEST: &'static str = r#"{
  "api": 1,
  "id": "org.moshit.pixelate",
  "name": "Moshit Pixelate",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Mosaic blocks (downscale then nearest-neighbour upscale).",
  "params": [
    {"id": "block", "name": "Block px", "type": "slider", "default": 8,
     "min": 2, "max": 64, "decimals": 0}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, _nb: &Neighbors) -> bool {
        let block = (params.f(0).max(0.0) * frame.scale).round() as usize;
        pixelate(frame, block.max(1));
        true
    }
}

/// Replace every `block` x `block` cell (grid anchored at 0,0) by the mean of
/// its premultiplied RGBA. A `block` of 0 is treated as 1.
pub fn pixelate(frame: &mut Frame, block: usize) {
    let b = block.max(1);
    if b == 1 {
        return;
    }
    let (w, h) = (frame.width, frame.height);
    for y0 in (0..h).step_by(b) {
        let y1 = (y0 + b).min(h);
        for x0 in (0..w).step_by(b) {
            let x1 = (x0 + b).min(w);
            let mut sum = [0.0f64; 4];
            for y in y0..y1 {
                for x in x0..x1 {
                    let px = frame.get(x, y);
                    for (s, v) in sum.iter_mut().zip(px) {
                        *s += f64::from(v);
                    }
                }
            }
            let n = ((y1 - y0) * (x1 - x0)) as f64;
            let mean = sum.map(|s| (s / n) as f32);
            for y in y0..y1 {
                for x in x0..x1 {
                    frame.set(x, y, mean);
                }
            }
        }
    }
}

export_effect!(abi1, Pixelate);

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

    #[test]
    fn cells_become_their_mean_including_partial_edge_cells() {
        // 5x3, cell 2: the last column of cells is 1 px wide, the last row 1 px high.
        let (w, h) = (5usize, 3usize);
        let mut px: Vec<f32> = (0..w * h * 4).map(|i| (i % 7) as f32 / 7.0).collect();
        let src = px.clone();
        let mut f = frame_of(&mut px, w, h);
        pixelate(&mut f, 2);
        for cy in (0..h).step_by(2) {
            for cx in (0..w).step_by(2) {
                let cell: Vec<(usize, usize)> = (cy..(cy + 2).min(h))
                    .flat_map(|y| (cx..(cx + 2).min(w)).map(move |x| (x, y)))
                    .collect();
                for c in 0..4 {
                    let mean = cell
                        .iter()
                        .map(|&(x, y)| src[(y * w + x) * 4 + c])
                        .sum::<f32>()
                        / cell.len() as f32;
                    for &(x, y) in &cell {
                        assert!((f.get(x, y)[c] - mean).abs() < 1e-6, "({x},{y}) ch {c}");
                    }
                }
            }
        }
    }

    #[test]
    fn block_of_one_or_zero_leaves_the_frame_alone() {
        let mut px: Vec<f32> = (0..4 * 4 * 4).map(|i| i as f32 / 64.0).collect();
        let src = px.clone();
        let mut f = frame_of(&mut px, 4, 4);
        pixelate(&mut f, 1);
        pixelate(&mut f, 0);
        assert_eq!(f.pixels, &src[..]);
    }
}
