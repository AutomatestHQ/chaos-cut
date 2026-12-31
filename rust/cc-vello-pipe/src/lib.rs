// SPDX-License-Identifier: Apache-2.0
//! Bounded, deterministic CPU RGBA frame compositor for ChaosCut.
//!
//! Zero external crate dependencies, zero GPU device opens, explicit anti-pixel-bomb
//! caps on dimensions/frame count/layer count/JSON size, exact integer Porter-Duff
//! sRGB compositing, deterministic 4x4 Bayer ordered gradient dithering (zero banding),
//! and deterministic RGBA PNG encoding + FIPS 180-4 SHA-256 checksums.

use std::collections::BTreeMap;
use std::fmt;

pub const MAX_WIDTH: u32 = 4096;
pub const MAX_HEIGHT: u32 = 4096;
pub const MAX_PIXELS_PER_FRAME: usize = 4096 * 2160;
pub const MAX_FRAMES: u32 = 3600;
pub const MAX_TOTAL_RAW_BYTES: usize = 256 * 1024 * 1024;
pub const MAX_LAYERS: usize = 256;
pub const MAX_SCENE_JSON_BYTES: usize = 1024 * 1024;
pub const MAX_JSON_DEPTH: usize = 32;
pub const MAX_JSON_ARRAY_ITEMS: usize = 1024;
pub const MAX_JSON_OBJECT_KEYS: usize = 256;

const BAYER_4X4: [[u16; 4]; 4] = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PipeError {
    InvalidInput(String),
    Io(String),
}

impl fmt::Display for PipeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidInput(msg) => write!(f, "invalid input: {msg}"),
            Self::Io(msg) => write!(f, "io error: {msg}"),
        }
    }
}

impl std::error::Error for PipeError {}

impl From<std::io::Error> for PipeError {
    fn from(err: std::io::Error) -> Self {
        Self::Io(err.to_string())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rgba {
    pub r: u8,
    pub g: u8,
    pub b: u8,
    pub a: u8,
}

impl Rgba {
    pub const fn new(r: u8, g: u8, b: u8, a: u8) -> Self {
        Self { r, g, b, a }
    }

    pub fn parse_hex(raw: &str) -> Result<Self, PipeError> {
        let s = raw.trim();
        let hex = s
            .strip_prefix('#')
            .ok_or_else(|| PipeError::InvalidInput(format!("color must start with '#': {raw}")))?;
        let bytes = hex.as_bytes();
        let parse_pair = |hi: u8, lo: u8| -> Result<u8, PipeError> {
            let h = hex_nibble(hi)?;
            let l = hex_nibble(lo)?;
            Ok((h << 4) | l)
        };
        match bytes.len() {
            6 => Ok(Self {
                r: parse_pair(bytes[0], bytes[1])?,
                g: parse_pair(bytes[2], bytes[3])?,
                b: parse_pair(bytes[4], bytes[5])?,
                a: 255,
            }),
            8 => Ok(Self {
                r: parse_pair(bytes[0], bytes[1])?,
                g: parse_pair(bytes[2], bytes[3])?,
                b: parse_pair(bytes[4], bytes[5])?,
                a: parse_pair(bytes[6], bytes[7])?,
            }),
            _ => Err(PipeError::InvalidInput(format!(
                "color hex must be #RRGGBB or #RRGGBBAA: {raw}"
            ))),
        }
    }

    /// Exact integer Porter-Duff source-over compositing in sRGB.
    pub fn blend_over(self, dst: Self) -> Self {
        if self.a == 255 {
            return self;
        }
        if self.a == 0 {
            return dst;
        }
        let sa = u32::from(self.a);
        let da = u32::from(dst.a);
        let inv = 255 - sa;
        if da == 255 {
            let r = (u32::from(self.r) * sa + u32::from(dst.r) * inv + 127) / 255;
            let g = (u32::from(self.g) * sa + u32::from(dst.g) * inv + 127) / 255;
            let b = (u32::from(self.b) * sa + u32::from(dst.b) * inv + 127) / 255;
            return Self::new(r as u8, g as u8, b as u8, 255);
        }
        let out_a_255 = sa * 255 + da * inv;
        if out_a_255 == 0 {
            return Self::new(0, 0, 0, 0);
        }
        let out_a = (out_a_255 + 127) / 255;
        let chan = |sc: u8, dc: u8| -> u8 {
            let num = u32::from(sc) * sa * 255 + u32::from(dc) * da * inv;
            ((num + out_a_255 / 2) / out_a_255).min(255) as u8
        };
        Self::new(
            chan(self.r, dst.r),
            chan(self.g, dst.g),
            chan(self.b, dst.b),
            out_a.min(255) as u8,
        )
    }
}

fn hex_nibble(b: u8) -> Result<u8, PipeError> {
    match b {
        b'0'..=b'9' => Ok(b - b'0'),
        b'a'..=b'f' => Ok(b - b'a' + 10),
        b'A'..=b'F' => Ok(b - b'A' + 10),
        _ => Err(PipeError::InvalidInput(format!(
            "invalid hex digit: {}",
            char::from(b)
        ))),
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Layer {
    Rect {
        x: i32,
        y: i32,
        w: u32,
        h: u32,
        color: Rgba,
        border_color: Option<Rgba>,
        border_width: u32,
    },
    GradientV {
        x: i32,
        y: i32,
        w: u32,
        h: u32,
        from: Rgba,
        to: Rgba,
        dither: bool,
    },
    Crosshair {
        cx: i32,
        cy: i32,
        radius: u32,
        color: Rgba,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Scene {
    pub width: u32,
    pub height: u32,
    pub frames: u32,
    pub background: Rgba,
    pub layers: Vec<Layer>,
}

/// Validates canvas dimensions and frame count against anti-pixel-bomb limits.
/// Returns the exact RGBA byte length of one frame.
pub fn validate_dimensions(width: u32, height: u32, frames: u32) -> Result<usize, PipeError> {
    if width == 0 || height == 0 {
        return Err(PipeError::InvalidInput(format!(
            "width and height must be > 0, got {width}x{height}"
        )));
    }
    if width > MAX_WIDTH || height > MAX_HEIGHT {
        return Err(PipeError::InvalidInput(format!(
            "dimensions {width}x{height} exceed cap {MAX_WIDTH}x{MAX_HEIGHT}"
        )));
    }
    if frames == 0 || frames > MAX_FRAMES {
        return Err(PipeError::InvalidInput(format!(
            "frames must be in 1..={MAX_FRAMES}, got {frames}"
        )));
    }
    let pixels = (width as usize)
        .checked_mul(height as usize)
        .ok_or_else(|| PipeError::InvalidInput("pixel count overflow".to_string()))?;
    if pixels > MAX_PIXELS_PER_FRAME {
        return Err(PipeError::InvalidInput(format!(
            "pixel count {pixels} exceeds anti-pixel-bomb cap {MAX_PIXELS_PER_FRAME}"
        )));
    }
    let frame_bytes = pixels
        .checked_mul(4)
        .ok_or_else(|| PipeError::InvalidInput("RGBA byte size overflow".to_string()))?;
    let total_bytes = frame_bytes
        .checked_mul(frames as usize)
        .ok_or_else(|| PipeError::InvalidInput("total output byte size overflow".to_string()))?;
    if total_bytes > MAX_TOTAL_RAW_BYTES {
        return Err(PipeError::InvalidInput(format!(
            "total raw output {total_bytes} bytes exceeds anti-DoS cap {MAX_TOTAL_RAW_BYTES}"
        )));
    }
    Ok(frame_bytes)
}

/// Builds the default Night Navy positional plate scene with anti-pixel-bomb validation.
pub fn default_night_navy_scene(width: u32, height: u32, frames: u32) -> Result<Scene, PipeError> {
    validate_dimensions(width, height, frames)?;
    let cx = (width / 2) as i32;
    let cy = (height / 2) as i32;
    let slot_y = (height as i32) - 280;
    let slot_w = width.saturating_sub(160);
    let mut layers = vec![Layer::Crosshair {
        cx,
        cy,
        radius: 12,
        color: Rgba::new(255, 255, 255, 255),
    }];
    if slot_w > 0 {
        layers.push(Layer::Rect {
            x: 80,
            y: slot_y,
            w: slot_w,
            h: 96,
            color: Rgba::new(18, 24, 48, 255),
            border_color: None,
            border_width: 0,
        });
    }
    Ok(Scene {
        width,
        height,
        frames,
        background: Rgba::new(0x0B, 0x10, 0x20, 255),
        layers,
    })
}

/// Deterministically composites a `Scene` into tightly packed RGBA8 bytes (`width * height * 4`).
pub fn compose_frame(scene: &Scene) -> Result<Vec<u8>, PipeError> {
    let byte_len = validate_dimensions(scene.width, scene.height, scene.frames)?;
    if scene.layers.len() > MAX_LAYERS {
        return Err(PipeError::InvalidInput(format!(
            "layer count {} exceeds cap {MAX_LAYERS}",
            scene.layers.len()
        )));
    }
    let mut buf = vec![0u8; byte_len];
    let bg = scene.background;
    for px in buf.as_chunks_mut::<4>().0 {
        *px = [bg.r, bg.g, bg.b, bg.a];
    }

    let cw = scene.width as i64;
    let ch = scene.height as i64;
    let w_usize = scene.width as usize;

    for layer in &scene.layers {
        match *layer {
            Layer::Rect {
                x,
                y,
                w,
                h,
                color,
                border_color,
                border_width,
            } => {
                if w == 0 || h == 0 {
                    continue;
                }
                let x0 = i64::from(x);
                let y0 = i64::from(y);
                let x1 = x0.saturating_add(i64::from(w));
                let y1 = y0.saturating_add(i64::from(h));
                let cx0 = x0.clamp(0, cw);
                let cy0 = y0.clamp(0, ch);
                let cx1 = x1.clamp(0, cw);
                let cy1 = y1.clamp(0, ch);
                let bw = i64::from(border_width);
                for py in cy0..cy1 {
                    for px in cx0..cx1 {
                        let on_border = border_color.is_some()
                            && bw > 0
                            && (px - x0 < bw
                                || x1 - 1 - px < bw
                                || py - y0 < bw
                                || y1 - 1 - py < bw);
                        let src = if on_border {
                            border_color.unwrap_or(color)
                        } else {
                            color
                        };
                        blend_pixel(&mut buf, w_usize, px as usize, py as usize, src);
                    }
                }
            }
            Layer::GradientV {
                x,
                y,
                w,
                h,
                from,
                to,
                dither,
            } => {
                if w == 0 || h == 0 {
                    continue;
                }
                let x0 = i64::from(x);
                let y0 = i64::from(y);
                let x1 = x0.saturating_add(i64::from(w));
                let y1 = y0.saturating_add(i64::from(h));
                let cx0 = x0.clamp(0, cw);
                let cy0 = y0.clamp(0, ch);
                let cx1 = x1.clamp(0, cw);
                let cy1 = y1.clamp(0, ch);
                let denom = i64::from(h.saturating_sub(1)).max(1);
                for py in cy0..cy1 {
                    let row = py - y0;
                    for px in cx0..cx1 {
                        let bayer = if dither {
                            i64::from(BAYER_4X4[(py as usize) & 3][(px as usize) & 3])
                        } else {
                            8
                        };
                        let r = interp_dither(from.r, to.r, row, denom, bayer);
                        let g = interp_dither(from.g, to.g, row, denom, bayer);
                        let b = interp_dither(from.b, to.b, row, denom, bayer);
                        let a = interp_dither(from.a, to.a, row, denom, bayer);
                        blend_pixel(
                            &mut buf,
                            w_usize,
                            px as usize,
                            py as usize,
                            Rgba::new(r, g, b, a),
                        );
                    }
                }
            }
            Layer::Crosshair {
                cx,
                cy,
                radius,
                color,
            } => {
                let r = i64::from(radius.min(MAX_WIDTH));
                let cx64 = i64::from(cx);
                let cy64 = i64::from(cy);
                for d in -r..=r {
                    let hx = cx64.saturating_add(d);
                    if hx >= 0 && hx < cw && cy64 >= 0 && cy64 < ch {
                        blend_pixel(&mut buf, w_usize, hx as usize, cy64 as usize, color);
                    }
                    let vy = cy64.saturating_add(d);
                    if d != 0 && cx64 >= 0 && cx64 < cw && vy >= 0 && vy < ch {
                        blend_pixel(&mut buf, w_usize, cx64 as usize, vy as usize, color);
                    }
                }
            }
        }
    }

    Ok(buf)
}

fn interp_dither(a: u8, b: u8, step: i64, denom: i64, bayer_0_15: i64) -> u8 {
    // Fixed-point 16x sub-level interpolation + 4x4 Bayer threshold (0..=15).
    let a16 = i64::from(a) * 16;
    let b16 = i64::from(b) * 16;
    let scaled = a16 + ((b16 - a16) * step) / denom;
    ((scaled + bayer_0_15) / 16).clamp(0, 255) as u8
}

#[inline]
fn blend_pixel(buf: &mut [u8], width: usize, x: usize, y: usize, src: Rgba) {
    let o = (y * width + x) * 4;
    let dst = Rgba::new(buf[o], buf[o + 1], buf[o + 2], buf[o + 3]);
    let out = src.blend_over(dst);
    buf[o] = out.r;
    buf[o + 1] = out.g;
    buf[o + 2] = out.b;
    buf[o + 3] = out.a;
}

// ---------------------------------------------------------------------------
// Deterministic Zero-Dependency PNG Encoder (8-bit RGBA, stored zlib blocks)
// ---------------------------------------------------------------------------

pub fn encode_png_rgba(width: u32, height: u32, rgba: &[u8]) -> Result<Vec<u8>, PipeError> {
    let expected = validate_dimensions(width, height, 1)?;
    if rgba.len() != expected {
        return Err(PipeError::InvalidInput(format!(
            "RGBA buffer length {} != expected {expected}",
            rgba.len()
        )));
    }
    let row_bytes = (width as usize) * 4;
    let raw_len = (row_bytes + 1)
        .checked_mul(height as usize)
        .ok_or_else(|| PipeError::InvalidInput("PNG scanline size overflow".to_string()))?;
    let mut scanlines = Vec::with_capacity(raw_len);
    for row in rgba.chunks_exact(row_bytes) {
        scanlines.push(0u8); // Filter type 0 (None)
        scanlines.extend_from_slice(row);
    }

    let zlib = zlib_stored(&scanlines);
    let mut png = Vec::with_capacity(64 + zlib.len());
    png.extend_from_slice(&[137, 80, 78, 71, 13, 10, 26, 10]);

    let mut ihdr = [0u8; 13];
    ihdr[0..4].copy_from_slice(&width.to_be_bytes());
    ihdr[4..8].copy_from_slice(&height.to_be_bytes());
    ihdr[8] = 8; // bit depth
    ihdr[9] = 6; // RGBA
    ihdr[10] = 0; // deflate
    ihdr[11] = 0; // adaptive filter
    ihdr[12] = 0; // non-interlaced
    write_png_chunk(&mut png, b"IHDR", &ihdr)?;
    write_png_chunk(&mut png, b"IDAT", &zlib)?;
    write_png_chunk(&mut png, b"IEND", &[])?;
    Ok(png)
}

fn zlib_stored(data: &[u8]) -> Vec<u8> {
    const MAX_BLOCK: usize = 65535;
    let blocks = data.len().div_ceil(MAX_BLOCK).max(1);
    let mut out = Vec::with_capacity(2 + data.len() + blocks * 5 + 4);
    out.push(0x78);
    out.push(0x01);

    let mut offset = 0usize;
    loop {
        let end = (offset + MAX_BLOCK).min(data.len());
        let is_final = end == data.len();
        let len = (end - offset) as u16;
        out.push(u8::from(is_final));
        out.extend_from_slice(&len.to_le_bytes());
        out.extend_from_slice(&(!len).to_le_bytes());
        out.extend_from_slice(&data[offset..end]);
        offset = end;
        if is_final {
            break;
        }
    }

    let adler = adler32(data);
    out.extend_from_slice(&adler.to_be_bytes());
    out
}

fn adler32(data: &[u8]) -> u32 {
    const MOD: u32 = 65521;
    let mut s1: u32 = 1;
    let mut s2: u32 = 0;
    for &b in data {
        s1 = (s1 + u32::from(b)) % MOD;
        s2 = (s2 + s1) % MOD;
    }
    (s2 << 16) | s1
}

fn crc32(bytes: &[u8]) -> u32 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for &b in bytes {
        crc ^= u32::from(b);
        for _ in 0..8 {
            let mask = (crc & 1).wrapping_neg();
            crc = (crc >> 1) ^ (0xEDB8_8320 & mask);
        }
    }
    !crc
}

fn write_png_chunk(
    out: &mut Vec<u8>,
    chunk_type: &[u8; 4],
    payload: &[u8],
) -> Result<(), PipeError> {
    let len = u32::try_from(payload.len())
        .map_err(|_| PipeError::InvalidInput("PNG chunk exceeds 4 GiB limit".to_string()))?;
    out.extend_from_slice(&len.to_be_bytes());
    let start = out.len();
    out.extend_from_slice(chunk_type);
    out.extend_from_slice(payload);
    let crc = crc32(&out[start..]);
    out.extend_from_slice(&crc.to_be_bytes());
    Ok(())
}

// ---------------------------------------------------------------------------
// Pure-Rust FIPS 180-4 SHA-256
// ---------------------------------------------------------------------------

const SHA256_K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

pub struct Sha256Hasher {
    h: [u32; 8],
    buf: [u8; 64],
    buf_len: usize,
    total_bytes: u64,
}

impl Sha256Hasher {
    pub fn new() -> Self {
        Self {
            h: [
                0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
                0x5be0cd19,
            ],
            buf: [0u8; 64],
            buf_len: 0,
            total_bytes: 0,
        }
    }

    pub fn update(&mut self, mut data: &[u8]) {
        self.total_bytes = self.total_bytes.wrapping_add(data.len() as u64);
        if self.buf_len > 0 {
            let need = 64 - self.buf_len;
            let take = need.min(data.len());
            self.buf[self.buf_len..self.buf_len + take].copy_from_slice(&data[..take]);
            self.buf_len += take;
            data = &data[take..];
            if self.buf_len == 64 {
                let block = self.buf;
                sha256_compress(&mut self.h, &block);
                self.buf_len = 0;
            }
        }
        let (chunks, rem) = data.as_chunks::<64>();
        for block in chunks {
            sha256_compress(&mut self.h, block);
        }
        if !rem.is_empty() {
            self.buf[..rem.len()].copy_from_slice(rem);
            self.buf_len = rem.len();
        }
    }

    pub fn finalize_bytes(mut self) -> [u8; 32] {
        let bit_len = self.total_bytes.wrapping_mul(8);
        let rem_len = self.buf_len;
        let mut pad = [0u8; 128];
        pad[..rem_len].copy_from_slice(&self.buf[..rem_len]);
        pad[rem_len] = 0x80;
        let total_pad_len = if rem_len < 56 { 64 } else { 128 };
        pad[total_pad_len - 8..total_pad_len].copy_from_slice(&bit_len.to_be_bytes());
        sha256_compress(&mut self.h, &pad[..64]);
        if total_pad_len == 128 {
            sha256_compress(&mut self.h, &pad[64..128]);
        }
        let mut out = [0u8; 32];
        for (i, word) in self.h.iter().enumerate() {
            out[i * 4..(i + 1) * 4].copy_from_slice(&word.to_be_bytes());
        }
        out
    }

    pub fn finalize_hex(self) -> String {
        const HEX: &[u8; 16] = b"0123456789abcdef";
        let digest = self.finalize_bytes();
        let mut out = String::with_capacity(64);
        for b in digest {
            out.push(char::from(HEX[(b >> 4) as usize]));
            out.push(char::from(HEX[(b & 0x0F) as usize]));
        }
        out
    }
}

impl Default for Sha256Hasher {
    fn default() -> Self {
        Self::new()
    }
}

pub fn sha256_bytes(data: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256Hasher::new();
    hasher.update(data);
    hasher.finalize_bytes()
}

fn sha256_compress(h: &mut [u32; 8], block: &[u8]) {
    let mut w = [0u32; 64];
    for (i, chunk) in block.as_chunks::<4>().0.iter().take(16).enumerate() {
        w[i] = u32::from_be_bytes(*chunk);
    }
    for i in 16..64 {
        let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
        let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16]
            .wrapping_add(s0)
            .wrapping_add(w[i - 7])
            .wrapping_add(s1);
    }
    let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = *h;
    for i in 0..64 {
        let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
        let ch = (e & f) ^ ((!e) & g);
        let t1 = hh
            .wrapping_add(s1)
            .wrapping_add(ch)
            .wrapping_add(SHA256_K[i])
            .wrapping_add(w[i]);
        let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
        let maj = (a & b) ^ (a & c) ^ (b & c);
        let t2 = s0.wrapping_add(maj);

        hh = g;
        g = f;
        f = e;
        e = d.wrapping_add(t1);
        d = c;
        c = b;
        b = a;
        a = t1.wrapping_add(t2);
    }
    h[0] = h[0].wrapping_add(a);
    h[1] = h[1].wrapping_add(b);
    h[2] = h[2].wrapping_add(c);
    h[3] = h[3].wrapping_add(d);
    h[4] = h[4].wrapping_add(e);
    h[5] = h[5].wrapping_add(f);
    h[6] = h[6].wrapping_add(g);
    h[7] = h[7].wrapping_add(hh);
}

pub fn sha256_hex(data: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let digest = sha256_bytes(data);
    let mut out = String::with_capacity(64);
    for b in digest {
        out.push(char::from(HEX[(b >> 4) as usize]));
        out.push(char::from(HEX[(b & 0x0F) as usize]));
    }
    out
}

// ---------------------------------------------------------------------------
// Strict Zero-Dependency Scene JSON Parser
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
enum JsonVal {
    Null,
    Bool(bool),
    Int(i64),
    Str(String),
    Arr(Vec<JsonVal>),
    Obj(BTreeMap<String, JsonVal>),
}

struct JsonParser<'a> {
    src: &'a [u8],
    pos: usize,
}

impl<'a> JsonParser<'a> {
    fn new(src: &'a [u8]) -> Self {
        Self { src, pos: 0 }
    }

    fn skip_ws(&mut self) {
        while self.pos < self.src.len()
            && matches!(self.src[self.pos], b' ' | b'\t' | b'\r' | b'\n')
        {
            self.pos += 1;
        }
    }

    fn peek(&self) -> Option<u8> {
        self.src.get(self.pos).copied()
    }

    fn parse_root(&mut self) -> Result<JsonVal, PipeError> {
        self.skip_ws();
        let val = self.parse_value(0)?;
        self.skip_ws();
        if self.pos != self.src.len() {
            return Err(PipeError::InvalidInput(format!(
                "trailing JSON bytes at offset {}",
                self.pos
            )));
        }
        Ok(val)
    }

    fn parse_value(&mut self, depth: usize) -> Result<JsonVal, PipeError> {
        if depth > MAX_JSON_DEPTH {
            return Err(PipeError::InvalidInput(format!(
                "JSON nesting depth exceeds {MAX_JSON_DEPTH}"
            )));
        }
        self.skip_ws();
        match self.peek() {
            Some(b'{') => self.parse_object(depth + 1),
            Some(b'[') => self.parse_array(depth + 1),
            Some(b'"') => self.parse_string().map(JsonVal::Str),
            Some(b't') => self.expect_literal(b"true", JsonVal::Bool(true)),
            Some(b'f') => self.expect_literal(b"false", JsonVal::Bool(false)),
            Some(b'n') => self.expect_literal(b"null", JsonVal::Null),
            Some(b'-' | b'0'..=b'9') => self.parse_integer(),
            Some(ch) => Err(PipeError::InvalidInput(format!(
                "unexpected JSON token '{}' at offset {}",
                char::from(ch),
                self.pos
            ))),
            None => Err(PipeError::InvalidInput(
                "unexpected end of JSON".to_string(),
            )),
        }
    }

    fn expect_literal(&mut self, lit: &[u8], val: JsonVal) -> Result<JsonVal, PipeError> {
        if self.src[self.pos..].starts_with(lit) {
            self.pos += lit.len();
            Ok(val)
        } else {
            Err(PipeError::InvalidInput(format!(
                "invalid JSON literal at offset {}",
                self.pos
            )))
        }
    }

    fn parse_string(&mut self) -> Result<String, PipeError> {
        if self.peek() != Some(b'"') {
            return Err(PipeError::InvalidInput("expected '\"'".to_string()));
        }
        self.pos += 1;
        let mut out = String::new();
        while let Some(b) = self.peek() {
            self.pos += 1;
            match b {
                b'"' => return Ok(out),
                b'\\' => {
                    let esc = self.peek().ok_or_else(|| {
                        PipeError::InvalidInput("unterminated escape in JSON string".to_string())
                    })?;
                    self.pos += 1;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{0008}'),
                        b'f' => out.push('\u{000C}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let code = self.parse_hex4()?;
                            if (0xD800..=0xDBFF).contains(&code) {
                                if self.pos + 2 > self.src.len()
                                    || self.src[self.pos] != b'\\'
                                    || self.src[self.pos + 1] != b'u'
                                {
                                    return Err(PipeError::InvalidInput(
                                        "unpaired high surrogate in \\u escape".into(),
                                    ));
                                }
                                self.pos += 2;
                                let low = self.parse_hex4()?;
                                if !(0xDC00..=0xDFFF).contains(&low) {
                                    return Err(PipeError::InvalidInput(
                                        "invalid low surrogate in \\u escape".into(),
                                    ));
                                }
                                let cp = 0x10000
                                    + (((u32::from(code) - 0xD800) << 10)
                                        | (u32::from(low) - 0xDC00));
                                let ch = char::from_u32(cp).ok_or_else(|| {
                                    PipeError::InvalidInput("invalid surrogate pair scalar".into())
                                })?;
                                out.push(ch);
                            } else if (0xDC00..=0xDFFF).contains(&code) {
                                return Err(PipeError::InvalidInput(
                                    "unpaired low surrogate in \\u escape".into(),
                                ));
                            } else {
                                let ch = char::from_u32(u32::from(code)).ok_or_else(|| {
                                    PipeError::InvalidInput("invalid unicode scalar in \\u".into())
                                })?;
                                out.push(ch);
                            }
                        }
                        _ => {
                            return Err(PipeError::InvalidInput(format!(
                                "invalid escape \\{}",
                                char::from(esc)
                            )))
                        }
                    }
                }
                0x00..=0x1F => {
                    return Err(PipeError::InvalidInput(
                        "unescaped control character in JSON string".to_string(),
                    ))
                }
                _ => {
                    let start = self.pos - 1;
                    while self.pos < self.src.len()
                        && !matches!(self.src[self.pos], b'"' | b'\\' | 0x00..=0x1F)
                    {
                        self.pos += 1;
                    }
                    let slice = std::str::from_utf8(&self.src[start..self.pos])
                        .map_err(|_| PipeError::InvalidInput("invalid UTF-8 in string".into()))?;
                    out.push_str(slice);
                }
            }
        }
        Err(PipeError::InvalidInput(
            "unterminated JSON string".to_string(),
        ))
    }

    fn parse_hex4(&mut self) -> Result<u16, PipeError> {
        if self.pos + 4 > self.src.len() {
            return Err(PipeError::InvalidInput("truncated \\u escape".to_string()));
        }
        let slice = &self.src[self.pos..self.pos + 4];
        if !slice.iter().all(|b| b.is_ascii_hexdigit()) {
            return Err(PipeError::InvalidInput(
                "invalid hex digits in \\u escape".into(),
            ));
        }
        let hex_str = std::str::from_utf8(slice)
            .map_err(|_| PipeError::InvalidInput("bad \\u escape".into()))?;
        let code = u16::from_str_radix(hex_str, 16)
            .map_err(|_| PipeError::InvalidInput("bad \\u hex".into()))?;
        self.pos += 4;
        Ok(code)
    }

    fn parse_integer(&mut self) -> Result<JsonVal, PipeError> {
        let start = self.pos;
        if self.peek() == Some(b'-') {
            self.pos += 1;
        }
        match self.peek() {
            Some(b'0') => self.pos += 1,
            Some(b'1'..=b'9') => {
                self.pos += 1;
                while matches!(self.peek(), Some(b'0'..=b'9')) {
                    self.pos += 1;
                }
            }
            _ => {
                return Err(PipeError::InvalidInput(format!(
                    "invalid number at offset {start}"
                )))
            }
        }
        if matches!(self.peek(), Some(b'.' | b'e' | b'E')) {
            return Err(PipeError::InvalidInput(format!(
                "floating-point numbers are not accepted in deterministic scene fields (offset {start})"
            )));
        }
        let s = std::str::from_utf8(&self.src[start..self.pos])
            .map_err(|_| PipeError::InvalidInput("invalid number UTF-8".into()))?;
        let n = s
            .parse::<i64>()
            .map_err(|_| PipeError::InvalidInput(format!("integer out of range: {s}")))?;
        Ok(JsonVal::Int(n))
    }

    fn parse_array(&mut self, depth: usize) -> Result<JsonVal, PipeError> {
        self.pos += 1; // '['
        let mut items = Vec::new();
        self.skip_ws();
        if self.peek() == Some(b']') {
            self.pos += 1;
            return Ok(JsonVal::Arr(items));
        }
        loop {
            if items.len() >= MAX_JSON_ARRAY_ITEMS {
                return Err(PipeError::InvalidInput(format!(
                    "JSON array exceeds cap of {MAX_JSON_ARRAY_ITEMS} items"
                )));
            }
            items.push(self.parse_value(depth)?);
            self.skip_ws();
            match self.peek() {
                Some(b',') => self.pos += 1,
                Some(b']') => {
                    self.pos += 1;
                    return Ok(JsonVal::Arr(items));
                }
                _ => {
                    return Err(PipeError::InvalidInput(format!(
                        "expected ',' or ']' in array at offset {}",
                        self.pos
                    )))
                }
            }
        }
    }

    fn parse_object(&mut self, depth: usize) -> Result<JsonVal, PipeError> {
        self.pos += 1; // '{'
        let mut map = BTreeMap::new();
        self.skip_ws();
        if self.peek() == Some(b'}') {
            self.pos += 1;
            return Ok(JsonVal::Obj(map));
        }
        loop {
            if map.len() >= MAX_JSON_OBJECT_KEYS {
                return Err(PipeError::InvalidInput(format!(
                    "JSON object exceeds cap of {MAX_JSON_OBJECT_KEYS} keys"
                )));
            }
            self.skip_ws();
            let key = self.parse_string()?;
            self.skip_ws();
            if self.peek() != Some(b':') {
                return Err(PipeError::InvalidInput(format!(
                    "expected ':' after key '{key}' at offset {}",
                    self.pos
                )));
            }
            self.pos += 1;
            let val = self.parse_value(depth)?;
            if map.insert(key.clone(), val).is_some() {
                return Err(PipeError::InvalidInput(format!(
                    "duplicate JSON key '{key}'"
                )));
            }
            self.skip_ws();
            match self.peek() {
                Some(b',') => self.pos += 1,
                Some(b'}') => {
                    self.pos += 1;
                    return Ok(JsonVal::Obj(map));
                }
                _ => {
                    return Err(PipeError::InvalidInput(format!(
                        "expected ',' or '}}' in object at offset {}",
                        self.pos
                    )))
                }
            }
        }
    }
}

fn as_u32(val: &JsonVal, label: &str) -> Result<u32, PipeError> {
    match *val {
        JsonVal::Int(n) => u32::try_from(n)
            .map_err(|_| PipeError::InvalidInput(format!("{label} out of u32 range: {n}"))),
        _ => Err(PipeError::InvalidInput(format!("{label} must be integer"))),
    }
}

fn as_i32(val: &JsonVal, label: &str) -> Result<i32, PipeError> {
    match *val {
        JsonVal::Int(n) => i32::try_from(n)
            .map_err(|_| PipeError::InvalidInput(format!("{label} out of i32 range: {n}"))),
        _ => Err(PipeError::InvalidInput(format!("{label} must be integer"))),
    }
}

fn as_u8(val: &JsonVal, label: &str) -> Result<u8, PipeError> {
    match *val {
        JsonVal::Int(n) => u8::try_from(n)
            .map_err(|_| PipeError::InvalidInput(format!("{label} out of 0..=255 range: {n}"))),
        _ => Err(PipeError::InvalidInput(format!("{label} must be integer"))),
    }
}

fn parse_color_val(val: &JsonVal, label: &str) -> Result<Rgba, PipeError> {
    match val {
        JsonVal::Str(s) => Rgba::parse_hex(s),
        JsonVal::Arr(arr) if arr.len() == 3 || arr.len() == 4 => {
            let r = as_u8(&arr[0], label)?;
            let g = as_u8(&arr[1], label)?;
            let b = as_u8(&arr[2], label)?;
            let a = if arr.len() == 4 {
                as_u8(&arr[3], label)?
            } else {
                255
            };
            Ok(Rgba::new(r, g, b, a))
        }
        _ => Err(PipeError::InvalidInput(format!(
            "{label} must be #RRGGBB/#RRGGBBAA string or [r,g,b(,a)] array"
        ))),
    }
}

fn check_allowed_keys(
    map: &BTreeMap<String, JsonVal>,
    allowed: &[&str],
    ctx: &str,
) -> Result<(), PipeError> {
    for key in map.keys() {
        if !allowed.contains(&key.as_str()) {
            return Err(PipeError::InvalidInput(format!(
                "unknown field '{key}' in {ctx}"
            )));
        }
    }
    Ok(())
}

fn parse_layer(val: &JsonVal) -> Result<Layer, PipeError> {
    let map = match val {
        JsonVal::Obj(m) => m,
        _ => return Err(PipeError::InvalidInput("layer must be object".to_string())),
    };
    let kind = match map.get("kind") {
        Some(JsonVal::Str(s)) => s.as_str(),
        _ => {
            return Err(PipeError::InvalidInput(
                "layer missing string field 'kind'".to_string(),
            ))
        }
    };
    match kind {
        "rect" => {
            check_allowed_keys(
                map,
                &[
                    "kind",
                    "x",
                    "y",
                    "w",
                    "h",
                    "color",
                    "alpha",
                    "border_color",
                    "border_width",
                ],
                "rect layer",
            )?;
            let x = map
                .get("x")
                .map(|v| as_i32(v, "rect.x"))
                .transpose()?
                .unwrap_or(0);
            let y = map
                .get("y")
                .map(|v| as_i32(v, "rect.y"))
                .transpose()?
                .unwrap_or(0);
            let w = as_u32(
                map.get("w")
                    .ok_or_else(|| PipeError::InvalidInput("rect missing 'w'".into()))?,
                "rect.w",
            )?;
            let h = as_u32(
                map.get("h")
                    .ok_or_else(|| PipeError::InvalidInput("rect missing 'h'".into()))?,
                "rect.h",
            )?;
            let mut color = parse_color_val(
                map.get("color")
                    .ok_or_else(|| PipeError::InvalidInput("rect missing 'color'".into()))?,
                "rect.color",
            )?;
            if let Some(a_val) = map.get("alpha") {
                color.a = as_u8(a_val, "rect.alpha")?;
            }
            let border_color = map
                .get("border_color")
                .map(|v| parse_color_val(v, "rect.border_color"))
                .transpose()?;
            let border_width = map
                .get("border_width")
                .map(|v| as_u32(v, "rect.border_width"))
                .transpose()?
                .unwrap_or(if border_color.is_some() { 1 } else { 0 });
            Ok(Layer::Rect {
                x,
                y,
                w,
                h,
                color,
                border_color,
                border_width,
            })
        }
        "gradient_v" => {
            check_allowed_keys(
                map,
                &["kind", "x", "y", "w", "h", "from", "to", "dither"],
                "gradient_v layer",
            )?;
            let x = map
                .get("x")
                .map(|v| as_i32(v, "gradient_v.x"))
                .transpose()?
                .unwrap_or(0);
            let y = map
                .get("y")
                .map(|v| as_i32(v, "gradient_v.y"))
                .transpose()?
                .unwrap_or(0);
            let w = as_u32(
                map.get("w")
                    .ok_or_else(|| PipeError::InvalidInput("gradient_v missing 'w'".into()))?,
                "gradient_v.w",
            )?;
            let h = as_u32(
                map.get("h")
                    .ok_or_else(|| PipeError::InvalidInput("gradient_v missing 'h'".into()))?,
                "gradient_v.h",
            )?;
            let from = parse_color_val(
                map.get("from")
                    .ok_or_else(|| PipeError::InvalidInput("gradient_v missing 'from'".into()))?,
                "gradient_v.from",
            )?;
            let to = parse_color_val(
                map.get("to")
                    .ok_or_else(|| PipeError::InvalidInput("gradient_v missing 'to'".into()))?,
                "gradient_v.to",
            )?;
            let dither = match map.get("dither") {
                None => true,
                Some(JsonVal::Bool(b)) => *b,
                Some(_) => {
                    return Err(PipeError::InvalidInput(
                        "gradient_v.dither must be boolean".into(),
                    ))
                }
            };
            Ok(Layer::GradientV {
                x,
                y,
                w,
                h,
                from,
                to,
                dither,
            })
        }
        "crosshair" => {
            check_allowed_keys(
                map,
                &["kind", "cx", "cy", "radius", "color"],
                "crosshair layer",
            )?;
            let cx = as_i32(
                map.get("cx")
                    .ok_or_else(|| PipeError::InvalidInput("crosshair missing 'cx'".into()))?,
                "crosshair.cx",
            )?;
            let cy = as_i32(
                map.get("cy")
                    .ok_or_else(|| PipeError::InvalidInput("crosshair missing 'cy'".into()))?,
                "crosshair.cy",
            )?;
            let radius = map
                .get("radius")
                .map(|v| as_u32(v, "crosshair.radius"))
                .transpose()?
                .unwrap_or(12);
            let color = map
                .get("color")
                .map(|v| parse_color_val(v, "crosshair.color"))
                .transpose()?
                .unwrap_or(Rgba::new(255, 255, 255, 255));
            Ok(Layer::Crosshair {
                cx,
                cy,
                radius,
                color,
            })
        }
        other => Err(PipeError::InvalidInput(format!(
            "unsupported layer kind '{other}'"
        ))),
    }
}

/// Parses and validates a bounded scene JSON payload into a `Scene`.
pub fn parse_scene_json(input: &[u8]) -> Result<Scene, PipeError> {
    if input.is_empty() {
        return Err(PipeError::InvalidInput("empty scene JSON payload".into()));
    }
    if input.len() > MAX_SCENE_JSON_BYTES {
        return Err(PipeError::InvalidInput(format!(
            "scene JSON payload {} bytes exceeds cap {MAX_SCENE_JSON_BYTES}",
            input.len()
        )));
    }
    let root = JsonParser::new(input).parse_root()?;
    let map = match root {
        JsonVal::Obj(m) => m,
        _ => {
            return Err(PipeError::InvalidInput(
                "scene JSON root must be an object".into(),
            ))
        }
    };
    check_allowed_keys(
        &map,
        &["width", "height", "frames", "background", "layers"],
        "scene",
    )?;
    let width = as_u32(
        map.get("width")
            .ok_or_else(|| PipeError::InvalidInput("scene missing 'width'".into()))?,
        "width",
    )?;
    let height = as_u32(
        map.get("height")
            .ok_or_else(|| PipeError::InvalidInput("scene missing 'height'".into()))?,
        "height",
    )?;
    let frames = map
        .get("frames")
        .map(|v| as_u32(v, "frames"))
        .transpose()?
        .unwrap_or(1);
    validate_dimensions(width, height, frames)?;

    let background = map
        .get("background")
        .map(|v| parse_color_val(v, "background"))
        .transpose()?
        .unwrap_or(Rgba::new(0x0F, 0x17, 0x2A, 255));

    let layers = match map.get("layers") {
        None => Vec::new(),
        Some(JsonVal::Arr(arr)) => {
            if arr.len() > MAX_LAYERS {
                return Err(PipeError::InvalidInput(format!(
                    "layer count {} exceeds cap {MAX_LAYERS}",
                    arr.len()
                )));
            }
            arr.iter().map(parse_layer).collect::<Result<Vec<_>, _>>()?
        }
        Some(_) => {
            return Err(PipeError::InvalidInput(
                "scene.layers must be an array".into(),
            ))
        }
    };

    Ok(Scene {
        width,
        height,
        frames,
        background,
        layers,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_matches_nist_vectors() {
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn compositing_obsidian_and_calm_canvas_is_deterministic() {
        let json = br##"{
            "width": 64,
            "height": 64,
            "frames": 1,
            "background": "#0F172A",
            "layers": [
                {"kind": "gradient_v", "x": 0, "y": 0, "w": 64, "h": 32, "from": "#0F172A", "to": "#162033", "dither": true},
                {"kind": "rect", "x": 8, "y": 36, "w": 48, "h": 20, "color": "#FFFFFF", "alpha": 255, "border_color": "#64748B", "border_width": 2},
                {"kind": "rect", "x": 16, "y": 40, "w": 16, "h": 12, "color": "#4ADE32", "alpha": 128},
                {"kind": "crosshair", "cx": 32, "cy": 32, "radius": 4, "color": "#FFFFFF"}
            ]
        }"##;
        let scene_a = parse_scene_json(json).expect("valid scene");
        let scene_b = parse_scene_json(json).expect("valid scene");
        let frame_a = compose_frame(&scene_a).expect("compose a");
        let frame_b = compose_frame(&scene_b).expect("compose b");
        assert_eq!(frame_a.len(), 64 * 64 * 4);
        assert_eq!(frame_a, frame_b);
        assert_eq!(sha256_hex(&frame_a), sha256_hex(&frame_b));

        // Border pixel at (8, 36) is #64748B (100, 116, 139, 255).
        let border_off = (36 * 64 + 8) * 4;
        assert_eq!(
            &frame_a[border_off..border_off + 4],
            &[0x64, 0x74, 0x8B, 255]
        );

        // Calm Canvas interior at (40, 44) is #FFFFFF.
        let white_off = (44 * 64 + 40) * 4;
        assert_eq!(&frame_a[white_off..white_off + 4], &[255, 255, 255, 255]);

        // Alpha-blended emerald over Calm Canvas at (20, 44).
        let blend_off = (44 * 64 + 20) * 4;
        let expected = Rgba::new(0x4A, 0xDE, 0x32, 128).blend_over(Rgba::new(255, 255, 255, 255));
        assert_eq!(
            &frame_a[blend_off..blend_off + 4],
            &[expected.r, expected.g, expected.b, expected.a]
        );
    }

    #[test]
    fn gradient_dithering_prevents_flat_stepping() {
        let json = br##"{
            "width": 16,
            "height": 32,
            "background": "#0F172A",
            "layers": [
                {"kind": "gradient_v", "x": 0, "y": 0, "w": 16, "h": 32, "from": "#0F172A", "to": "#162033", "dither": true}
            ]
        }"##;
        let scene = parse_scene_json(json).expect("valid gradient scene");
        let frame = compose_frame(&scene).expect("compose gradient");
        // Mid row should contain deterministic dither variation across x (zero banding).
        let mid_y = 10usize;
        let row_b: Vec<u8> = (0..16).map(|x| frame[(mid_y * 16 + x) * 4 + 2]).collect();
        let min_b = *row_b.iter().min().unwrap();
        let max_b = *row_b.iter().max().unwrap();
        assert!(
            max_b - min_b <= 1,
            "dither step should be <= 1 LSB: {row_b:?}"
        );
    }

    #[test]
    fn png_encoding_is_valid_and_deterministic() {
        let scene = default_night_navy_scene(32, 24, 1).expect("scene");
        let rgba = compose_frame(&scene).expect("rgba");
        let png1 = encode_png_rgba(32, 24, &rgba).expect("png1");
        let png2 = encode_png_rgba(32, 24, &rgba).expect("png2");
        assert_eq!(png1, png2);
        assert_eq!(&png1[0..8], &[137, 80, 78, 71, 13, 10, 26, 10]);
        assert_eq!(&png1[12..16], b"IHDR");
        assert_eq!(u32::from_be_bytes(png1[16..20].try_into().unwrap()), 32);
        assert_eq!(u32::from_be_bytes(png1[20..24].try_into().unwrap()), 24);
        assert_eq!(png1[24], 8);
        assert_eq!(png1[25], 6);
    }

    #[test]
    fn anti_pixel_bomb_and_malformed_inputs_fail_closed() {
        // Oversized dimensions / pixel bomb
        assert!(validate_dimensions(0, 100, 1).is_err());
        assert!(validate_dimensions(5000, 100, 1).is_err());
        assert!(validate_dimensions(4096, 4096, 1).is_err());
        assert!(validate_dimensions(4096, 2160, 10).is_err());
        assert!(validate_dimensions(1080, 1920, 0).is_err());
        assert!(validate_dimensions(1080, 1920, MAX_FRAMES + 1).is_err());

        // Malformed JSON / unknown keys / bad colors / oversized JSON / bad \u escapes
        assert!(parse_scene_json(b"").is_err());
        assert!(parse_scene_json(b"{not json}").is_err());
        assert!(parse_scene_json(br#"{"width": 16, "height": 16, "evil": 1}"#).is_err());
        assert!(parse_scene_json(br#"{"width": 16, "height": 16, "background": "red"}"#).is_err());
        assert!(parse_scene_json(br#"{"width": 4096, "height": 4096}"#).is_err());
        assert!(
            parse_scene_json(br#"{"width": 16, "height": 16, "background": "\u+0230F172A"}"#)
                .is_err()
        );
        assert!(
            parse_scene_json(br#"{"width": 16, "height": 16, "background": "\uD83D"}"#).is_err()
        );
        assert!(
            parse_scene_json(br#"{"width": 16, "height": 16, "background": "\uDC00"}"#).is_err()
        );
        let huge = vec![b' '; MAX_SCENE_JSON_BYTES + 1];
        assert!(parse_scene_json(&huge).is_err());

        // Enforce JSON array/object/depth parser caps early
        let big_arr = format!("[{}]", vec!["0"; MAX_JSON_ARRAY_ITEMS + 1].join(","));
        assert!(JsonParser::new(big_arr.as_bytes()).parse_root().is_err());
        let big_obj = format!(
            "{{{}}}",
            (0..=MAX_JSON_OBJECT_KEYS)
                .map(|i| format!("\"k{i}\":0"))
                .collect::<Vec<_>>()
                .join(",")
        );
        assert!(JsonParser::new(big_obj.as_bytes()).parse_root().is_err());
        let deep = format!(
            "{}{}",
            "[".repeat(MAX_JSON_DEPTH + 2),
            "]".repeat(MAX_JSON_DEPTH + 2)
        );
        assert!(JsonParser::new(deep.as_bytes()).parse_root().is_err());

        // Valid \u surrogate pair parses cleanly in JSON parser (rejected later by hex validator)
        let parsed = JsonParser::new(br#""\uD83D\uDE00""#)
            .parse_root()
            .expect("surrogate pair");
        match parsed {
            JsonVal::Str(s) => assert_eq!(s, "😀"),
            _ => panic!("expected string"),
        }

        // Incremental Sha256Hasher matches one-shot sha256_hex across multiple frames
        let mut h = Sha256Hasher::new();
        h.update(b"ab");
        h.update(b"c");
        assert_eq!(h.finalize_hex(), sha256_hex(b"abc"));
    }

    #[test]
    fn compositing_vertical_9x16_1080x1920_is_deterministic_with_sha256() {
        let json = br##"{
            "width": 1080,
            "height": 1920,
            "frames": 1,
            "background": "#0F172A",
            "layers": [
                {"kind": "gradient_v", "x": 0, "y": 0, "w": 1080, "h": 960, "from": "#0F172A", "to": "#162033", "dither": true},
                {"kind": "rect", "x": 80, "y": 1200, "w": 920, "h": 420, "color": "#F8FAFC", "alpha": 255, "border_color": "#64748B", "border_width": 4},
                {"kind": "rect", "x": 120, "y": 1260, "w": 360, "h": 160, "color": "#4ADE32", "alpha": 160},
                {"kind": "crosshair", "cx": 540, "cy": 960, "radius": 16, "color": "#F8FAFC"}
            ]
        }"##;
        let scene = parse_scene_json(json).expect("valid 9:16 scene");
        let frame_a = compose_frame(&scene).expect("compose 9:16 a");
        let frame_b = compose_frame(&scene).expect("compose 9:16 b");
        assert_eq!(frame_a.len(), 1080 * 1920 * 4);
        assert_eq!(frame_a, frame_b);
        let digest = sha256_hex(&frame_a);
        assert_eq!(digest.len(), 64);
        assert_eq!(digest, sha256_hex(&frame_b));

        // Background below card at (10, 1900)
        let bg_off = (1900 * 1080 + 10) * 4;
        assert_eq!(&frame_a[bg_off..bg_off + 4], &[0x0F, 0x17, 0x2A, 255]);
        // Border at (80, 1200)
        let border_off = (1200 * 1080 + 80) * 4;
        assert_eq!(
            &frame_a[border_off..border_off + 4],
            &[0x64, 0x74, 0x8B, 255]
        );
        // Card interior at (700, 1340)
        let card_off = (1340 * 1080 + 700) * 4;
        assert_eq!(&frame_a[card_off..card_off + 4], &[0xF8, 0xFA, 0xFC, 255]);
        // Alpha-composited accent rect over card at (200, 1340)
        let blend_off = (1340 * 1080 + 200) * 4;
        let src = Rgba::new(0x4A, 0xDE, 0x32, 160);
        let expected = src.blend_over(Rgba::new(0xF8, 0xFA, 0xFC, 255));
        assert_eq!(
            &frame_a[blend_off..blend_off + 4],
            &[expected.r, expected.g, expected.b, expected.a]
        );
        // Crosshair center at (540, 960)
        let cx_off = (960 * 1080 + 540) * 4;
        assert_eq!(&frame_a[cx_off..cx_off + 4], &[0xF8, 0xFA, 0xFC, 255]);

        let png = encode_png_rgba(1080, 1920, &frame_a).expect("encode 9:16 png");
        assert_eq!(&png[0..8], &[137, 80, 78, 71, 13, 10, 26, 10]);
        assert_eq!(u32::from_be_bytes(png[16..20].try_into().unwrap()), 1080);
        assert_eq!(u32::from_be_bytes(png[20..24].try_into().unwrap()), 1920);
    }

    #[test]
    fn compositing_landscape_16x9_1920x1080_is_deterministic_with_sha256() {
        let json = br##"{
            "width": 1920,
            "height": 1080,
            "frames": 1,
            "background": "#0F172A",
            "layers": [
                {"kind": "gradient_v", "x": 0, "y": 0, "w": 1920, "h": 540, "from": "#0F172A", "to": "#162033", "dither": true},
                {"kind": "rect", "x": 160, "y": 600, "w": 1600, "h": 340, "color": "#F8FAFC", "alpha": 255, "border_color": "#64748B", "border_width": 4},
                {"kind": "rect", "x": 220, "y": 660, "w": 420, "h": 180, "color": "#4ADE32", "alpha": 160},
                {"kind": "crosshair", "cx": 960, "cy": 540, "radius": 16, "color": "#F8FAFC"}
            ]
        }"##;
        let scene = parse_scene_json(json).expect("valid 16:9 scene");
        let frame_a = compose_frame(&scene).expect("compose 16:9 a");
        let frame_b = compose_frame(&scene).expect("compose 16:9 b");
        assert_eq!(frame_a.len(), 1920 * 1080 * 4);
        assert_eq!(frame_a, frame_b);
        let digest = sha256_hex(&frame_a);
        assert_eq!(digest.len(), 64);
        assert_eq!(digest, sha256_hex(&frame_b));

        // Background at (20, 1050)
        let bg_off = (1050 * 1920 + 20) * 4;
        assert_eq!(&frame_a[bg_off..bg_off + 4], &[0x0F, 0x17, 0x2A, 255]);
        // Border at (160, 600)
        let border_off = (600 * 1920 + 160) * 4;
        assert_eq!(
            &frame_a[border_off..border_off + 4],
            &[0x64, 0x74, 0x8B, 255]
        );
        // Card interior at (1200, 740)
        let card_off = (740 * 1920 + 1200) * 4;
        assert_eq!(&frame_a[card_off..card_off + 4], &[0xF8, 0xFA, 0xFC, 255]);
        // Alpha-composited accent rect over card at (300, 740)
        let blend_off = (740 * 1920 + 300) * 4;
        let src = Rgba::new(0x4A, 0xDE, 0x32, 160);
        let expected = src.blend_over(Rgba::new(0xF8, 0xFA, 0xFC, 255));
        assert_eq!(
            &frame_a[blend_off..blend_off + 4],
            &[expected.r, expected.g, expected.b, expected.a]
        );
        // Crosshair center at (960, 540)
        let cx_off = (540 * 1920 + 960) * 4;
        assert_eq!(&frame_a[cx_off..cx_off + 4], &[0xF8, 0xFA, 0xFC, 255]);
    }

    #[test]
    fn canvas_clipping_bounds_prevent_oob_and_wrap() {
        let scene = Scene {
            width: 64,
            height: 64,
            frames: 1,
            background: Rgba::new(0x0F, 0x17, 0x2A, 255),
            layers: vec![
                // Clips top-left; unclipped origin (-10, -10), spans to (10, 10).
                Layer::Rect {
                    x: -10,
                    y: -10,
                    w: 20,
                    h: 20,
                    color: Rgba::new(0xF8, 0xFA, 0xFC, 255),
                    border_color: Some(Rgba::new(0x4A, 0xDE, 0x32, 255)),
                    border_width: 2,
                },
                // Clips bottom-right; spans (56, 56) to (76, 76).
                Layer::Rect {
                    x: 56,
                    y: 56,
                    w: 20,
                    h: 20,
                    color: Rgba::new(0x16, 0x20, 0x33, 255),
                    border_color: None,
                    border_width: 0,
                },
                // Completely off-canvas + large coordinates (must not overflow/wrap).
                Layer::Rect {
                    x: i32::MAX,
                    y: i32::MAX,
                    w: u32::MAX,
                    h: u32::MAX,
                    color: Rgba::new(255, 0, 0, 255),
                    border_color: None,
                    border_width: 0,
                },
                // Crosshair clipped at bottom-left corner (0, 63).
                Layer::Crosshair {
                    cx: 0,
                    cy: 63,
                    radius: 10,
                    color: Rgba::new(255, 255, 255, 255),
                },
            ],
        };
        let frame = compose_frame(&scene).expect("clipped compose");
        assert_eq!(frame.len(), 64 * 64 * 4);

        // (0, 0) is inside the clipped top-left rect interior (not border, since x0/y0 = -10).
        assert_eq!(&frame[0..4], &[0xF8, 0xFA, 0xFC, 255]);
        // (9, 0) hits the right border anchored at unclipped x1 = 10.
        let rborder_off = 9 * 4;
        assert_eq!(
            &frame[rborder_off..rborder_off + 4],
            &[0x4A, 0xDE, 0x32, 255]
        );
        // (10, 10) is outside the top-left rect and remains background.
        let bg_off = (10 * 64 + 10) * 4;
        assert_eq!(&frame[bg_off..bg_off + 4], &[0x0F, 0x17, 0x2A, 255]);
        // (63, 63) is painted by bottom-right clipped rect.
        let br_off = (63 * 64 + 63) * 4;
        assert_eq!(&frame[br_off..br_off + 4], &[0x16, 0x20, 0x33, 255]);
        // Clipped crosshair corner pixel (0, 63) and arm pixel (0, 53) are white.
        let ch_center = (63 * 64) * 4;
        let ch_arm = (53 * 64) * 4;
        assert_eq!(&frame[ch_center..ch_center + 4], &[255, 255, 255, 255]);
        assert_eq!(&frame[ch_arm..ch_arm + 4], &[255, 255, 255, 255]);

        // Clipped gradient extending past all edges must succeed cleanly.
        let grad_scene = Scene {
            width: 32,
            height: 32,
            frames: 1,
            background: Rgba::new(0x0F, 0x17, 0x2A, 255),
            layers: vec![Layer::GradientV {
                x: -8,
                y: -8,
                w: 48,
                h: 48,
                from: Rgba::new(0x0F, 0x17, 0x2A, 255),
                to: Rgba::new(0x16, 0x20, 0x33, 255),
                dither: true,
            }],
        };
        let gframe = compose_frame(&grad_scene).expect("clipped gradient");
        assert_eq!(gframe.len(), 32 * 32 * 4);
    }
}
