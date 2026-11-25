//! Glue between Moshit's effects and the EffectCraft WebAssembly plug-in ABI.
//!
//! An effect is a type implementing [`Effect`], exported with
//! [`export_effect!`]. The macro emits the module exports EffectCraft expects
//! (`memory` comes from the toolchain):
//!
//! * ABI 1: `ec_api_version`, `ec_manifest_ptr`, `ec_manifest_len`, `ec_alloc`,
//!   `ec_render(pixels, width, height, params, nparams, time, scale) -> i32`.
//! * ABI 2: the same, but `ec_render2(..., prev, prev_time, next, next_time,
//!   flags) -> i32`, which also hands over the neighbouring frames.
//!
//! Host facts the effects rely on (measured against EffectCraft 0.25):
//! * Pixels are premultiplied RGBA `f32`, row-major, display-referred (values
//!   are the 0..1 encoded colour, not linear light) and edited in place.
//! * Parameters arrive as `f64`s in manifest order: slider/angle/checkbox/popup
//!   one value each (checkbox 0/1, popup the 0-based option index, *not*
//!   range-checked by the host), point two, colour four.
//! * On the first frame of footage the host still sets the `prev` flag and
//!   passes a copy of the current frame.
//! * Rendering must be deterministic: no clocks, no host randomness. Seed any
//!   randomness from parameters and [`Frame::time`].
//! * A non-zero return or a trap leaves the frame unchanged.

pub mod color;
pub mod rng;

/// The layer pixels for one frame, edited in place.
pub struct Frame<'a> {
    /// `width * height * 4` premultiplied RGBA values.
    pub pixels: &'a mut [f32],
    pub width: usize,
    pub height: usize,
    /// Layer time in seconds.
    pub time: f64,
    /// Buffer pixels per layer pixel (< 1 in a reduced-resolution preview).
    /// Scale pixel-distance parameters by this.
    pub scale: f64,
}

impl Frame<'_> {
    /// Index of the red component of pixel (x, y).
    #[inline]
    pub fn idx(&self, x: usize, y: usize) -> usize {
        (y * self.width + x) * 4
    }

    #[inline]
    pub fn get(&self, x: usize, y: usize) -> [f32; 4] {
        let i = self.idx(x, y);
        [
            self.pixels[i],
            self.pixels[i + 1],
            self.pixels[i + 2],
            self.pixels[i + 3],
        ]
    }

    #[inline]
    pub fn set(&mut self, x: usize, y: usize, px: [f32; 4]) {
        let i = self.idx(x, y);
        self.pixels[i..i + 4].copy_from_slice(&px);
    }

    /// A stable per-frame seed derived from the layer time (millisecond grid).
    pub fn time_seed(&self) -> u64 {
        (self.time * 1000.0).round() as i64 as u64
    }
}

/// The neighbouring input frames (ABI 2 only), on the current buffer's grid.
/// `None` when the host did not supply a real frame.
#[derive(Default)]
pub struct Neighbors<'a> {
    pub prev: Option<&'a [f32]>,
    pub prev_time: f64,
    pub next: Option<&'a [f32]>,
    pub next_time: f64,
}

/// Typed access to the flattened parameter values. Out-of-range indices read 0.
pub struct Params<'a> {
    raw: &'a [f64],
}

impl<'a> Params<'a> {
    pub fn new(raw: &'a [f64]) -> Self {
        Params { raw }
    }

    pub fn len(&self) -> usize {
        self.raw.len()
    }

    pub fn is_empty(&self) -> bool {
        self.raw.is_empty()
    }

    /// Raw value at flattened index `i`; non-finite values read as 0.
    pub fn f(&self, i: usize) -> f64 {
        match self.raw.get(i) {
            Some(v) if v.is_finite() => *v,
            _ => 0.0,
        }
    }

    /// Rounded integer value.
    pub fn int(&self, i: usize) -> i64 {
        self.f(i).round() as i64
    }

    /// Checkbox: true when the value is above 0.5.
    pub fn bool(&self, i: usize) -> bool {
        self.f(i) > 0.5
    }

    /// Popup: 0-based option index clamped to `0..n` (n >= 1).
    pub fn popup(&self, i: usize, n: usize) -> usize {
        let v = self.int(i);
        if v <= 0 {
            0
        } else {
            (v as usize).min(n.max(1) - 1)
        }
    }
}

/// One EffectCraft effect.
pub trait Effect {
    /// The UTF-8 JSON manifest (`api`, `id`, `name`, `category`, `version`,
    /// `author`, `description`, `params`). Its `api` must match the ABI the
    /// effect is exported with.
    const MANIFEST: &'static str;

    /// Process `frame` in place. Return `false` to leave the frame unchanged.
    fn render(frame: &mut Frame, params: &Params, neighbors: &Neighbors) -> bool;
}

#[doc(hidden)]
pub mod __abi {
    use super::*;

    static mut SCRATCH: Vec<u64> = Vec::new();

    pub fn alloc(bytes: i32) -> i32 {
        if bytes < 0 {
            return 0;
        }
        // SAFETY: the host calls a module instance from one thread at a time.
        let buf = unsafe { &mut *core::ptr::addr_of_mut!(SCRATCH) };
        let words = (bytes as usize).div_ceil(8);
        if buf.len() < words {
            buf.resize(words, 0);
        }
        buf.as_mut_ptr() as i32
    }

    /// # Safety
    /// Pointers must be the host-provided buffers of the documented sizes.
    #[allow(clippy::too_many_arguments)]
    pub unsafe fn render<E: Effect>(
        pixels: i32,
        width: i32,
        height: i32,
        params: i32,
        nparams: i32,
        time: f64,
        scale: f64,
        neighbors: (i32, f64, i32, f64, i32),
    ) -> i32 {
        if width <= 0 || height <= 0 || nparams < 0 {
            return 1;
        }
        let (w, h) = (width as usize, height as usize);
        let n = w * h * 4;
        let px = core::slice::from_raw_parts_mut(pixels as *mut f32, n);
        let raw: &[f64] = if nparams == 0 {
            &[]
        } else {
            core::slice::from_raw_parts(params as *const f64, nparams as usize)
        };
        let (prev, prev_time, next, next_time, flags) = neighbors;
        let nb = Neighbors {
            prev: (flags & 1 != 0 && prev != 0)
                .then(|| core::slice::from_raw_parts(prev as *const f32, n)),
            prev_time,
            next: (flags & 2 != 0 && next != 0)
                .then(|| core::slice::from_raw_parts(next as *const f32, n)),
            next_time,
        };
        let mut frame = Frame {
            pixels: px,
            width: w,
            height: h,
            time,
            scale,
        };
        if E::render(&mut frame, &Params::new(raw), &nb) {
            0
        } else {
            1
        }
    }
}

/// Export `$effect` (an [`Effect`]) as the module's plug-in.
///
/// `export_effect!(abi1, MyEffect);` or `export_effect!(abi2, MyEffect);`
/// One effect per crate (`crate-type = ["cdylib"]`).
#[macro_export]
macro_rules! export_effect {
    (@common $effect:ty, $api:expr) => {
        #[no_mangle]
        pub extern "C" fn ec_api_version() -> i32 {
            $api
        }
        #[no_mangle]
        pub extern "C" fn ec_manifest_ptr() -> i32 {
            <$effect as $crate::Effect>::MANIFEST.as_ptr() as i32
        }
        #[no_mangle]
        pub extern "C" fn ec_manifest_len() -> i32 {
            <$effect as $crate::Effect>::MANIFEST.len() as i32
        }
        #[no_mangle]
        pub extern "C" fn ec_alloc(bytes: i32) -> i32 {
            $crate::__abi::alloc(bytes)
        }
    };
    (abi1, $effect:ty) => {
        $crate::export_effect!(@common $effect, 1);
        #[no_mangle]
        pub extern "C" fn ec_render(
            pixels: i32, width: i32, height: i32, params: i32, nparams: i32,
            time: f64, scale: f64,
        ) -> i32 {
            unsafe {
                $crate::__abi::render::<$effect>(
                    pixels, width, height, params, nparams, time, scale,
                    (0, 0.0, 0, 0.0, 0),
                )
            }
        }
    };
    (abi2, $effect:ty) => {
        $crate::export_effect!(@common $effect, 2);
        #[no_mangle]
        #[allow(clippy::too_many_arguments)]
        pub extern "C" fn ec_render2(
            pixels: i32, width: i32, height: i32, params: i32, nparams: i32,
            time: f64, scale: f64, prev: i32, prev_time: f64, next: i32,
            next_time: f64, flags: i32,
        ) -> i32 {
            unsafe {
                $crate::__abi::render::<$effect>(
                    pixels, width, height, params, nparams, time, scale,
                    (prev, prev_time, next, next_time, flags),
                )
            }
        }
    };
}
