use crate::{apply_gui_scale_to_window, ipc, paths, push_toast, MainWindow};
use serde::{Deserialize, Serialize};
use slint::winit_030::WinitWindowAccessor;
use slint::{ComponentHandle, PhysicalPosition, PhysicalSize, Timer, TimerMode};
use std::{cell::Cell, fs, time::Duration};

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Serialize)]
struct Geometry {
    width: u32,
    height: u32,
    x: Option<i32>,
    y: Option<i32>,
    maximized: bool,
}

thread_local! {
    static LAST: Cell<Option<Geometry>> = const { Cell::new(None) };
    static SUSPENDED: Cell<bool> = const { Cell::new(false) };
}

fn load(name: &str) -> Option<Vec<u8>> {
    fs::read(paths::get_config_path().with_file_name(name)).ok()
}

fn save(name: &str, bytes: &[u8]) -> std::io::Result<()> {
    let file = paths::get_config_path().with_file_name(name);
    if let Some(dir) = file.parent() {
        fs::create_dir_all(dir)?;
    }
    let tmp = file.with_extension(format!("{}.tmp", std::process::id()));
    fs::write(&tmp, bytes)?;
    fs::rename(tmp, file)
}

pub fn scale() -> Option<String> {
    let scale = String::from_utf8(load("gui-scale")?).ok()?;
    matches!(scale.as_str(), "100%" | "125%" | "150%").then_some(scale)
}

pub fn save_scale(win: &MainWindow, scale: &str) {
    if matches!(scale, "100%" | "125%" | "150%") && save("gui-scale", scale.as_bytes()).is_err() {
        push_toast(
            win,
            "scale-save",
            "GUI Scale",
            "Unable to save GUI scale.",
            "failed",
        );
    }
}

fn apply(win: &MainWindow, geometry: Geometry) {
    let w = win.window();
    let monitor = w.with_winit_window(|native| {
        native.available_monitors().find(|monitor| {
            let p = monitor.position();
            let size = monitor.size();
            matches!((geometry.x, geometry.y), (Some(x), Some(y))
                if i64::from(x) >= i64::from(p.x) && i64::from(x) < i64::from(p.x) + i64::from(size.width)
                && i64::from(y) >= i64::from(p.y) && i64::from(y) < i64::from(p.y) + i64::from(size.height))
        }).or_else(|| native.current_monitor())
    }).flatten();
    let limit = monitor
        .as_ref()
        .map(|m| m.size())
        .unwrap_or(slint::winit_030::winit::dpi::PhysicalSize::new(8192, 8192));
    w.set_maximized(false);
    w.set_size(PhysicalSize::new(
        geometry.width.clamp(320, 8192).min(limit.width),
        geometry.height.clamp(240, 8192).min(limit.height),
    ));
    if let (Some(x), Some(y), Some(monitor)) = (geometry.x, geometry.y, monitor) {
        let p = monitor.position();
        let size = monitor.size();
        if x >= p.x
            && y >= p.y
            && i64::from(x) < i64::from(p.x) + i64::from(size.width)
            && i64::from(y) < i64::from(p.y) + i64::from(size.height)
        {
            w.set_position(PhysicalPosition::new(x, y));
        } else {
            w.set_position(PhysicalPosition::new(p.x + 24, p.y + 24));
        }
    }
    w.set_maximized(geometry.maximized);
}

pub fn restore(win: &MainWindow) {
    let saved = load("window-geometry.json").and_then(|data| serde_json::from_slice(&data).ok());
    LAST.set(saved);
    if let Some(geometry) = saved {
        apply(win, geometry);
    } else {
        win.window().set_maximized(true);
    }
}

pub fn capture(win: &MainWindow) {
    if SUSPENDED.get() || !win.window().is_visible() {
        return;
    }
    let w = win.window();
    let Some((size, position, maximized)) = w
        .with_winit_window(|native| {
            if native.is_visible() == Some(false) || native.is_minimized() == Some(true) {
                return None;
            }
            Some((
                native.inner_size(),
                native.outer_position().ok(),
                native.is_maximized(),
            ))
        })
        .flatten()
    else {
        return;
    };
    if size.width < 320 || size.height < 240 {
        return;
    }
    let old = LAST.get();
    let geometry = if maximized {
        Geometry {
            maximized,
            ..old.unwrap_or(Geometry {
                width: 1080,
                height: 720,
                x: None,
                y: None,
                maximized,
            })
        }
    } else {
        Geometry {
            width: size.width,
            height: size.height,
            x: position.map(|p| p.x),
            y: position.map(|p| p.y),
            maximized,
        }
    };
    if old != Some(geometry) {
        if let Ok(bytes) = serde_json::to_vec(&geometry) {
            if save("window-geometry.json", &bytes).is_ok() {
                LAST.set(Some(geometry));
            }
        }
    }
}

pub fn track(win: &MainWindow) -> Timer {
    let weak = win.as_weak();
    let timer = Timer::default();
    let native_scale = Cell::new(None);
    timer.start(TimerMode::Repeated, Duration::from_millis(500), move || {
        if let Some(win) = weak.upgrade() {
            if SUSPENDED.get() {
                return;
            }
            let current = win.window().with_winit_window(|w| w.scale_factor());
            if current != native_scale.get() {
                // The monitor list becomes available only after Winit creates the native window.
                if native_scale.get().is_none() && current.is_some() {
                    if let Some(geometry) = LAST.get() {
                        apply(&win, geometry);
                    } else {
                        win.window()
                            .with_winit_window(|window| window.set_maximized(true));
                    }
                }
                native_scale.set(current);
                apply_gui_scale_to_window(&win, ipc::parse_gui_scale(win.get_gui_scale().as_str()));
                // Native resize notifications arrive later. Capture on the next tick.
                return;
            }
            capture(&win);
        }
    });
    timer
}

pub fn suspend(win: &MainWindow) {
    capture(win);
    SUSPENDED.set(true);
}

pub fn resume(win: &MainWindow) {
    let _ = win.show();
    win.window().set_minimized(false);
    if SUSPENDED.replace(false) {
        if let Some(geometry) = LAST.get() {
            apply(win, geometry);
        }
    }
    apply_gui_scale_to_window(win, ipc::parse_gui_scale(win.get_gui_scale().as_str()));
}
