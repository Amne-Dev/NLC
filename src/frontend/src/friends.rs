use crate::{notices, servers, AgentClient, FriendRow, Friends, MainWindow, Servers, ShareRule};
use serde_json::{json, Value};
use slint::{ComponentHandle, Image, Model, Rgb8Pixel, SharedPixelBuffer, SharedString, VecModel};
use std::{cell::RefCell, rc::Rc, sync::Arc};
use tokio::runtime::Handle;

thread_local! {
    static CONTACTS: RefCell<Vec<FriendRow>>=RefCell::default();
    static KNOWN: RefCell<Value>=RefCell::default();
    static RULES: RefCell<Value>=RefCell::default();
}
fn string(v: &Value) -> SharedString {
    v.as_str().unwrap_or_default().into()
}
fn avatar(hex: &str) -> Image {
    if hex.len() == 384 && hex.bytes().all(|c| c.is_ascii_hexdigit()) {
        let bytes: Vec<u8> = (0..384)
            .step_by(2)
            .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
            .collect();
        return Image::from_rgb8(SharedPixelBuffer::<Rgb8Pixel>::clone_from_slice(
            &bytes, 8, 8,
        ));
    }
    Image::default()
}
fn presence(row: &mut FriendRow, v: &Value) {
    let activity = v["activity"].as_str().unwrap_or("Offline");
    row.activity = activity.into();
    row.joinable = v["joinable"].as_bool().unwrap_or(false);
    row.server_key = if row.joinable { string(&v["serverKey"]) } else { Default::default() };
    row.group = match row.kind.as_str() {
        "sent" => "Sent",
        "received" => "Received",
        "blocked" => "Blocked",
        _ => match activity {
            "Offline" => "Offline",
            "Online" | "In launcher" | "Away" => "Online",
            _ => "Playing",
        },
    }
    .into();
    let text = match row.kind.as_str() {
        "sent" => "Awaiting response",
        "received" => "Friend request",
        "blocked" => "Blocked",
        _ if row.joinable => v["server"].as_str().unwrap_or("Public server"),
        _ => match activity {
            "Multiplayer" => "Playing multiplayer",
            "Playing" => "Playing Minecraft",
            "Singleplayer" => "Playing singleplayer",
            a => a,
        },
    };
    let note = v["custom"].as_str().unwrap_or("");
    let dnd = if v["dnd"] == true { "DND • " } else { "" };
    let text = if note.is_empty() {
        format!("{dnd}{text}")
    } else {
        format!("{dnd}{text} • {note}")
    };
    row.description = format!(
        "{}  {} {}",
        text,
        string(&v["version"]),
        string(&v["loader"])
    )
    .trim()
    .into();
}
fn render(w: &MainWindow, tab: &str, query: &str) {
    let ui = w.global::<Friends>();
    let q = query.to_lowercase();
    CONTACTS.with_borrow_mut(|all| {
        all.sort_by_cached_key(|r| {
            (
                match r.group.as_str() {
                    "Playing" => 0,
                    "Online" | "Received" => 1,
                    _ => 2,
                },
                r.tag.to_lowercase(),
            )
        });
        ui.set_pending(all.iter().filter(|r| r.kind == "received").count() as i32);
        ui.set_total(all.iter().filter(|r| r.kind == "friend").count() as i32);
        ui.set_online(
            all.iter()
                .filter(|r| r.kind == "friend" && r.activity != "Offline")
                .count() as i32,
        );
        let model = ui.get_rows();
        let Some(model) = model.as_any().downcast_ref::<VecModel<FriendRow>>() else {
            return;
        };
        let mut n = 0;
        for row in all.iter().filter(|r| {
            r.tag.to_lowercase().contains(&q)
                && match tab {
                    "Requests" => r.kind == "sent" || r.kind == "received",
                    "Blocked" => r.kind == "blocked",
                    "Online" => r.kind == "friend" && r.activity != "Offline",
                    _ => r.kind == "friend",
                }
        }) {
            if n >= model.row_count() {
                model.push(row.clone())
            } else if model.row_data(n).as_ref() != Some(row) {
                model.set_row_data(n, row.clone())
            }
            n += 1;
        }
        while model.row_count() > n {
            model.remove(n);
        }
    });
}
pub fn contacts() -> Vec<FriendRow> {
    CONTACTS.with_borrow(|rows| {
        rows.iter()
            .filter(|r| r.kind == "friend")
            .cloned()
            .collect()
    })
}
pub fn event(w: &MainWindow, v: Value) {
    crate::social::event(w, &v);
    if let Some(me) = v.get("selfPresence") {
        let ui = w.global::<Friends>();
        let mut own = FriendRow::default();
        let mut display = me.clone();
        display["custom"] = Value::Null;
        display["dnd"] = Value::Null;
        presence(&mut own, &display);
        ui.set_activity(own.description);
        ui.set_idle(me["activity"] == "Away" && ui.get_status() == "Online");
        ui.set_custom(string(&me["custom"]));
    }
    if v["deleted"] == true {
        let ui = w.global::<Friends>();
        ui.set_idle(false);
        ui.set_activity("".into());
        ui.set_custom("".into());
        ui.set_status("Online".into());
    }
    if !v["snapshot"].is_object()
        && v.get("connected").is_none()
        && v.get("presence").is_none()
        && v.get("deleted").is_none()
        && v.get("join").is_none()
        && v.get("known").is_none()
        && v.get("saved").is_none()
        && v.get("launched").is_none()
        && v.get("message").is_none()
        && v.get("error").is_none()
    {
        return;
    }
    let ui = w.global::<Friends>();
    if let Some(message) = v["error"].as_str().or(v["message"].as_str()) {
        {
            notices::push_toast(
                w,
                "friend-result",
                "Friends",
                message,
                if v["error"].is_string() {
                    "warning"
                } else {
                    "info"
                },
            );
        }
        return;
    }
    if v["deleted"] == true {
        ui.set_tag("".into());
        ui.set_connected(false);
        ui.set_tab("All".into());
        ui.set_join_id("".into());
        CONTACTS.with_borrow_mut(|rows| rows.clear());
        KNOWN.replace(Value::Null);
        RULES.replace(Value::Null);
        ui.set_rules(Default::default());
        notices::clear_friends(w);
    }
    if let Some(connected) = v["connected"].as_bool() {
        ui.set_connected(connected);
        if !connected {
            ui.set_join_id("".into());
            CONTACTS.with_borrow_mut(|rows| {
                for row in rows {
                    presence(row, &Value::Null)
                }
            });
        }
    }
    if let Some(join) = v["join"].as_object() {
        let servers = w.global::<Servers>();
        let version = string(&join["version"]);
        let loader = string(&join["loader"]);
        let pick = servers.get_installations().iter().find(|i| {
            let ver = if i.version == "latest-release" {
                servers.get_latest_release()
            } else {
                i.version.clone()
            };
            !version.is_empty()
                && ver == version
                && (loader.is_empty() || i.loader.eq_ignore_ascii_case(&loader))
        });
        ui.set_installation(pick.map(|i| i.id).unwrap_or_default());
        ui.set_destination(string(&join["address"]));
        ui.set_game(format!("{version} {loader}").trim().into());
        ui.set_join_id(string(&join["id"]));
    }
    if let Some(rows) = v["saved"]["servers"].as_array() {
        servers::apply(w, rows, v["saved"]["selected"].as_str().unwrap_or_default());
    }
    if v["launched"] == true {
        ui.set_join_id("".into());
    }
    let snapshot = &v["snapshot"];
    if let Some(items) = snapshot["rows"].as_array() {
        let prefs = &snapshot["prefs"];
        ui.set_tag(string(&snapshot["tag"]));
        ui.set_status(string(&prefs["status"]));
        ui.set_auto_away(prefs["autoAway"] != false);
        ui.set_custom(string(&prefs["custom"]));
        ui.set_sharing(string(&prefs["sharing"]));
        ui.set_paused(prefs["paused"] == true);
        ui.set_versions(prefs["versions"] == true);
        ui.set_requests(prefs["requests"] == true);
        ui.set_alerts(prefs["notifications"] == true);
        ui.set_links(
            snapshot["links"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .collect::<Vec<_>>()
                .join(", ")
                .into(),
        );
        RULES.replace(prefs["exceptions"].clone());
        let mut rows = vec![];
        for v in items {
            let mut r = FriendRow {
                id: string(&v["id"]),
                kind: string(&v["kind"]),
                tag: string(&v["tag"]),
                verified: v["verified"] == 1,
                head: avatar(v["head"].as_str().unwrap_or("")),
                ..Default::default()
            };
            presence(&mut r, v);
            if ui.get_alerts() && ui.get_connected() {
                let previous = CONTACTS.with_borrow(|old| {
                    old.iter()
                        .find(|x| x.id == r.id)
                        .map(|x| x.kind.clone())
                        .unwrap_or_default()
                });
                if r.kind == "received" && previous != "received" {
                    notices::friend_request(w, &r.id, &r.tag);
                } else if r.kind == "friend" && previous == "sent" {
                    notices::push_toast(
                        w,
                        &format!("friend-{}", r.id),
                        "Friend added",
                        &r.tag,
                        "completed",
                    );
                }
            }
            rows.push(r);
        }
        CONTACTS.replace(rows);
    }
    if !v["known"].is_null() {
        KNOWN.replace(v["known"].clone());
    }
    if !v["known"].is_null() || snapshot.is_object() {
        KNOWN.with_borrow(|known| {
            RULES.with_borrow(|rules| {
                let rows = known
                    .as_object()
                    .into_iter()
                    .flatten()
                    .map(|(key, addr)| ShareRule {
                        address: string(addr),
                        mode: rules[key].as_str().unwrap_or("Default").into(),
                    })
                    .collect::<Vec<_>>();
                ui.set_rules(Rc::new(VecModel::from(rows)).into());
            })
        });
    }
    if let Some(p) = v.get("presence") {
        CONTACTS.with_borrow_mut(|rows| {
            if let Some(row) = rows
                .iter_mut()
                .find(|r| r.id == string(&p["id"]) && r.kind == "friend")
            {
                presence(row, p);
            }
        });
    }
    if !ui.get_join_id().is_empty()
        && !CONTACTS.with_borrow(|rows| rows.iter().any(|r| r.id == ui.get_join_id() && r.joinable))
    {
        ui.set_join_id("".into());
    }
    render(w, &ui.get_tab(), &ui.get_search());
    crate::social::roster(w);
    servers::refresh_heads(w);
}
pub fn wire(w: &MainWindow, agent: Option<Arc<AgentClient>>, rt: Handle) {
    let ui = w.global::<Friends>();
    ui.set_rows(Rc::new(VecModel::<FriendRow>::default()).into());
    ui.on_rule(|addr, rules| {
        rules
            .iter()
            .find(|r| r.address.eq_ignore_ascii_case(&addr))
            .map(|r| r.mode)
            .unwrap_or_else(|| "Default".into())
    });
    let weak = w.as_weak();
    ui.on_filter(move |tab, q| {
        if let Some(w) = weak.upgrade() {
            render(&w, &tab, &q)
        }
    });
    let weak = w.as_weak();
    ui.on_send(move|op,id,value,server,save|{
        let Some(w)=weak.upgrade()else{return};
        let ui=w.global::<Friends>();
        ui.set_notice("".into());
        if op=="launch" && (w.get_is_launching()||w.get_username()=="No Account"){
            ui.set_notice("Select an account and wait for any pending launch.".into());return;
        }
        let Some(agent)=agent.clone()else{ui.set_notice("Launcher agent unavailable.".into());return};
        let action=match op.as_str(){
            "copy"=>"copy_clipboard","link"|"login"=>"friends_link_account","request"=>"friends_request",
            "accept"=>"friends_respond","block"|"unblock"=>"friends_block","remove"=>"friends_remove",
            "prefs"=>"friends_set_privacy","join"|"launch"=>"friends_join","start"=>"friends_list",_=>"friends_identity"
        };
        let body=if op=="copy"{json!({"text":value.as_str()})}else{
            json!({"op":op.as_str(),"id":id.as_str(),"value":value.as_str(),"server":server.as_str(),"save":save})
        };
        let weak=weak.clone();
        rt.spawn(async move{
            let result=agent.call::<Value>(action,body).await;
            if result.is_err()||action=="copy_clipboard"{
                let _=weak.upgrade_in_event_loop(move|w|w.global::<Friends>().set_notice(if result.is_ok(){"ID copied."}else{"Friends unavailable."}.into()));
            }
        });
    });
}
