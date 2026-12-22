//! Deterministic Night Navy RGBA plate writer. CPU only. No GPU device is opened.
use std::env;
use std::io::{self, Write};

fn main() {
    let args: Vec<String> = env::args().collect();
    let width: usize = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(1080);
    let height: usize = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(1920);
    let frames: usize = args.get(3).and_then(|s| s.parse().ok()).unwrap_or(1);
    let mut frame = vec![0u8; width * height * 4];
    for px in frame.chunks_exact_mut(4) {
        px[0] = 0x0B;
        px[1] = 0x10;
        px[2] = 0x20;
        px[3] = 255;
    }
    let cx = width / 2;
    let cy = height / 2;
    let put = |buf: &mut [u8], x: usize, y: usize| {
        if x < width && y < height {
            let o = (y * width + x) * 4;
            buf[o] = 255;
            buf[o + 1] = 255;
            buf[o + 2] = 255;
            buf[o + 3] = 255;
        }
    };
    for d in 0..25 {
        let dx = d as isize - 12;
        let x = (cx as isize + dx) as usize;
        let y = (cy as isize + dx) as usize;
        put(&mut frame, x, cy);
        put(&mut frame, cx, y);
    }
    let slot_y = height.saturating_sub(280);
    for y in slot_y..(slot_y + 96).min(height) {
        for x in 80..width.saturating_sub(80) {
            let o = (y * width + x) * 4;
            frame[o] = 18;
            frame[o + 1] = 24;
            frame[o + 2] = 48;
            frame[o + 3] = 255;
        }
    }
    let mut out = io::stdout().lock();
    for _ in 0..frames {
        out.write_all(&frame).expect("stdout");
    }
}
