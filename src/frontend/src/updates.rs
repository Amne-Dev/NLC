use crate::{notices, AgentClient, Friends, MainWindow, Social, Updates};
use serde_json::{json, Value};
use slint::ComponentHandle;
use std::{
    cell::Cell,
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::runtime::Handle;

thread_local! {static LAST:Cell<Instant>=Cell::new(Instant::now());}
pub fn interaction() {
    LAST.with(|v| v.set(Instant::now()));
}

pub fn event(w: &MainWindow, v: Value) {
    if let Some(message) = v["warning"].as_str() {
        notices::push_toast(w, "updater", "Update unavailable", message, "warning");
        return;
    }
    let ui = w.global::<Updates>();
    let phase = v["phase"].as_str().unwrap_or("failed");
    let detail = v["detail"].as_str().unwrap_or("Update unavailable");
    let previous = ui.get_phase();
    ui.set_phase(phase.into());
    ui.set_detail(detail.into());
    ui.set_percent(v["percent"].as_f64().unwrap_or(-1.) as f32);
    if let Some(version) = v["version"].as_str() {
        ui.set_version(version.into());
    }
    if let Some(notes) = v["notes"].as_str() {
        ui.set_notes(notes.into());
    }
    w.set_update_status_text("Launcher updates".into());
    w.set_update_status_description(detail.into());
    if previous != phase || v["manual"] == true {
        match phase {
            "ready" => notices::update_available(w, &ui.get_version()),
            "failed" => notices::push_toast(w, "updater", "Update failed", detail, "failed"),
            "manual" => notices::push_toast(w, "updater", "Manual update", detail, "info"),
            "current" if v["manual"] == true => {
                notices::push_toast(w, "updater", "Launcher updates", detail, "completed")
            }
            "installed" => {
                notices::push_toast(w, "updater", "Update verified", detail, "completed")
            }
            _ => {}
        }
    }
}
pub fn wire(w: &MainWindow, agent: Option<Arc<AgentClient>>, rt: Handle) {
    let speed_window = w.as_weak();
    w.global::<Updates>().on_set_speed(move |input| {
        let Some(w) = speed_window.upgrade() else { return };
        let value = input.trim();
        match if value.is_empty() { Ok(0) } else { value.parse::<i32>() } {
            Ok(speed) if speed >= 0 => {
                w.set_max_download_speed_kb(speed);
                w.invoke_setting_int_changed("max_download_speed_kb".into(), speed);
            }
            _ => notices::push_toast(&w, "speed-limit", "Download speed", "Enter a whole number in KB/s or leave it blank for unlimited.", "warning"),
        }
    });
    let weak = w.as_weak();
    w.global::<Friends>()
        .on_characters(|text| text.chars().count() as i32);
    w.global::<Friends>().on_feedback(move |id, title, detail| {
        if let Some(w) = weak.upgrade() {
            notices::push_toast(
                &w,
                &id,
                &title,
                &detail,
                if detail == "ID copied." {
                    "completed"
                } else {
                    "warning"
                },
            );
        }
    });
    let weak = w.as_weak();
    w.global::<Social>().on_feedback(move |msg| {
        if let Some(w) = weak.upgrade() {
            notices::push_toast(&w, "social-action", "Friends", &msg, "warning");
        }
    });
    let weak = w.as_weak();
    let idle_agent = agent.clone();
    let idle_rt = rt.clone();
    interaction();
    let timer = slint::Timer::default();
    let mut sent = false;
    timer.start(
        slint::TimerMode::Repeated,
        Duration::from_secs(2),
        move || {
            let Some(w) = weak.upgrade() else { return };
            let f = w.global::<Friends>();
            if !f.get_connected() {
                sent = false;
                return;
            }
            let idle = f.get_auto_away()
                && f.get_status() == "Online"
                && LAST.with(|v| v.get().elapsed() >= Duration::from_secs(600));
            if idle != sent {
                sent = idle;
                if let Some(a) = idle_agent.clone() {
                    idle_rt.spawn(async move {
                        let _ = a
                            .call::<Value>("friends_set_privacy", json!({"op":"idle","idle":idle}))
                            .await;
                    });
                }
            }
        },
    );
    let weak = w.as_weak();
    w.global::<Updates>().on_command(move|op|{
        let _keep_alive=&timer;
        let weak=weak.clone();
        let agent=agent.clone();
        rt.spawn(async move{
            let result=match agent{
                Some(a)=>a.call::<Value>("system_update",json!({"op":op.as_str(),"pid":std::process::id(),"version":env!("CARGO_PKG_VERSION")})).await.ok(),
                None=>None
            };
            let _=weak.upgrade_in_event_loop(move|w|{
                if let Some(response)=result {
                    if response["exit"]==true{let _=slint::quit_event_loop();}
                }else{notices::push_toast(&w,"updater","Launcher updates","Could not reach the updater.","failed");}
            });
        });
    });
}
