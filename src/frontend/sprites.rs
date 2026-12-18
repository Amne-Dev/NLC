use image::codecs::gif::GifDecoder;
use image::AnimationDecoder;
use image::{imageops, RgbaImage};
use std::fs::File;
use std::io::BufReader;
use std::io::Write;
use std::path::Path;

pub fn generate() {
    let out = std::env::var_os("OUT_DIR").unwrap();
    for (name, source, height) in [
        (
            "golem",
            "loading/Copper_golem_take_item_fail_JE1_BE1.gif",
            72,
        ),
        ("allay", "walking/Allay_Fly.gif", 36),
        ("rabbit", "walking/Baby_white_rabbit_move.gif", 34),
        ("bee", "walking/Bee_JE1.gif", 34),
        (
            "splotched",
            "walking/Baby_white_splotched_rabbit_move.gif",
            34,
        ),
    ] {
        let path = Path::new("../../assets").join(source);
        println!("cargo:rerun-if-changed={}", path.display());
        let target = Path::new(&out).join(format!("{name}.rgba"));
        bake(&path, height, &target).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    }
}

// One shared crop across all frames keeps the sprite stationary during playback.
fn bake(path: &Path, target_height: u32, output: &Path) -> std::io::Result<()> {
    let file = File::open(path).expect("open sprite source");
    let reader = BufReader::new(file);
    let decoder = GifDecoder::new(reader).expect("invalid GIF");
    let raw_frames = decoder
        .into_frames()
        .collect_frames()
        .expect("decode sprite frames");
    assert!(!raw_frames.is_empty());

    // Default frame delay fallback: 50ms
    let (num, denom) = raw_frames[0].delay().numer_denom_ms();
    let delay_ms = if denom == 0 || num == 0 {
        50
    } else {
        num / denom
    };

    // Compute union bounding box of non-transparent pixels across all frames
    let mut min_x = u32::MAX;
    let mut min_y = u32::MAX;
    let mut max_x = 0u32;
    let mut max_y = 0u32;
    let mut has_content = false;

    let rgba_frames: Vec<RgbaImage> = raw_frames.into_iter().map(|f| f.into_buffer()).collect();

    for frame in &rgba_frames {
        let (w, h) = frame.dimensions();
        for y in 0..h {
            for x in 0..w {
                if frame.get_pixel(x, y)[3] > 10 {
                    has_content = true;
                    if x < min_x {
                        min_x = x;
                    }
                    if x > max_x {
                        max_x = x;
                    }
                    if y < min_y {
                        min_y = y;
                    }
                    if y > max_y {
                        max_y = y;
                    }
                }
            }
        }
    }

    let (first_w, first_h) = rgba_frames[0].dimensions();
    let (crop_x, crop_y, crop_w, crop_h) = if has_content && max_x >= min_x && max_y >= min_y {
        (
            min_x,
            min_y,
            (max_x - min_x + 1).max(1),
            (max_y - min_y + 1).max(1),
        )
    } else {
        (0, 0, first_w, first_h)
    };

    let aspect = crop_w as f32 / crop_h as f32;
    let scaled_w = (target_height as f32 * aspect).round().max(1.0) as u32;

    // The binary embeds a little-endian width, height and delay followed by RGBA frames.
    let mut out = std::io::BufWriter::new(File::create(output)?);
    for value in [scaled_w, target_height, delay_ms.max(20)] {
        out.write_all(&value.to_le_bytes())?;
    }
    for frame in rgba_frames {
        let cropped = imageops::crop_imm(&frame, crop_x, crop_y, crop_w, crop_h);
        let scaled = imageops::resize(
            &*cropped,
            scaled_w,
            target_height,
            imageops::FilterType::Nearest,
        );
        out.write_all(scaled.as_raw())?;
    }
    out.flush()
}
