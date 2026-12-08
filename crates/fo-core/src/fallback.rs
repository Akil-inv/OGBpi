//! The fallback screen (S16): drawn by fo-health, in Rust, when the screen app
//! has failed. It shows the backup result (green / red / running) and that the
//! screen app failed, so the SAFE TO FORMAT signal is never lost.
//!
//! Draws straight to the framebuffers (the small screen and HDMI), with the
//! Inter glyphs in `fallback_font`.

use std::fs;
use std::os::unix::fs::FileExt;
use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::fallback_font::{Font, BIG, SMALL};

pub const W: usize = 480;
pub const H: usize = 320;

type Rgb = (u8, u8, u8);
const BG: Rgb = (12, 15, 20);
const GREEN_BG: Rgb = (8, 74, 40);
const RED_BG: Rgb = (96, 16, 20);
const AMBER_PANE: Rgb = (84, 58, 10);
const TEXT: Rgb = (240, 244, 248);
const SOFT: Rgb = (200, 210, 220);
const AMBER: Rgb = (245, 158, 11);
const AMBER_SOFT: Rgb = (235, 210, 160);
const BLUE_BG: Rgb = (14, 34, 66);

pub struct Frame {
    pub px: Vec<Rgb>,
}

impl Frame {
    pub fn new(bg: Rgb) -> Frame {
        Frame { px: vec![bg; W * H] }
    }

    pub fn rect(&mut self, x0: usize, y0: usize, x1: usize, y1: usize, c: Rgb) {
        for y in y0.min(H)..y1.min(H) {
            for x in x0.min(W)..x1.min(W) {
                self.px[y * W + x] = c;
            }
        }
    }

    /// Draw text with its top at `y`; returns the width. Non-ASCII shows as '?'.
    pub fn text(&mut self, x: i32, y: i32, s: &str, f: &Font, c: Rgb) -> i32 {
        let mut pen = x;
        for ch in s.chars() {
            let code = if (' '..='~').contains(&ch) {
                ch as usize
            } else {
                '?' as usize
            };
            let g = &f.glyphs[code - 32];
            if g.h > 0 {
                for gy in 0..g.h as i32 {
                    for gx in 0..g.w as i32 {
                        let a = f.data[g.off + (gy * g.w as i32 + gx) as usize] as u32;
                        let (px, py) = (pen + g.x + gx, y + g.y + gy);
                        if a == 0 || px < 0 || py < 0 || px >= W as i32 || py >= H as i32 {
                            continue;
                        }
                        let d = &mut self.px[py as usize * W + px as usize];
                        let mix = |b: u8, t: u8| ((b as u32 * (255 - a) + t as u32 * a) / 255) as u8;
                        *d = (mix(d.0, c.0), mix(d.1, c.1), mix(d.2, c.2));
                    }
                }
            }
            pen += g.adv;
            if pen > W as i32 {
                break;
            }
        }
        pen - x
    }
}

fn gb(n: u64) -> String {
    if n >= 1_000_000_000_000 {
        format!("{:.1} TB", n as f64 / 1e12)
    } else {
        format!("{:.1} GB", n as f64 / 1e9)
    }
}

/// Compose S16 from status.json and the screen app's failure reason.
pub fn compose(status: Option<&Value>, reason: &str) -> Frame {
    let none = Value::Null;
    let st = status.unwrap_or(&none);
    let run = &st["run"];
    let last = &st["last"][0];
    let (bg, head, line): (Rgb, String, String) = if st["questions"].as_array().is_some_and(|q| !q.is_empty()) {
        let q = &st["questions"][0];
        (
            BLUE_BG,
            "A DISK NEEDS AN ANSWER".into(),
            format!(
                "{} ({}): nothing is written until answered",
                q["label"].as_str().unwrap_or("disk"),
                gb(q["size"].as_u64().unwrap_or(0))
            ),
        )
    } else if !run.is_null() {
        let total = run["bytes_to_copy"].as_u64().unwrap_or(0).max(1);
        let pct = 100 * run["verified_bytes"].as_u64().unwrap_or(0) / total;
        let what = if run["kind"] == "reverify" {
            "RE-VERIFYING"
        } else {
            "BACKUP RUNNING"
        };
        let card_done = if run["phase"] == "card_done" {
            " - card done, remove it"
        } else {
            ""
        };
        (
            BG,
            format!("{what} {pct}%"),
            format!("{}{card_done}", run["label"].as_str().unwrap_or("card")),
        )
    } else if !last.is_null() {
        let label = last["label"].as_str().unwrap_or("card");
        let o = &last["outcome"];
        let counts = if o.is_null() {
            last["refused"].as_str().unwrap_or("").to_string()
        } else {
            format!(
                "{label} - {} files - {} new - {} failed",
                o["files_on_card"],
                o["copied"],
                o["failed"].as_array().map(|a| a.len()).unwrap_or(0) as u64 + o["recon_left"].as_u64().unwrap_or(0)
            )
        };
        match last["verdict"].as_str() {
            Some("Green") => (GREEN_BG, "VERIFIED - SAFE TO FORMAT".into(), counts),
            Some("Red") => (RED_BG, "FAILED - DO NOT FORMAT".into(), counts),
            _ => (BG, "NOT FINISHED - DO NOT FORMAT".into(), counts),
        }
    } else {
        let v = if st["vault"].is_null() {
            "No vault connected"
        } else {
            "Insert a card"
        };
        (BG, "READY".into(), v.into())
    };
    let mut f = Frame::new(bg);
    f.text(16, 12, "FALLBACK SCREEN", &SMALL, SOFT);
    f.text(16, 40, &head, &BIG, TEXT);
    f.text(16, 82, &line, &SMALL, TEXT);
    if let Some(v) = st["vault"].as_object() {
        let free = v.get("usable").and_then(|x| x.as_u64()).unwrap_or(0);
        f.text(16, 108, &format!("Vault: {} free", gb(free)), &SMALL, SOFT);
    }
    f.rect(16, 200, W - 16, 304, AMBER_PANE);
    f.text(28, 210, "Screen app failed", &BIG, AMBER);
    let reason: String = reason.chars().take(60).collect();
    f.text(28, 248, &reason, &SMALL, AMBER_SOFT);
    f.text(28, 272, "Backups keep working - see health page", &SMALL, AMBER_SOFT);
    f
}

/// Framebuffers to draw on: every /dev/fb*.
pub fn framebuffers() -> Vec<PathBuf> {
    let mut v: Vec<PathBuf> = fs::read_dir("/dev")
        .map(|d| {
            d.flatten()
                .map(|e| e.path())
                .filter(|p| p.file_name().is_some_and(|n| n.to_string_lossy().starts_with("fb")))
                .collect()
        })
        .unwrap_or_default();
    v.sort();
    v
}

/// Write the frame to one framebuffer, scaled to fit (nearest pixel).
pub fn show(dev: &Path, frame: &Frame) -> std::io::Result<()> {
    let name = dev.file_name().unwrap_or_default().to_string_lossy().into_owned();
    let sys = Path::new("/sys/class/graphics").join(&name);
    let rd = |f: &str| fs::read_to_string(sys.join(f)).unwrap_or_default().trim().to_string();
    let size: Vec<usize> = rd("virtual_size").split(',').filter_map(|x| x.parse().ok()).collect();
    let bpp: usize = rd("bits_per_pixel").parse().unwrap_or(0);
    let stride: usize = rd("stride").parse().unwrap_or(0);
    if size.len() != 2 || !(bpp == 16 || bpp == 32) || stride == 0 {
        return Err(std::io::Error::other("unsupported framebuffer"));
    }
    let (fw, fh) = (size[0], size[1]);
    // Portrait panel: rotate.
    let rotate = fw == H && fh == W;
    let (sw, sh) = if rotate { (H, W) } else { (W, H) };
    let scale = (fw as f64 / sw as f64).min(fh as f64 / sh as f64);
    let (ox, oy) = (
        (fw as f64 - sw as f64 * scale) / 2.0,
        (fh as f64 - sh as f64 * scale) / 2.0,
    );
    let file = fs::OpenOptions::new().write(true).open(dev)?;
    let mut row = vec![0u8; stride];
    for y in 0..fh {
        row.iter_mut().for_each(|b| *b = 0);
        for x in 0..fw {
            let (sx, sy) = ((x as f64 - ox) / scale, (y as f64 - oy) / scale);
            if sx < 0.0 || sy < 0.0 || sx >= sw as f64 || sy >= sh as f64 {
                continue;
            }
            let (sx, sy) = (sx as usize, sy as usize);
            let (px, py) = if rotate { (sy, H - 1 - sx) } else { (sx, sy) };
            let (r, g, b) = frame.px[py.min(H - 1) * W + px.min(W - 1)];
            if bpp == 16 {
                let v: u16 = ((r as u16 & 0xF8) << 8) | ((g as u16 & 0xFC) << 3) | (b as u16 >> 3);
                row[x * 2..x * 2 + 2].copy_from_slice(&v.to_le_bytes());
            } else {
                row[x * 4..x * 4 + 4].copy_from_slice(&[b, g, r, 0]);
            }
        }
        file.write_all_at(&row, (y * stride) as u64)?;
    }
    Ok(())
}

/// Save as a binary PPM (tests and the health page).
pub fn to_ppm(frame: &Frame) -> Vec<u8> {
    let mut v = format!("P6\n{W} {H}\n255\n").into_bytes();
    for (r, g, b) in &frame.px {
        v.extend_from_slice(&[*r, *g, *b]);
    }
    v
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn green_verdict_is_green_with_text() {
        let st = json!({"last": [{"label": "NIKON Z 8", "verdict": "Green",
            "outcome": {"files_on_card": 412, "copied": 412, "failed": [], "recon_left": 0}}]});
        let f = compose(Some(&st), "no heartbeat");
        assert_eq!(f.px[5 * W + 470], GREEN_BG);
        // Some text pixels were drawn in the head line.
        assert!(f.px[40 * W..70 * W].iter().any(|p| p.0 > 200 && p.1 > 200));
        let _ = to_ppm(&f);
    }

    #[test]
    fn red_and_running() {
        let st = json!({"last": [{"label": "X", "verdict": "Red", "outcome": null, "refused": "vault full"}]});
        assert_eq!(compose(Some(&st), "x").px[0], RED_BG);
        let st = json!({"run": {"kind": "backup", "bytes_to_copy": 100, "verified_bytes": 50, "label": "X"}});
        assert_eq!(compose(Some(&st), "x").px[0], BG);
        assert_eq!(compose(None, "x").px[0], BG);
    }
}
