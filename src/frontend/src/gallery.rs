//! Decode only the current screenshot viewport. A new range cancels old work.
use crate::MainWindow;
use slint::{ComponentHandle, Model};
use std::sync::{
    atomic::{AtomicU64, Ordering},
    Arc,
};
use tokio::runtime::Handle;

fn decode(path: &str, edge: u32) -> Option<image::RgbaImage> {
    let reader = image::ImageReader::open(path)
        .ok()?
        .with_guessed_format()
        .ok()?;
    let mut img = reader.decode().ok()?;
    if img.width().max(img.height()) > edge {
        img = img.thumbnail(edge, edge);
    }
    Some(img.into_rgba8())
}

pub fn wire(window: &MainWindow, runtime: Handle) {
    let epoch = Arc::new(AtomicU64::new(0));
    let gate = Arc::new(tokio::sync::Semaphore::new(1));
    let weak = window.as_weak();
    let mut_previous = std::cell::RefCell::new(0usize..0);
    window.on_request_previews(move |first, end| {
        let Some(w) = weak.upgrade() else { return };
        if w.get_suspended_ui() { return; }
        let model = w.get_screenshots();
        let revision = w.get_gallery_revision();
        let range = first.max(0) as usize..(end.max(0) as usize).min(model.row_count());
        let epoch = epoch.clone();
        let ticket = epoch.fetch_add(1, Ordering::SeqCst) + 1;
        for i in mut_previous.replace(range.clone()) {
            if !range.contains(&i) {
                if let Some(mut item) = model.row_data(i) {
                    item.preview = Default::default();
                    item.resolved = false;
                    model.set_row_data(i, item);
                }
            }
        }
        let jobs: Vec<_> = range
            .filter_map(|i| {
                let item = model.row_data(i)?;
                (!item.resolved).then(|| (i, item.path.to_string()))
            })
            .collect();
        if jobs.is_empty() {
            return;
        }
        let weak = weak.clone();
        let gate = gate.clone();
        let edge = if w.get_low_memory() { 256 } else { 384 };
        runtime.spawn(async move {
            let Ok(_permit) = gate.acquire().await else {
                return;
            };
            for (index, path) in jobs {
                if epoch.load(Ordering::SeqCst) != ticket {
                    break;
                }
                let pixels = tokio::task::spawn_blocking(move || decode(&path, edge))
                    .await
                    .ok()
                    .flatten();
                let current = epoch.clone();
                let _ = weak.upgrade_in_event_loop(move |w| {
                    if current.load(Ordering::SeqCst) != ticket
                        || revision != w.get_gallery_revision()
                        || w.get_current_tab() != "Screenshots"
                        || w.get_suspended_ui()
                    {
                        return;
                    }
                    let model = w.get_screenshots();
                    if let Some(mut row) = model.row_data(index) {
                        if let Some(rgba) = pixels {
                            let mut buf = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::new(
                                rgba.width(),
                                rgba.height(),
                            );
                            buf.make_mut_bytes().copy_from_slice(rgba.as_raw());
                            row.preview = slint::Image::from_rgba8(buf);
                        }
                        row.resolved = true;
                        model.set_row_data(index, row);
                    }
                });
            }
        });
    });
}
