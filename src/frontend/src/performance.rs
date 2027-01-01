use super::*;
use std::{
    cell::RefCell,
    collections::VecDeque,
    path::Path,
    time::{Duration, Instant},
};

const GRACE: Duration = Duration::from_secs(30);
const MIB: usize = 1024 * 1024;

#[derive(Default)]
struct Pressure {
    low: bool,
    recovered: Option<Instant>,
}
impl Pressure {
    fn sample(&mut self, now: Instant, total: u64, available: u64) {
        if total == 0 {
            return;
        }
        if available < (total * 15 / 100).max(1 << 30) {
            self.low = true;
            self.recovered = None;
        } else if self.low && now.duration_since(*self.recovered.get_or_insert(now)) >= GRACE {
            self.low = false;
            self.recovered = None;
        }
    }
}

fn memory() -> Option<(u64, u64)> {
    #[cfg(windows)]
    unsafe {
        let mut s: MemoryStatusEx = std::mem::zeroed();
        s.dw_length = std::mem::size_of_val(&s) as u32;
        if GlobalMemoryStatusEx(&mut s) != 0 {
            return Some((s.ull_total_phys, s.ull_avail_phys));
        }
    }
    #[cfg(target_os = "linux")]
    {
        let info = std::fs::read_to_string("/proc/meminfo").ok()?;
        let read = |name: &str| {
            info.lines()
                .find_map(|line| line.strip_prefix(name))?
                .split_whitespace()
                .next()?
                .parse::<u64>()
                .ok()
                .map(|n| n * 1024)
        };
        return Some((read("MemTotal:")?, read("MemAvailable:")?));
    }
    #[cfg(not(target_os = "linux"))]
    None
}

struct Entry {
    path: PathBuf,
    modified: std::time::SystemTime,
    edge: u32,
    bytes: usize,
    image: slint::Image,
}
struct Cache {
    items: VecDeque<Entry>,
    budget: usize,
}
impl Cache {
    fn trim(&mut self, budget: usize) {
        self.budget = budget;
        let mut used: usize = self.items.iter().map(|e| e.bytes).sum();
        while used > budget || self.items.len() > 256 {
            if let Some(old) = self.items.pop_front() {
                used -= old.bytes;
            }
        }
    }
}
thread_local! {
    static CACHE:RefCell<Cache>=RefCell::new(Cache{items:VecDeque::new(),budget:6*MIB});
}

pub fn image(path: &Path, edge: u32) -> Option<slint::Image> {
    let modified = path.metadata().ok()?.modified().ok();
    if let Some(found) = CACHE.with(|c| {
        let mut c = c.borrow_mut();
        let i = c
            .items
            .iter()
            .position(|e| e.path == path && Some(e.modified) == modified && e.edge == edge)?;
        let entry = c.items.remove(i)?;
        let result = entry.image.clone();
        c.items.push_back(entry);
        Some(result)
    }) {
        return Some(found);
    }
    let mut img = image::ImageReader::open(path)
        .ok()?
        .with_guessed_format()
        .ok()?
        .decode()
        .ok()?;
    if edge > 0 && img.width().max(img.height()) > edge {
        img = img.thumbnail(edge, edge);
    }
    let rgba = img.into_rgba8();
    let (width, height) = rgba.dimensions();
    if width == 0 || height == 0 {
        return None;
    }
    let mut buffer = slint::SharedPixelBuffer::<slint::Rgba8Pixel>::new(width, height);
    buffer.make_mut_bytes().copy_from_slice(rgba.as_raw());
    let image = slint::Image::from_rgba8(buffer);
    if let Some(modified) = modified {
        CACHE.with(|c| {
            let mut c = c.borrow_mut();
            let budget = c.budget;
            if rgba.len() <= budget.min(MIB) {
                c.items.push_back(Entry {
                    path: path.into(),
                    modified,
                    edge,
                    bytes: rgba.len(),
                    image: image.clone(),
                });
                c.trim(budget);
            }
        });
    }
    Some(image)
}

// Keep navigation, drafts and active IPC bindings alive while detaching heavy views.
thread_local! {
    static RELEASED: std::cell::Cell<u8> = const { std::cell::Cell::new(0) };
}
const PAGES: [&str; 3] = ["Locker", "Screenshots", "Mods"];

fn selected(page: &str, tab: &str) -> bool {
    page == tab || (page == "Mods" && matches!(tab, "Modrinth" | "CurseForge"))
}

pub fn locker_released(w: &MainWindow) -> bool {
    w.get_current_tab() != "Locker" && (w.get_low_memory() || RELEASED.get() & 1 != 0)
}

pub fn mods_released(w: &MainWindow) -> bool {
    !selected("Mods", w.get_current_tab().as_str()) && w.get_modrinth_view_mode()=="browse"
        && (w.get_low_memory() || RELEASED.get() & 4 != 0)
}

fn release_renderer(agent: Option<Arc<AgentClient>>) {
    if let Some(ag) = agent {
        tokio::spawn(async move {
            let _ = ag.call::<serde_json::Value>("release_renderer", serde_json::json!({})).await;
        });
    }
}

fn reconcile(w: &MainWindow, page: &str, index: usize, active: bool, agent: Option<Arc<AgentClient>>) {
    let bit = 1 << index;
    if active {
        RELEASED.set(RELEASED.get() & !bit);
    } else if RELEASED.get() & bit == 0 {
        RELEASED.set(RELEASED.get() | bit);
        release(w,page);
        if page == "Locker" { release_renderer(agent); }
    }
}

fn release(w: &MainWindow, page: &str) {
    match page {
        "Locker" => {
            if w.get_skin_preview_image().size().width > 0 {
                w.set_skin_preview_image(Default::default());
            }
            if w.get_locker_wallpapers().row_count() > 0 {
                w.set_locker_wallpapers(Default::default());
            };
            if w.get_locker_capes().row_count() > 0 {
                w.set_locker_capes(Default::default());
            };
            if w.get_locker_presets().row_count() > 0 {
                w.set_locker_presets(Default::default());
            };
        }
        "Screenshots" => {
            if w.get_screenshots().row_count() > 0 {
                w.set_screenshots(Default::default());
            }
        }
        "Mods" if w.get_modrinth_view_mode() == "browse" => {
            if w.get_modrinth_projects().row_count() > 0 {
                w.set_modrinth_projects(Default::default());
            };
            if w.get_modrinth_details_gallery().row_count() > 0 {
                w.set_modrinth_details_gallery(Default::default());
            };
            if w.get_modrinth_details_has_icon() {
                w.set_modrinth_details_icon(Default::default());
                w.set_modrinth_details_has_icon(false);
            }
        }
        _ => {}
    }
}

fn relaunch() -> std::io::Result<()> {
    let exe = std::env::current_exe()?;
    #[cfg(target_os = "linux")]
    let exe = std::env::var_os("APPIMAGE")
        .map(PathBuf::from)
        .unwrap_or(exe);
    let mut cmd = std::process::Command::new(exe);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x01000000);
    }
    cmd.arg("--after-preset")
        .arg(std::process::id().to_string())
        .spawn()?;
    Ok(())
}

pub fn wait_parent(pid: u32) {
    #[cfg(windows)]
    unsafe {
        #[link(name = "kernel32")]
        extern "system" {
            fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut std::ffi::c_void;
            fn WaitForSingleObject(handle: *mut std::ffi::c_void, ms: u32) -> u32;
            fn CloseHandle(handle: *mut std::ffi::c_void) -> i32;
        }
        let h = OpenProcess(0x100000, 0, pid);
        if !h.is_null() {
            WaitForSingleObject(h, 15000);
            CloseHandle(h);
        }
    }
    #[cfg(target_os = "linux")]
    for _ in 0..150 {
        if !Path::new(&format!("/proc/{pid}")).exists() {
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

pub fn wire(w: &MainWindow, agent: Option<Arc<AgentClient>>, initial: bool) -> slint::Timer {
    let weak = w.as_weak();
    let client = agent.clone();
    w.on_choose_preset(move |low| {
        let Some(win) = weak.upgrade() else { return };
        let Some(ag) = client.clone() else {
            push_toast(&win, "preset", "Settings", "Backend unavailable", "error");
            return;
        };
        if win.get_preset_busy() {
            return;
        }
        win.set_preset_busy(true);
        let target = weak.clone();
        tokio::spawn(async move {
            let saved = ag
                .set_config(serde_json::json!({
                    "performance_preset":if low {"performance"}else{"quality"},
                    "animations_enabled":!low,"enable_walking_mobs":!low
                }))
                .await
                .is_ok_and(|r| r.success == Some(true) || r.status.as_deref() == Some("success"));
            let _ = slint::invoke_from_event_loop(move || {
                let Some(w) = target.upgrade() else { return };
                w.set_preset_busy(false);
                if !saved {
                    push_toast(&w, "preset", "Settings", "Could not save preset", "error");
                    return;
                }
                w.set_low_memory(low);
                w.set_smooth_animations(!low);
                w.global::<Theme>().set_smooth_animations(!low);
                w.set_enable_walking_mobs(!low);
                w.set_preset_pending(low != initial);
                push_toast(
                    &w,
                    "preset",
                    "Settings",
                    if low {
                        "Performance selected"
                    } else {
                        "Quality selected"
                    },
                    "completed",
                );
            });
        });
    });
    let weak = w.as_weak();
    let client = agent.clone();
    w.on_restart_preset(move || {
        let Some(ag) = client.clone() else { return };
        let target = weak.clone();
        tokio::spawn(async move {
            let safe = ag
                .call::<serde_json::Value>("restart_available", serde_json::json!({}))
                .await
                .is_ok_and(|v| v["available"] == true);
            let _ = slint::invoke_from_event_loop(move || {
                let Some(w) = target.upgrade() else { return };
                if !safe
                    || w.get_preset_busy()
                    || w.get_is_launching()
                    || w.get_active_sessions_count() > 0
                {
                    push_toast(
                        &w,
                        "restart",
                        "Restart deferred",
                        "Wait for games, installations and updates to finish.",
                        "warning",
                    );
                } else if w.get_preset_pending() && relaunch().is_ok() {
                    let _ = slint::quit_event_loop();
                } else {
                    push_toast(
                        &w,
                        "restart",
                        "Settings",
                        "Reopen the launcher manually.",
                        "warning",
                    );
                }
            });
        });
    });
    let weak = w.as_weak();
    let timer = slint::Timer::default();
    let mut pressure = Pressure::default();
    let mut inactive = [None; 3];
    let mut icons_since = None;
    let mut icons_released = false;
    let mut sampled = None;
    let mut budget = None;
    timer.start(
        slint::TimerMode::Repeated,
        Duration::from_millis(250),
        move || {
            let Some(w) = weak.upgrade() else { return };
            let now = Instant::now();
            if sampled.is_none_or(|last| now.duration_since(last) >= Duration::from_secs(2)) {
                sampled = Some(now);
                if let Some((total, free)) = memory() {
                    pressure.sample(now, total, free);
                }
            }
            let hidden = !w.window().is_visible() || w.window().is_minimized();
            let playing = w.get_active_sessions_count() > 0;
            let suspend = playing && hidden;
            if suspend != w.get_suspended_ui() {
                w.set_suspended_ui(suspend);
                if suspend {
                    w.set_current_wallpaper_image(Default::default());
                    w.set_has_current_wallpaper(false);
                    release_renderer(agent.clone());
                } else if let Some(ag) = agent.clone() {
                    let target = w.as_weak();
                    tokio::spawn(async move { refresh_wallpapers_roster(&ag, target).await; });
                }
            }
            let low = w.get_low_memory();
            let forced = pressure.low || playing || hidden;
            let limit = if forced {0} else if low {MIB} else {6*MIB};
            if budget != Some(limit) {
                CACHE.with(|c| c.borrow_mut().trim(limit));
                budget = Some(limit);
            }
            let tab = w.get_current_tab();
            for (i,page) in PAGES.iter().enumerate() {
                let active = selected(page,tab.as_str());
                if active {
                    inactive[i] = None;
                }
                if active || forced || low || now.duration_since(*inactive[i].get_or_insert(now)) >= GRACE {
                    reconcile(&w,page,i,active,agent.clone());
                }
            }
            if !suspend && tab == "Play" && w.get_server_mode() {
                icons_since = None;
                icons_released = false;
            } else if !icons_released && (forced || low ||
                now.duration_since(*icons_since.get_or_insert(now)) >= Duration::from_secs(60)) {
                servers::trim_icons();
                icons_released = true;
            }
        },
    );
    timer
}

pub fn tab(w: &MainWindow, name: &str, agent: Option<Arc<AgentClient>>) {
    if w.get_low_memory() || w.get_active_sessions_count() > 0 {
        for (i,p) in PAGES.iter().enumerate() {
            reconcile(w,p,i,selected(p,name),agent.clone());
        }
        CACHE.with(|c| {
            let mut c = c.borrow_mut();
            c.items.clear();
        });
    }
    if name == "Locker"
        && (w.get_locker_presets().row_count() == 0 || w.get_locker_wallpapers().row_count() == 0)
    {
        if let Some(ag) = agent {
            let target = w.as_weak();
            tokio::spawn(async move {
                refresh_locker_presets(&ag, target.clone()).await;
                refresh_wallpapers_roster(&ag, target.clone()).await;
                refresh_locker_capes(&ag, target).await;
            });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn recovery_requires_thirty_continuous_seconds() {
        let mut p = Pressure::default();
        let t = Instant::now();
        let gb = 1u64 << 30;
        p.sample(t, 16 * gb, 2 * gb);
        assert!(p.low);
        p.sample(t, 16 * gb, 4 * gb);
        p.sample(t + Duration::from_secs(29), 4 * gb, gb / 2);
        assert!(p.low);
        p.sample(t + GRACE, 4 * gb, 2 * gb);
        assert!(p.low);
        p.sample(t + GRACE + GRACE, 4 * gb, 2 * gb);
        assert!(!p.low);
    }
}
