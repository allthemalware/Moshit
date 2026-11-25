//! Moshit `flow_mosh`: a block-motion datamosh look.
//!
//! Imitates a P-frame decoded against the wrong reference. The frame is cut
//! into blocks; for each block the best-matching offset into the previous frame
//! is found (smallest sum of absolute luma differences), and the block is then
//! rebuilt from the *previous* frame's pixels at that offset. The residual (the
//! difference between the current frame and that prediction) is dropped, or
//! mixed back in with the `residual` parameter.
//!
//! Matching works on 8-bit integer luma planes, so the result does not depend on
//! floating-point summation order. A block takes the first candidate, in order
//! of `(|dx| + |dy|, dy, dx)`, that has the smallest SAD, so ties resolve to the
//! shorter, then upper, then left vector.

use ec_sdk::{export_effect, Effect, Frame, Neighbors, Params};

pub struct FlowMosh;

impl Effect for FlowMosh {
    const MANIFEST: &'static str = r#"{
  "api": 2,
  "id": "org.moshit.flow-mosh",
  "name": "Moshit Flow Mosh",
  "category": "Moshit",
  "version": "0.1.0",
  "author": "Moshit",
  "description": "Block-motion datamosh look: rebuilds each frame from the previous one using its block motion, dropping the residual.",
  "params": [
    {"id": "block", "name": "Block px", "type": "slider", "default": 16,
     "min": 4, "max": 64, "decimals": 0},
    {"id": "search", "name": "Search px", "type": "slider", "default": 8,
     "min": 0, "max": 32, "decimals": 0},
    {"id": "intensity", "name": "Intensity", "type": "slider", "default": 1,
     "min": 0, "max": 4, "decimals": 2},
    {"id": "residual", "name": "Residual", "type": "slider", "default": 0,
     "min": 0, "max": 1, "decimals": 2}
  ]
}"#;

    fn render(frame: &mut Frame, params: &Params, nb: &Neighbors) -> bool {
        let Some(prev) = nb.prev else {
            return true;
        };
        let px = |i: usize| (params.f(i).max(0.0) * frame.scale).round() as usize;
        let (block, search) = (px(0).max(1), px(1));
        mosh(frame, prev, block, search, params.f(2), params.f(3) as f32);
        true
    }
}

/// A candidate motion vector, with its offset into a padded luma plane.
#[derive(Clone, Copy)]
struct Cand {
    dx: isize,
    dy: isize,
    /// `dy * padded_width + dx`.
    delta: isize,
}

/// Rebuild `frame` from `prev` using the block motion of `frame` relative to
/// `prev`.
///
/// * `block`: block edge in pixels (0 is treated as 1); blocks tile the frame
///   from the top-left corner and the right/bottom ones may be partial.
/// * `search`: largest offset tried along each axis.
/// * `intensity`: scales each block's vector before it is applied.
/// * `residual`: how much of the current frame is mixed back over the
///   prediction (0 = none, 1 = the original frame).
///
/// The frame is left alone unless both buffers hold `width * height * 4`
/// values.
pub fn mosh(
    frame: &mut Frame,
    prev: &[f32],
    block: usize,
    search: usize,
    intensity: f64,
    residual: f32,
) {
    let (w, h) = (frame.width, frame.height);
    if w == 0 || h == 0 || frame.pixels.len() != w * h * 4 || prev.len() != frame.pixels.len() {
        return;
    }
    // At most 4096 x 4096 pixels per block keeps every SAD within a `u32`.
    let block = block.clamp(1, w.max(h).min(4096));
    let vectors = block_vectors(frame.pixels, prev, (w, h), block, search);
    let across = w.div_ceil(block);
    for (i, &(dx, dy)) in vectors.iter().enumerate() {
        let (x0, y0) = (i % across * block, i / across * block);
        let rect = (x0, y0, (x0 + block).min(w), (y0 + block).min(h));
        let ox = (dx as f64 * intensity).round() as i64;
        let oy = (dy as f64 * intensity).round() as i64;
        predict(frame, prev, rect, (ox, oy), residual);
    }
}

/// The motion vector of every block of `cur` (row-major block order) relative
/// to `prev`: the offset into `prev` that the block looks most like.
fn block_vectors(
    cur: &[f32],
    prev: &[f32],
    (w, h): (usize, usize),
    block: usize,
    search: usize,
) -> Vec<(isize, isize)> {
    // Offsets beyond the frame all clamp to the same edge pixels, so a larger
    // reach could never win a (strict) comparison against a nearer vector.
    let (sx, sy) = (search.min(w - 1), search.min(h - 1));
    let matcher = Matcher::new(cur, prev, (w, h), (sx, sy));
    let across = w.div_ceil(block);
    let mut ranks: Vec<usize> = Vec::with_capacity(across * h.div_ceil(block));
    for y0 in (0..h).step_by(block) {
        for x0 in (0..w).step_by(block) {
            let rect = (x0, y0, (x0 + block).min(w), (y0 + block).min(h));
            // The neighbours' vectors are likely good guesses.
            let i = ranks.len();
            let left = (x0 > 0).then(|| ranks[i - 1]);
            let above = (y0 > 0).then(|| ranks[i - across]);
            ranks.push(matcher.best(rect, [left, above]));
        }
    }
    ranks
        .into_iter()
        .map(|r| (matcher.cands[r].dx, matcher.cands[r].dy))
        .collect()
}

/// 8-bit luma of every pixel of a premultiplied RGBA buffer:
/// `(299 R + 587 G + 114 B + 500) / 1000` on the 0..=255 channel values.
fn luma_plane(px: &[f32]) -> Vec<u8> {
    let c = |v: f32| (v * 255.0).round().clamp(0.0, 255.0) as u32;
    px.chunks(4)
        .map(|p| ((299 * c(p[0]) + 587 * c(p[1]) + 114 * c(p[2]) + 500) / 1000) as u8)
        .collect()
}

/// `plane` (`w` x `h`) with its edge pixels repeated `px` columns to the left
/// and right and `py` rows above and below, so that clamped sampling becomes
/// plain indexing.
fn pad(plane: &[u8], w: usize, h: usize, px: usize, py: usize) -> Vec<u8> {
    let pw = w + 2 * px;
    let mut out = Vec::with_capacity(pw * (h + 2 * py));
    for y in 0..h + 2 * py {
        let row = &plane[(y.saturating_sub(py)).min(h - 1) * w..][..w];
        out.extend(std::iter::repeat_n(row[0], px));
        out.extend_from_slice(row);
        out.extend(std::iter::repeat_n(row[w - 1], px));
    }
    out
}

/// Block matching of one frame against the one before it.
struct Matcher {
    /// Luma of the current frame, `w` wide.
    cur: Vec<u8>,
    /// Luma of the previous frame, edge-padded by the search reach on each
    /// side, `pw` wide.
    prev: Vec<u8>,
    w: usize,
    pw: usize,
    /// Search reach along x and y.
    reach: (usize, usize),
    /// Every vector in `[-sx, sx] x [-sy, sy]`, nearest first, then upper,
    /// then left: the order in which ties are settled.
    cands: Vec<Cand>,
}

/// A block as `(x0, y0, x1, y1)`, end exclusive.
type Rect = (usize, usize, usize, usize);

impl Matcher {
    fn new(cur: &[f32], prev: &[f32], (w, h): (usize, usize), (sx, sy): (usize, usize)) -> Self {
        let pw = w + 2 * sx;
        let (isx, isy) = (sx as isize, sy as isize);
        let mut cands: Vec<Cand> = (-isy..=isy)
            .flat_map(|dy| {
                (-isx..=isx).map(move |dx| Cand {
                    dx,
                    dy,
                    delta: dy * pw as isize + dx,
                })
            })
            .collect();
        cands.sort_by_key(|c| (c.dx.abs() + c.dy.abs(), c.dy, c.dx));
        Matcher {
            cur: luma_plane(cur),
            prev: pad(&luma_plane(prev), w, h, sx, sy),
            w,
            pw,
            reach: (sx, sy),
            cands,
        }
    }

    /// Sum of absolute luma differences between `rect` of the current frame and
    /// the same block displaced by `cand` in the previous one. Rows are added
    /// up only until the sum reaches `limit`; a result of at least `limit` is
    /// just that: not the full sum.
    fn sad(&self, rect: Rect, cand: &Cand, limit: u32) -> u32 {
        let (x0, y0, x1, y1) = rect;
        let bw = x1 - x0;
        let origin = ((y0 + self.reach.1) * self.pw + x0 + self.reach.0) as isize + cand.delta;
        let mut sad = 0u32;
        for (r, y) in (y0..y1).enumerate() {
            let a = &self.cur[y * self.w + x0..][..bw];
            let b = &self.prev[origin as usize + r * self.pw..][..bw];
            sad += a
                .iter()
                .zip(b)
                .map(|(&p, &q)| u32::from(p.abs_diff(q)))
                .sum::<u32>();
            if sad >= limit {
                break;
            }
        }
        sad
    }

    /// Rank (index into `cands`) of the first candidate with the smallest SAD
    /// for `rect`.
    ///
    /// The candidates in `guesses` are tried first. That only makes the best
    /// score known sooner, so that most other candidates can be dropped after a
    /// row or two: a candidate wins when its `(SAD, rank)` pair is smaller than
    /// the best so far, so it is abandoned once its running sum can no longer
    /// get below the SAD it needs to beat. The outcome does not depend on the
    /// order of the guesses.
    fn best(&self, rect: Rect, guesses: [Option<usize>; 2]) -> usize {
        let mut best = (u32::MAX, usize::MAX); // (SAD, rank)
        let consider = |rank: usize, best: &mut (u32, usize)| {
            if rank == best.1 {
                return;
            }
            // A later rank must be strictly smaller, an earlier one may tie.
            let limit = if rank > best.1 {
                best.0
            } else {
                best.0.saturating_add(1)
            };
            let sad = self.sad(rect, &self.cands[rank], limit);
            if sad < limit {
                *best = (sad, rank);
            }
        };
        for rank in guesses.into_iter().flatten() {
            consider(rank, &mut best);
        }
        for rank in 0..self.cands.len() {
            if best.0 == 0 && rank > best.1 {
                break;
            }
            consider(rank, &mut best);
        }
        best.1
    }
}

/// Replace the block with the previous frame's pixels displaced by `(ox, oy)`
/// (clamped to the frame), plus `residual` times what the current frame had on
/// top of that.
fn predict(
    frame: &mut Frame,
    prev: &[f32],
    (x0, y0, x1, y1): (usize, usize, usize, usize),
    (ox, oy): (i64, i64),
    residual: f32,
) {
    let (w, h) = (frame.width, frame.height);
    for y in y0..y1 {
        let sy = (y as i64).saturating_add(oy).clamp(0, h as i64 - 1) as usize;
        for x in x0..x1 {
            let sx = (x as i64).saturating_add(ox).clamp(0, w as i64 - 1) as usize;
            let src = &prev[(sy * w + sx) * 4..][..4];
            let dst = &mut frame.pixels[(y * w + x) * 4..][..4];
            for (d, &p) in dst.iter_mut().zip(src) {
                *d = p * (1.0 - residual) + *d * residual;
            }
        }
    }
}

export_effect!(abi2, FlowMosh);

#[cfg(test)]
mod tests {
    use super::*;

    /// Opaque RGBA noise from a small LCG; every pixel differs from its
    /// neighbours, so a block matches exactly one offset.
    fn noise(w: usize, h: usize, seed: u32) -> Vec<f32> {
        let mut s = seed;
        let mut next = move || {
            s = s.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (s >> 24) as f32 / 255.0
        };
        let mut v = Vec::with_capacity(w * h * 4);
        for _ in 0..w * h {
            v.extend_from_slice(&[next(), next(), next(), 1.0]);
        }
        v
    }

    /// `src` sampled at `(x - dx, y - dy)`, clamped: the picture moved by
    /// `(dx, dy)`.
    fn moved(src: &[f32], w: usize, h: usize, dx: i64, dy: i64) -> Vec<f32> {
        let mut out = Vec::with_capacity(src.len());
        for y in 0..h as i64 {
            for x in 0..w as i64 {
                let sx = (x - dx).clamp(0, w as i64 - 1) as usize;
                let sy = (y - dy).clamp(0, h as i64 - 1) as usize;
                out.extend_from_slice(&src[(sy * w + sx) * 4..][..4]);
            }
        }
        out
    }

    /// Compare two buffers without printing them whole on failure.
    fn assert_same(a: &[f32], b: &[f32]) {
        assert_eq!(a.len(), b.len(), "length");
        if let Some(i) = (0..a.len()).find(|&i| a[i] != b[i]) {
            panic!("differs at component {i}: {} vs {}", a[i], b[i]);
        }
    }

    fn run(
        cur: &[f32],
        prev: &[f32],
        (w, h): (usize, usize),
        (block, search): (usize, usize),
        intensity: f64,
        residual: f32,
    ) -> Vec<f32> {
        let mut px = cur.to_vec();
        let mut f = Frame {
            pixels: &mut px,
            width: w,
            height: h,
            time: 0.0,
            scale: 1.0,
        };
        mosh(&mut f, prev, block, search, intensity, residual);
        px
    }

    /// Straightforward restatement of the matching rule: every candidate is
    /// scored in full with clamped coordinates, nothing is skipped.
    fn brute_force_vectors(
        cur: &[f32],
        prev: &[f32],
        (w, h): (usize, usize),
        block: usize,
        search: i64,
    ) -> Vec<(i64, i64)> {
        let q = |px: &[f32], x: i64, y: i64| -> i64 {
            let x = x.clamp(0, w as i64 - 1) as usize;
            let y = y.clamp(0, h as i64 - 1) as usize;
            let p = &px[(y * w + x) * 4..];
            let c = |v: f32| (v * 255.0).round() as i64;
            (299 * c(p[0]) + 587 * c(p[1]) + 114 * c(p[2]) + 500) / 1000
        };
        let mut cands: Vec<(i64, i64)> = (-search..=search)
            .flat_map(|dy| (-search..=search).map(move |dx| (dx, dy)))
            .collect();
        cands.sort_by_key(|&(dx, dy)| (dx.abs() + dy.abs(), dy, dx));
        let mut out = Vec::new();
        for by in (0..h).step_by(block) {
            for bx in (0..w).step_by(block) {
                let mut best: Option<i64> = None;
                let mut v = (0, 0);
                for &(dx, dy) in &cands {
                    let mut sad = 0;
                    for y in by..(by + block).min(h) {
                        for x in bx..(bx + block).min(w) {
                            let (x, y) = (x as i64, y as i64);
                            sad += (q(cur, x, y) - q(prev, x + dx, y + dy)).abs();
                        }
                    }
                    if best.is_none_or(|b| sad < b) {
                        best = Some(sad);
                        v = (dx, dy);
                    }
                }
                out.push(v);
            }
        }
        out
    }

    /// The vectors `mosh` settles on, read back through the matching stage.
    fn vectors(
        cur: &[f32],
        prev: &[f32],
        size: (usize, usize),
        block: usize,
        search: usize,
    ) -> Vec<(i64, i64)> {
        block_vectors(cur, prev, size, block, search)
            .into_iter()
            .map(|(dx, dy)| (dx as i64, dy as i64))
            .collect()
    }

    #[test]
    fn zero_motion_is_identity() {
        let (w, h) = (40, 30);
        let a = noise(w, h, 7);
        assert_same(&run(&a, &a, (w, h), (8, 4), 1.0, 0.0), &a);
        assert_same(&run(&a, &a, (w, h), (8, 4), 3.0, 0.0), &a);
    }

    #[test]
    fn flat_frame_has_no_motion() {
        let (w, h) = (24, 16);
        let flat = vec![0.5; w * h * 4];
        assert!(vectors(&flat, &flat, (w, h), 8, 5)
            .iter()
            .all(|&v| v == (0, 0)));
    }

    #[test]
    fn shifted_pattern_finds_the_shift() {
        // 37x29 with 8px blocks leaves partial blocks on the right and bottom.
        let (w, h) = (37, 29);
        let prev = noise(w, h, 3);
        let cur = moved(&prev, w, h, 3, -2);
        // cur(p) = prev(p - (3, -2)), so each block looks back by (-3, +2).
        let found = vectors(&cur, &prev, (w, h), 8, 6);
        // Interior blocks (clear of the clamped border) must find it exactly.
        let cols = w.div_ceil(8);
        for (i, v) in found.iter().enumerate() {
            let (bx, by) = (i % cols, i / cols);
            if bx >= 1 && by < 3 {
                assert_eq!(*v, (-3, 2), "block {bx},{by}");
            }
        }
        // Applied at full intensity the prediction is the current frame.
        let out = run(&cur, &prev, (w, h), (8, 6), 1.0, 0.0);
        let interior = |x: usize, y: usize| x >= 8 && y < 24;
        for y in 0..h {
            for x in (0..w).filter(|&x| interior(x, y)) {
                let i = (y * w + x) * 4;
                assert_eq!(out[i..i + 4], cur[i..i + 4], "pixel {x},{y}");
            }
        }
    }

    #[test]
    fn intensity_scales_the_vector() {
        let (w, h) = (32, 32);
        let prev = noise(w, h, 11);
        let cur = moved(&prev, w, h, 2, 0);
        // Every block finds (-2, 0); intensity 2 samples 4 px to the left.
        let out = run(&cur, &prev, (w, h), (16, 4), 2.0, 0.0);
        let want = moved(&prev, w, h, 4, 0);
        for y in 0..h {
            for x in 4..w {
                let i = (y * w + x) * 4;
                assert_eq!(out[i..i + 4], want[i..i + 4], "pixel {x},{y}");
            }
        }
        // Intensity 0 holds the previous frame still.
        assert_same(&run(&cur, &prev, (w, h), (16, 4), 0.0, 0.0), &prev);
    }

    #[test]
    fn residual_blends_the_current_frame_back() {
        let (w, h) = (20, 12);
        let prev = noise(w, h, 5);
        let cur = noise(w, h, 6);
        assert_same(&run(&cur, &prev, (w, h), (8, 3), 1.0, 1.0), &cur);
        let held = run(&cur, &prev, (w, h), (8, 3), 1.0, 0.0);
        let half = run(&cur, &prev, (w, h), (8, 3), 1.0, 0.5);
        for i in 0..half.len() {
            let want = held[i] + (cur[i] - held[i]) * 0.5;
            assert!((half[i] - want).abs() < 1e-6, "component {i}");
        }
    }

    #[test]
    fn matches_brute_force_search() {
        // Odd sizes, partial blocks, and a search reach wider than the frame.
        for &(w, h, block, search, seed) in &[
            (37, 29, 8, 6, 1),
            (16, 16, 16, 4, 2),
            (23, 9, 5, 3, 3),
            (10, 7, 4, 20, 4),
            (9, 12, 3, 0, 5),
        ] {
            let prev = noise(w, h, seed);
            // Noise partly overwritten, then moved, gives plenty of near-ties.
            for (dx, dy, every) in [(2, 1, 7), (-3, 0, 2), (0, 0, 1000), (1, -2, 3)] {
                let mut cur = moved(&prev, w, h, dx, dy);
                for (i, v) in noise(w, h, seed + 100).iter().enumerate() {
                    if i % every == 0 {
                        cur[i] = *v;
                    }
                }
                assert_eq!(
                    vectors(&cur, &prev, (w, h), block, search),
                    brute_force_vectors(&cur, &prev, (w, h), block, search as i64),
                    "{w}x{h} block {block} search {search} move {dx},{dy}"
                );
            }
        }
    }

    #[test]
    fn ties_go_to_the_nearer_vector() {
        // A vertical stripe pattern: moving it up or down changes nothing, so
        // the zero vector must win over every equally good offset.
        let (w, h) = (16, 16);
        let mut a = vec![1.0; w * h * 4];
        for y in 0..h {
            for x in 0..w {
                let v = (x * 16) as f32 / 255.0;
                a[(y * w + x) * 4..][..3].copy_from_slice(&[v, v, v]);
            }
        }
        assert!(vectors(&a, &a, (w, h), 8, 6).iter().all(|&v| v == (0, 0)));
        // Shift right by 1: (-1, 0) and (-1, +-k) all match; (-1, 0) is first.
        let cur = moved(&a, w, h, 1, 0);
        let found = vectors(&cur, &a, (w, h), 8, 6);
        assert_eq!(found[3], (-1, 0));
    }

    #[test]
    fn guesses_do_not_change_the_answer() {
        let (w, h) = (24, 20);
        let prev = noise(w, h, 13);
        let cur = moved(&prev, w, h, 2, 1);
        let m = Matcher::new(&cur, &prev, (w, h), (4, 4));
        let rect = (8, 8, 16, 16);
        let plain = m.best(rect, [None, None]);
        assert_eq!((m.cands[plain].dx, m.cands[plain].dy), (-2, -1));
        // Wrong guesses, early or late in the ordering, and the right one.
        let last = m.cands.len() - 1;
        for guesses in [
            [Some(last), Some(3)],
            [Some(plain), Some(last)],
            [Some(0), None],
        ] {
            assert_eq!(m.best(rect, guesses), plain);
        }
        // Where every candidate scores the same, a late guess must still lose
        // to rank 0.
        let flat = vec![0.25; w * h * 4];
        let m = Matcher::new(&flat, &flat, (w, h), (4, 4));
        assert_eq!(m.best(rect, [Some(last), Some(last / 2)]), 0);
    }

    #[test]
    fn no_previous_frame_leaves_the_frame_alone() {
        let (w, h) = (8, 8);
        let mut px = noise(w, h, 9);
        let before = px.clone();
        let mut f = Frame {
            pixels: &mut px,
            width: w,
            height: h,
            time: 0.0,
            scale: 1.0,
        };
        let raw = [16.0, 8.0, 1.0, 0.0];
        assert!(FlowMosh::render(
            &mut f,
            &Params::new(&raw),
            &Neighbors::default()
        ));
        assert_same(&px, &before);
    }

    #[test]
    fn render_reads_the_parameters_in_manifest_order() {
        let (w, h) = (32, 16);
        let prev = noise(w, h, 21);
        let cur = moved(&prev, w, h, 2, 0);
        let mut px = cur.clone();
        let mut f = Frame {
            pixels: &mut px,
            width: w,
            height: h,
            time: 0.0,
            scale: 1.0,
        };
        let nb = Neighbors {
            prev: Some(&prev),
            ..Neighbors::default()
        };
        let raw = [16.0, 8.0, 1.0, 0.0];
        assert!(FlowMosh::render(&mut f, &Params::new(&raw), &nb));
        assert_same(&px, &run(&cur, &prev, (w, h), (16, 8), 1.0, 0.0));
    }

    #[test]
    fn preview_scale_shrinks_block_and_search() {
        let (w, h) = (32, 16);
        let prev = noise(w, h, 31);
        let cur = moved(&prev, w, h, 1, 0);
        let mut px = cur.clone();
        let mut f = Frame {
            pixels: &mut px,
            width: w,
            height: h,
            time: 0.0,
            scale: 0.5,
        };
        let nb = Neighbors {
            prev: Some(&prev),
            ..Neighbors::default()
        };
        let raw = [16.0, 8.0, 1.0, 0.0];
        assert!(FlowMosh::render(&mut f, &Params::new(&raw), &nb));
        assert_same(&px, &run(&cur, &prev, (w, h), (8, 4), 1.0, 0.0));
    }

    /// Timing of a Full HD frame at the default settings (native, so a lower
    /// bound for the wasm build): `cargo test --release -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn full_hd_defaults_timing() {
        let (w, h) = (1920, 1080);
        let prev = noise(w, h, 1);
        let moving = moved(&prev, w, h, 5, -3);
        let unrelated = noise(w, h, 2);
        for (name, cur) in [("moving", &moving), ("unrelated", &unrelated)] {
            let t = std::time::Instant::now();
            let out = run(cur, &prev, (w, h), (16, 8), 1.0, 0.0);
            println!("{name}: {:?}", t.elapsed());
            assert_eq!(out.len(), prev.len());
        }
    }
}
