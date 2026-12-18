use crate::{paths, push_toast, AgentClient, MainWindow, DiscoveryServer, ServerData, Servers};
use serde_json::{json, Value};
use slint::winit_030::{winit::event::WindowEvent, EventResult, WinitWindowAccessor};
use slint::{ComponentHandle, Image, Model, SharedString, VecModel};
use std::{cell::RefCell, collections::HashSet, path::PathBuf, rc::Rc, sync::Arc};
use tokio::runtime::Handle;

#[derive(Clone)]
struct Client {
    agent: Option<Arc<AgentClient>>,
    window: slint::Weak<MainWindow>,
    runtime: Handle,
}

impl Client {
    fn call(
        &self,
        action: &'static str,
        payload: Value,
        finish: impl FnOnce(MainWindow, Result<Value, String>) + Send + 'static,
    ) {
        let agent = self.agent.clone();
        let weak = self.window.clone();
        self.runtime.spawn(async move {
            let result = match agent {
                Some(agent) => agent.call(action, payload).await.map_err(|e| e.to_string()),
                None => Err("Launcher agent unavailable.".into()),
            };
            let _ = weak.upgrade_in_event_loop(move |win| finish(win, result));
        });
    }
}

fn report(win: &MainWindow, message: &str) {
    push_toast(win, "server-error", "Server settings", message, "failed");
}

pub fn initialize(win: &MainWindow, cfg: &crate::ipc::LauncherConfig) {
    if let Some(message) = cfg
        .extra
        .get("launch_servers_error")
        .and_then(Value::as_str)
    {
        report(win, message);
        return;
    }
    let items = cfg.extra.get("launch_servers").and_then(Value::as_array);
    let selected = cfg.extra.get("selected_server_id").and_then(Value::as_str);
    let ui = win.global::<Servers>();
    if ui.get_discovery_consent().is_empty() {
        ui.set_discovery_consent(cfg.extra.get("server_discovery").and_then(Value::as_str).unwrap_or_default().into());
    }
    apply(
        win,
        items.map(Vec::as_slice).unwrap_or_default(),
        selected.unwrap_or_default(),
    );
}

pub(crate) fn apply(win: &MainWindow, items: &[Value], selected_id: &str) {
    let ui = win.global::<Servers>();
    let old = ui.get_rows();
    let previous: std::collections::HashMap<_, _> =
        old.iter().map(|row| (row.id.clone(), row)).collect();
    let rows: Vec<_> = items
        .iter()
        .map(|item| {
            let field = |key: &str| SharedString::from(item[key].as_str().unwrap_or_default());
            let id = field("id");
            ServerData {
                state: previous
                    .get(&id)
                    .map(|v| v.state.clone())
                    .unwrap_or_default(),
                progress: previous.get(&id).map_or(-1., |v| v.progress),
                launch_id: previous
                    .get(&id)
                    .map(|v| v.launch_id.clone())
                    .unwrap_or_default(),
                players: previous
                    .get(&id)
                    .filter(|row| row.address == field("address"))
                    .map(|row| row.players.clone())
                    .unwrap_or_default(),
                server_key: field("server_key"),
                directory_key: field("directory_key"),
                id,
                name: field("name"),
                address: field("address"),
                installation_id: field("installation_id"),
                custom_icon: field("custom_icon"),
                server_icon: field("server_icon"),
                invalid: item["invalid"] == true,
                ..Default::default()
            }
        })
        .collect();
    let selected = rows
        .iter()
        .position(|r| selected_id == r.id.as_str())
        .or_else(|| (!rows.is_empty()).then_some(0));
    ui.set_selected(selected.map_or(-1, |n| n as i32));
    ui.set_rows(Rc::new(VecModel::from(rows)).into());
    refresh_heads(win);
    filter_directory(win);
    if ui.get_expanded() {
        ui.invoke_refresh_players();
    }
}

pub fn refresh_heads(win: &MainWindow) {
    let contacts = crate::friends::contacts();
    let rows = win.global::<Servers>().get_rows();
    for i in 0..rows.row_count() {
        let Some(mut row) = rows.row_data(i) else {
            continue;
        };
        let mut heads = Vec::new();
        let mut count = 0;
        for friend in &contacts {
            if friend.joinable && !row.server_key.is_empty() && friend.server_key == row.server_key
            {
                count += 1;
                if heads.len() < 3 {
                    heads.push(friend.head.clone());
                }
            }
        }
        if count == 0 && row.friend_count == 0 {
            continue;
        }
        row.friend_count = count;
        row.heads = Rc::new(VecModel::from(heads)).into();
        rows.set_row_data(i, row);
    }
}

fn wire_population(win: &MainWindow, client: Client) {
    use std::{
        collections::HashMap,
        time::{Duration, Instant},
    };
    let recent = HashMap::<String, Instant>::new();
    let slots = Arc::new(tokio::sync::Semaphore::new(4));
    let recent = RefCell::new(recent);
    win.global::<Servers>().on_refresh_players(move || {
        let Some(w) = client.window.upgrade() else {
            return;
        };
        let Some(agent) = &client.agent else { return };
        let mut cache = recent.borrow_mut();
        cache.retain(|_, t| t.elapsed() < Duration::from_secs(25));
        for row in w.global::<Servers>().get_rows().iter() {
            if row.invalid || (cache.contains_key(row.address.as_str()) && !row.players.is_empty())
            {
                continue;
            }
            let address = row.address.to_string();
            if cache
                .get(&address)
                .is_some_and(|t| t.elapsed() < Duration::from_secs(3))
            {
                continue;
            }
            cache.insert(address.clone(), Instant::now());
            let (agent, weak, slots) = (agent.clone(), client.window.clone(), slots.clone());
            client.runtime.spawn(async move {
                let Ok(_slot) = slots.acquire_owned().await else {
                    return;
                };
                let result = agent
                    .call::<Value>("server_population", json!({"address":address}))
                    .await;
                let text = result
                    .ok()
                    .and_then(|v| v["players"].as_str().map(str::to_owned))
                    .unwrap_or_else(|| "Unavailable".into());
                let _ = weak.upgrade_in_event_loop(move |w| {
                    let rows = w.global::<Servers>().get_rows();
                    for i in 0..rows.row_count() {
                        let Some(mut row) = rows.row_data(i) else {
                            continue;
                        };
                        if row.address.as_str() == address && row.players.as_str() != text {
                            row.players = text.as_str().into();
                            rows.set_row_data(i, row);
                        }
                    }
                });
            });
        }
    });
}

pub fn state(win: &MainWindow, id: &str, phase: &str, message: &str) {
    advance(win, id, phase, message, "", -1.);
}
pub fn advance(
    win: &MainWindow,
    id: &str,
    phase: &str,
    message: &str,
    launch: &str,
    progress: f32,
) {
    if id.is_empty() {
        return;
    }
    let ui = win.global::<Servers>();
    let rows = ui.get_rows();
    let Some(index) = rows.iter().position(|row| row.id == id) else {
        return;
    };
    let Some(mut row) = rows.row_data(index) else {
        return;
    };
    let label = match phase {
        "running" => "Running",
        "stopped" | "exited" => "",
        "error" => "Failed - Retry",
        "launching" => "Launching",
        "downloading" if message.starts_with("Installing") => "Installing",
        "downloading" => "Downloading",
        _ => "Preparing",
    };
    if !launch.is_empty() && row.launch_id != "" && row.launch_id != launch && phase != "verifying"
    {
        return;
    }
    if !launch.is_empty()
        && row.launch_id == launch
        && (row.state == "" || row.state == "Failed - Retry")
    {
        return;
    }
    let progress = if phase == "downloading" && progress.is_finite() && progress >= 0. {
        progress.min(100.)
    } else {
        -1.
    };
    if row.state != label || row.progress != progress || row.launch_id != launch {
        row.launch_id = launch.into();
        row.progress = progress;
        row.state = label.into();
        rows.set_row_data(index, row);
    }
}

fn wire_operations(win: &MainWindow, client: Client) {
    let ui = win.global::<Servers>();
    ui.on_labels_for(|items| {
        let rows: Vec<_> = items.iter().collect();
        let labels = rows.iter().map(|item| {
            let same_name = |other: &crate::InstallationData| {
                item.id != other.id && item.name.trim().eq_ignore_ascii_case(other.name.trim())
            };
            let loader = if item.loader.is_empty() { "Vanilla" } else { item.loader.as_str() };
            let version = match item.version.as_str() {
                "latest-release" => "Latest release",
                "latest-snapshot" => "Latest snapshot",
                "" => "Unknown version",
                value => value,
            };
            let mut label = format!("{} ({} / {})", item.name, version, loader);
            if rows.iter().any(|other| same_name(other) && item.version == other.version &&
                loader.eq_ignore_ascii_case(if other.loader.is_empty() { "Vanilla" } else { other.loader.as_str() })) {
                // Use the shortest distinguishing suffix, including for prefixed IDs.
                let mut suffix = item.id.as_str();
                for (index, _) in item.id.char_indices().rev().skip(5) {
                    let candidate = &item.id[index..];
                    if !rows.iter().any(|other| same_name(other) && other.id.ends_with(candidate)) {
                        suffix = candidate;
                        break;
                    }
                }
                label = format!("[{suffix}] {label}");
            }
            SharedString::from(label)
        }).collect::<Vec<_>>();
        Rc::new(VecModel::from(labels)).into()
    });
    ui.on_lookup(|items, id| {
        items
            .iter()
            .position(|i| i.id == id)
            .map_or(-1, |n| n as i32)
    });
    let weak = win.as_weak();
    ui.on_launch(move |id| {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        if win.get_is_launching() || ui.get_busy() {
            return;
        }
        let Some(row) = ui.get_rows().iter().find(|r| r.id == id) else {
            return;
        };
        let Some(inst) = ui
            .get_installations()
            .iter()
            .find(|i| i.id == row.installation_id)
        else {
            report(&win, "Choose another installation in server settings.");
            return;
        };
        win.invoke_launch_game(inst.id, inst.version, inst.loader, id);
    });
    let weak = win.as_weak();
    ui.on_operation(move |operation, id| {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        if ui.get_busy() {
            return;
        }
        ui.set_busy(true);
        let mut payload = json!({"operation": operation.as_str(), "id": id.as_str()});
        if operation == "save" {
            ui.invoke_cancel_test();
            payload["name"] = json!(ui.get_name().as_str());
            payload["address"] = json!(ui.get_address().as_str());
            payload["installation_id"] = json!(ui.get_installation_id().as_str());
            payload["custom_icon"] = json!(ui.get_custom_icon().as_str());
            payload["server_icon"] = json!(ui.get_server_icon().as_str());
        }
        client.call("launch_servers", payload, move |win, result| {
            let ui = win.global::<Servers>();
            ui.set_busy(false);
            match result {
                Ok(data) => {
                    if let Some(items) = data["servers"].as_array() {
                        apply(&win, items, data["selected"].as_str().unwrap_or_default());
                    } else {
                        report(&win, "Invalid server collection.");
                        return;
                    }
                    if matches!(operation.as_str(), "save" | "delete" | "duplicate") {
                        ui.invoke_close();
                        let message = match operation.as_str() {
                            "duplicate" => "Server duplicated",
                            "delete" => "Server removed",
                            _ => "Server saved",
                        };
                        push_toast(
                            &win,
                            "server-settings",
                            message,
                            "Your server collection has been updated.",
                            "completed",
                        );
                        if operation == "save" {
                            ui.set_expanded(false);
                        }
                    }
                }
                Err(e) => report(&win, &e),
            }
        });
    });
}

fn wire_connection(win: &MainWindow, client: Client) {
    let ui = win.global::<Servers>();
    let cancel = client.clone();
    let weak = win.as_weak();
    ui.on_cancel_test(move || {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        if ui.get_testing() {
            cancel.call(
                "server_cancel",
                json!({"token": ui.get_token().as_str()}),
                |_, _| {},
            );
        }
        ui.set_token("".into());
        ui.set_testing(false);
    });
    let weak = win.as_weak();
    ui.on_check(move |advance| {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        if ui.get_testing() || ui.get_picking() {
            return;
        }
        let token = uuid::Uuid::new_v4().to_string();
        ui.set_testing(true);
        ui.set_token(token.clone().into());
        ui.set_error("".into());
        let payload =
            json!({"address": ui.get_address().as_str(), "token": token, "validate_only": advance});
        client.call("server_test", payload, move |win, result| {
            let ui = win.global::<Servers>();
            if ui.get_token() != token.as_str() {
                return;
            }
            ui.set_testing(false);
            match result {
                Ok(data) => {
                    ui.set_valid(data["valid"] == true);
                    ui.set_status(data["status"].as_str().unwrap_or_default().into());
                    if let Some(icon) = data["icon"].as_str() {
                        ui.set_server_icon(icon.into());
                    }
                    // Address syntax gates progress. A slow or offline host never does.
                    if advance && ui.get_valid() && ui.get_step() == 2 {
                        ui.set_step(3);
                        ui.invoke_check(false);
                    }
                }
                Err(e) => report(&win, &e),
            }
        });
    });
}

fn import_icon(win: &MainWindow, client: &Client, path: PathBuf) {
    let ui = win.global::<Servers>();
    if ui.get_step() != 3 || ui.get_picking() {
        return;
    }
    ui.set_picking(true);
    ui.set_error("".into());
    let token = ui.get_token().to_string();
    client.call(
        "server_thumbnail",
        json!({"path": path}),
        move |win, result| {
            let ui = win.global::<Servers>();
            if ui.get_token() != token.as_str() {
                return;
            }
            ui.set_picking(false);
            match result {
                Ok(data) => ui.set_custom_icon(data["icon"].as_str().unwrap_or_default().into()),
                Err(e) => report(&win, &e),
            }
        },
    );
}

fn wire_picker(win: &MainWindow, client: Client) {
    let weak = win.as_weak();
    let drop_client = client.clone();
    win.window().on_winit_window_event(move |_, event| {
        if matches!(
            event,
            WindowEvent::KeyboardInput { .. }
                | WindowEvent::CursorMoved { .. }
                | WindowEvent::MouseInput { .. }
                | WindowEvent::MouseWheel { .. }
                | WindowEvent::Touch(_)
        ) {
            crate::updates::interaction();
        }
        if let (Some(win), WindowEvent::DroppedFile(path)) = (weak.upgrade(), event) {
            let chat = win.global::<crate::Social>();
            if (chat.get_drawer() || chat.get_active()) && !chat.get_peer().is_empty() {
                chat.invoke_run(
                    "preview".into(),
                    path.to_string_lossy().as_ref().into(),
                    "".into(),
                );
            } else {
                import_icon(&win, &drop_client, path.clone());
            }
        }
        EventResult::Propagate
    });
    let weak = win.as_weak();
    win.global::<Servers>().on_pick(move || {
        let weak = weak.clone();
        let client = client.clone();
        slint::spawn_local(async move {
            let file = rfd::AsyncFileDialog::new()
                .add_filter("Server icon", &["png", "jpg", "jpeg", "webp"])
                .pick_file()
                .await;
            if let (Some(win), Some(file)) = (weak.upgrade(), file) {
                import_icon(&win, &client, file.path().into());
            }
        })
        .ok();
    });
}

#[derive(Default)]
struct Icons {
    entries: std::collections::VecDeque<(String, Image)>,
    pending: HashSet<String>,
}

// Slint images stay on the event thread. Only decoded thumbnail bytes cross threads.
thread_local! { static ICONS: RefCell<Icons> = RefCell::default(); }

pub fn trim_icons() {
    ICONS.with(|cache| cache.borrow_mut().entries.clear());
}

fn wire_icons(win: &MainWindow, runtime: Handle) {
    let ui = win.global::<Servers>();
    ui.on_cached(|key| {
        ICONS.with(|cache| {
            cache
                .borrow()
                .entries
                .iter()
                .find(|(id, _)| id == key.as_str())
                .map(|(_, image)| image.clone())
                .unwrap_or_default()
        })
    });
    let weak = win.as_weak();
    ui.on_request_icon(move |key| {
        let key = key.to_string();
        if key.len() != 64 || !key.bytes().all(|c| c.is_ascii_hexdigit()) {
            return;
        }
        if !ICONS.with(|cache| cache.borrow_mut().pending.insert(key.clone())) {
            return;
        }
        let weak = weak.clone();
        runtime.spawn_blocking(move || {
            let root = paths::get_launcher_data_dir();
            let file = format!("{key}.png");
            let pixels = [root.join("server-icons"), paths::get_cache_dir().join("server-icons")]
                .iter()
                .find_map(|dir| {
                    let path = dir.join(&file);
                    if image::image_dimensions(&path).ok()? != (64, 64) {
                        return None;
                    }
                    Some(image::open(path).ok()?.to_rgba8())
                });
            let _ = weak.upgrade_in_event_loop(move |win| {
                ICONS.with(|cache| {
                    let mut cache = cache.borrow_mut();
                    cache.pending.remove(&key);
                    if win.get_suspended_ui() { return; }
                    if let Some(pixels) = pixels {
                        let buffer =
                            slint::SharedPixelBuffer::<slint::Rgba8Pixel>::clone_from_slice(
                                pixels.as_raw(),
                                64,
                                64,
                            );
                        if cache.entries.len() >= 64 {
                            cache.entries.pop_front();
                        }
                        cache.entries.push_back((key, Image::from_rgba8(buffer)));
                    }
                });
                let ui = win.global::<Servers>();
                ui.set_revision(ui.get_revision() + 1);
            });
        });
    });
}

thread_local! {
    static REQUESTED_ICONS: RefCell<HashSet<String>> = RefCell::new(HashSet::new());
    static DIRECTORY: RefCell<Vec<DiscoveryServer>> = const { RefCell::new(Vec::new()) };
    static REMEMBERED: RefCell<Value> = RefCell::new(Value::Null);
    static LAST_INSTALLATION: RefCell<String> = const { RefCell::new(String::new()) };
}

fn discovery_row(row: &Value) -> DiscoveryServer {
    let field = |key: &str| SharedString::from(row[key].as_str().unwrap_or_default());
    DiscoveryServer {
        key: field("key"), name: field("name"), address: field("address"),
        version: field("version"), players: row["players"].as_i64().unwrap_or(-1) as i32,
        online: row["online"] == true, icon: field("icon"),
        initial: row["name"].as_str().unwrap_or_default().chars().next()
            .map(|c| c.to_uppercase().collect::<String>()).unwrap_or_default().into(),
    }
}

fn filter_directory(win: &MainWindow) {
    let ui = win.global::<Servers>();
    let saved: HashSet<_> = ui.get_rows().iter().map(|r| r.directory_key.to_string()).collect();
    let search = ui.get_discovery_query().to_lowercase();
    let version = ui.get_discovery_version();
    DIRECTORY.with_borrow(|items| {
        let mut versions: Vec<_> = items.iter().filter_map(|r|
            (!r.version.is_empty()).then_some(r.version.clone())).collect();
        versions.sort();
        versions.dedup();
        versions.insert(0, "Unknown".into());
        versions.insert(0, "All versions".into());
        ui.set_discovery_versions(Rc::new(VecModel::from(versions)).into());
        let mut rows: Vec<_> = items.iter().filter(|r| {
            !saved.contains(r.key.as_str())
                && (r.name.to_lowercase().contains(&search) || r.address.to_lowercase().contains(&search))
                && (version == "All versions" || (version == "Unknown" && r.version.is_empty()) || r.version == version)
        }).cloned().collect();
        if ui.get_discovery_sort() {
            rows.sort_by_key(|r| std::cmp::Reverse(r.players));
        }
        let pages = rows.len().div_ceil(20).max(1) as i32;
        ui.set_discovery_pages(pages);
        let page = ui.get_discovery_page().clamp(0, pages - 1);
        ui.set_discovery_page(page);
        ui.set_discovery(Rc::new(VecModel::from(rows.into_iter().skip(page as usize * 20).take(20).collect::<Vec<_>>())).into());
    });
    ui.set_discovery_revision(ui.get_discovery_revision().wrapping_add(1));
}

fn load_directory(win: &MainWindow, client: Client) {
    win.global::<Servers>().set_discovery_loading(true);
    let refresh = client.clone();
    client.call("server_directory", json!({"operation":"cached"}), move |win, result| {
        if let Ok(value) = result { apply_directory(&win, &value); }
        if win.global::<Servers>().get_discovery_consent() != "enabled" { return; }
        refresh.call("server_directory", json!({"operation":"refresh"}), |win, result| {
            let ui = win.global::<Servers>();
            ui.set_discovery_loading(false);
            if ui.get_discovery_consent() != "enabled" { return; }
            match result {
                Ok(value) => apply_directory(&win, &value),
                Err(message) => report(&win, &message),
            }
        });
    });
}

fn apply_directory(win: &MainWindow, value: &Value) {
    if win.global::<Servers>().get_discovery_consent() != "enabled" { return; }
    if let Some(rows) = value["rows"].as_array() {
        DIRECTORY.with_borrow_mut(|existing| {
            let updated = rows.iter().map(discovery_row).map(|mut row| {
                if let Some(prior) = existing.iter().find(|entry| entry.key == row.key) {
                    if row.version.is_empty() { row.version = prior.version.clone(); }
                    row.icon = prior.icon.clone();
                }
                row
            }).collect();
            *existing = updated;
        });
        REMEMBERED.replace(value["remembered"].clone());
        LAST_INSTALLATION.replace(value["last"].as_str().unwrap_or_default().to_owned());
        filter_directory(win);
    }
}

fn wire_directory_icons(win: &MainWindow, client: Client) {
    let weak = win.as_weak();
    win.global::<Servers>().on_visible_discovery_icons(move |first, end| {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        let first = first.max(0) as usize;
        let end = end.max(0) as usize;
        let keys = REQUESTED_ICONS.with_borrow_mut(|requested| {
            ui.get_discovery().iter().enumerate()
                .filter(|(i, row)| *i >= first && *i < end && row.icon.is_empty())
                .map(|(_, row)| row.key.to_string())
                .filter(|key| requested.insert(key.clone()))
                .collect::<Vec<_>>()
        });
        for batch in keys.chunks(4) {
            let keys = batch.to_vec();
            client.call("server_directory", json!({"operation":"icons","keys":keys}), move |win, result| {
                let ui = win.global::<Servers>();
                if ui.get_discovery_consent() != "enabled" { return; }
                let Ok(data) = result else {
                    REQUESTED_ICONS.with_borrow_mut(|requested| {
                        for key in keys { requested.remove(&key); }
                    });
                    return;
                };
                let icon_for = |key: &str| data.get(key).and_then(Value::as_str).filter(|v| !v.is_empty());
                DIRECTORY.with_borrow_mut(|items| {
                    for entry in items {
                        if let Some(icon) = icon_for(entry.key.as_str()) {
                            entry.icon = icon.into();
                        }
                    }
                });
                let model = ui.get_discovery();
                for (index, mut entry) in model.iter().enumerate() {
                    if let Some(icon) = icon_for(entry.key.as_str()) {
                        entry.icon = icon.into();
                        model.set_row_data(index, entry);
                    }
                }
            });
        }
    });
}

fn wire_directory(win: &MainWindow, client: Client) {
    let ui = win.global::<Servers>();
    let weak = win.as_weak();
    ui.on_filter_directory(move || {
        if let Some(win) = weak.upgrade() { filter_directory(&win); }
    });
    let weak = win.as_weak();
    let details = client.clone();
    ui.on_discovery_launch(move |key, alt| {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        if win.get_is_launching() || ui.get_discovery_consent() != "enabled" { return; }
        let remembered = REMEMBERED.with_borrow(|data| data[key.as_str()].as_str().unwrap_or_default().to_owned());
        if !alt {
            if let Some(inst) = ui.get_installations().iter().find(|i| i.id == remembered.as_str()) {
                start_discovery(&win, &key, &inst.id);
                return;
            }
        }
        let last = LAST_INSTALLATION.with_borrow(Clone::clone);
        let selected = win.get_selected_installation_id();
        let preferred = [remembered.as_str(), last.as_str(), selected.as_str()].into_iter().find_map(|id|
            ui.get_installations().iter().find(|i| i.id == id)).or_else(|| ui.get_installations().row_data(0));
        ui.set_discovery_installation(preferred.map(|i| i.id).unwrap_or_default());
        ui.set_discovery_choosing(key.clone());
        request_details(&details, key.as_str());
    });
    let weak = win.as_weak();
    ui.on_directory(move |operation, key| {
        let Some(win) = weak.upgrade() else { return };
        let ui = win.global::<Servers>();
        match operation.as_str() {
            "open" if !ui.get_discovery_loading() => load_directory(&win, client.clone()),
            "enabled" | "disabled" => {
                let refresh = client.clone();
                let new_value = operation.to_string();
                ui.set_discovery_loading(true);
                client.call("server_directory", json!({"operation":new_value}), move |win, result| {
                    let ui = win.global::<Servers>();
                    ui.set_discovery_loading(false);
                    match result {
                        Ok(response) => {
                            let consent = response["consent"].as_str().unwrap_or_default();
                            ui.set_discovery_consent(consent.into());
                            if consent == "enabled" { load_directory(&win, refresh); }
                            else {
                                ui.set_discovery_choosing("".into());
                                DIRECTORY.replace(Vec::new());
                                REQUESTED_ICONS.with_borrow_mut(HashSet::clear);
                                filter_directory(&win);
                            }
                        }
                        Err(message) => report(&win, &message),
                    }
                });
            }
            "launch" if !win.get_is_launching() => {
                let installation = ui.get_discovery_installation();
                if !installation.is_empty() { start_discovery(&win, &key, &installation); }
            }
            "bookmark" => {
                let entry = DIRECTORY.with_borrow(|items| items.iter().find(|r| r.key == key).cloned());
                if let Some(entry) = entry {
                    ui.invoke_open(-1);
                    ui.set_name(entry.name);
                    ui.set_address(entry.address);
                    ui.set_valid(true);
                    request_details(&client, key.as_str());
                }
            }
            _ => {}
        }
    });
}

fn request_details(client: &Client, key: &str) {
    client.call("server_directory", json!({"operation":"details","key":key}), |win, result| {
        if let Ok(value) = result {
            let row = discovery_row(&value);
            let ui = win.global::<Servers>();
            if ui.get_edit_id().is_empty() && ui.get_step()>0 && ui.get_address()==row.address && !row.icon.is_empty() {
                ui.set_server_icon(row.icon.clone());
            }
            DIRECTORY.with_borrow_mut(|items| {
                if let Some(entry) = items.iter_mut().find(|entry| entry.key == row.key) {
                    let previous_icon = entry.icon.clone();
                    *entry = row;
                    if entry.icon.is_empty() { entry.icon = previous_icon; }
                }
            });
            filter_directory(&win);
        }
    });
}

fn start_discovery(win: &MainWindow, key: &str, installation: &SharedString) {
    let ui = win.global::<Servers>();
    if let Some(inst) = ui.get_installations().iter().find(|i| i.id == *installation) {
        ui.set_discovery_choosing("".into());
        let name = DIRECTORY.with_borrow(|items| items.iter().find(|row| row.key == key)
            .map(|row| row.name.clone()).unwrap_or_else(|| "Discovered server".into()));
        ui.set_discovery_launch_name(name);
        win.invoke_launch_game(inst.id, inst.version, inst.loader, format!("directory:{key}").into());
    }
}

pub fn discovery_launched(server_id: &str, installation: &str) {
    if let Some(key) = server_id.strip_prefix("directory:") {
        REMEMBERED.with_borrow_mut(|data| {
            if !data.is_object() { *data = json!({}); }
            data[key] = json!(installation);
        });
        LAST_INSTALLATION.replace(installation.to_owned());
    }
}

pub fn wire(win: &MainWindow, agent: Option<Arc<AgentClient>>, runtime: Handle) {
    let client = Client {
        window: win.as_weak(),
        agent,
        runtime: runtime.clone(),
    };
    wire_population(win, client.clone());
    wire_directory(win, client.clone());
    wire_directory_icons(win, client.clone());
    let preferences = client.clone();
    win.global::<Servers>().on_save_view(move |view, columns| {
        preferences.call(
            "config_set",
            json!({"updates":{"server_view_mode": view.as_str(), "server_grid_columns": columns}}),
            |win, result| {
                if !matches!(result, Ok(ref response) if response["success"] == true) {
                    push_toast(
                        &win,
                        "server-view",
                        "Server layout",
                        "Could not save the layout preference.",
                        "error",
                    );
                }
            },
        );
    });
    wire_operations(win, client.clone());
    wire_connection(win, client.clone());
    wire_picker(win, client);
    wire_icons(win, runtime);
}
