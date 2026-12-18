use crate::{
    notices, AgentClient, Friends, MainWindow, Servers, Social, SocialChoice, SocialContact,
    SocialMessage, SocialProject,
};
use serde_json::{json, Value};
use slint::{ComponentHandle, Image, Model, ModelRc, SharedString, VecModel};
use std::{cell::RefCell, rc::Rc, sync::Arc};
use tokio::runtime::Handle;

thread_local! {
 static COUNTS:RefCell<Value>=RefCell::default();
 static PREFS:RefCell<Value>=RefCell::default();
 static INSTALL:RefCell<Value>=RefCell::default();
}
fn string(v: &Value) -> SharedString {
    v.as_str().unwrap_or_default().into()
}
fn img(v: &Value) -> Image {
    v.as_str()
        .filter(|x| !x.is_empty())
        .and_then(crate::decode_b64_to_rgba)
        .map(|(w, h, bytes)| {
            Image::from_rgba8(slint::SharedPixelBuffer::clone_from_slice(&bytes, w, h))
        })
        .unwrap_or_default()
}
fn model<T: Clone + 'static>(items: Vec<T>) -> ModelRc<T> {
    Rc::new(VecModel::from(items)).into()
}
fn choices(v: &Value, personal: bool) -> ModelRc<SocialChoice> {
    model(
        [
            ("chat", "Messages", true),
            ("image", "Screenshots", true),
            ("card", "Modrinth cards", true),
            ("typing", "Typing indicators", true),
            ("read", "Read receipts", false),
            ("preview", "Notification previews", true),
            ("auto", "Download screenshots automatically", false),
            ("muted", "Mute conversation", false),
            ("activity", "Show activity", true),
        ]
        .iter()
        .filter(|(key, _, _)| match *key {
            "auto" => !personal,
            "muted" | "activity" => personal,
            _ => true,
        })
        .map(|(key, name, default)| SocialChoice {
            id: (*key).into(),
            name: (*name).into(),
            enabled: v[*key]
                .as_bool()
                .unwrap_or(if personal { *key != "muted" } else { *default }),
        })
        .collect(),
    )
}
pub fn roster(w: &MainWindow) {
    let ui = w.global::<Social>();
    let peer = ui.get_peer();
    let mut rows = crate::friends::contacts();
    COUNTS.with_borrow(|counts| {
        rows.sort_by_key(|r| {
            std::cmp::Reverse(counts[r.id.as_str()]["stamp"].as_i64().unwrap_or(0))
        });
        let contacts: Vec<_> = rows
            .iter()
            .map(|r| SocialContact {
                id: r.id.clone(),
                tag: r.tag.clone(),
                detail: r.description.clone(),
                head: r.head.clone(),
                online: r.activity != "Offline",
                join: r.joinable,
                unread: counts[r.id.as_str()]["unread"].as_i64().unwrap_or(0) as i32,
            })
            .collect();
        ui.set_unread(contacts.iter().map(|r| r.unread).sum());
        if let Some(row) = contacts.iter().find(|r| r.id == peer) {
            ui.set_tag(row.tag.clone());
            ui.set_head(row.head.clone());
            ui.set_joinable(row.join);
        } else if !peer.is_empty() {
            ui.invoke_reset();
        }
        ui.set_contacts(model(contacts));
    });
    PREFS.with_borrow(|prefs| ui.set_personal(choices(&prefs["contacts"][peer.as_str()], true)));
}
pub fn event(w: &MainWindow, v: &Value) {
    let s = w.global::<Social>();
    if v["deleted"] == true {
        s.invoke_reset();
        s.set_drawer(false);
        s.set_active(false);
        s.set_chooser(false);
        s.set_self_tag("".into());
        s.set_contacts(model(vec![]));
        s.set_unread(0);
        s.set_usage("".into());
        s.set_history_loading(false);
        s.set_connected(false);
        s.set_progress(-1);
        COUNTS.replace(Value::Null);
        PREFS.replace(Value::Null);
        INSTALL.replace(Value::Null);
    }
    if let Some(x) = v.get("social") {
        s.set_accepted(x["accepted"] == true);
        s.set_roster_loading(s.get_accepted() && s.get_self_tag().is_empty());
        s.set_provider(string(&x["provider"]));
        s.set_profile(string(&x["profile"]));
        s.set_confirm(string(&x["confirm"]));
        s.set_target(string(&x["target"]));
        s.set_choices(model(
            x["choices"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|r| SocialChoice {
                    id: string(&r["id"]),
                    name: string(&r["tag"]),
                    enabled: true,
                })
                .collect(),
        ));
        s.set_chooser(x["prompt"] == true || !s.get_confirm().is_empty());
    }
    if let Some(x) = v.get("snapshot") {
        s.set_roster_loading(false);
        s.set_self_tag(string(&x["tag"]));
        PREFS.replace(x["prefs"].clone());
        s.set_permissions(choices(&x["prefs"], false));
    }
    if let Some(x) = v["connected"].as_bool() {
        if !x {s.set_roster_loading(false);}
        s.set_connected(x);
    }

    if let Some(x) = v.get("chat") {
        COUNTS.replace(x["counts"].clone());
        roster(w);
        s.set_usage(string(&x["usage"]));
        if s.get_peer() == string(&x["peer"]) {
            let rows = x["rows"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|r| SocialMessage {
                    id: string(&r["id"]),
                    body: string(&r["text"]),
                    kind: string(&r["kind"]),
                    time: string(&r["time"]),
                    date: string(&r["date"]),
                    status: string(&r["status"]),
                    quote: string(&r["quote"]),
                    reactions: string(&r["reactions"]),
                    detail: string(&r["detail"]),
                    description: string(&r["description"]),
                    project_icon: img(&r["projectIcon"]),
                    url: string(&r["url"]),
                    thumb: img(&r["thumb"]),
                    mine: r["mine"] == true,
                    edited: r["edited"] == true,
                    grouped: r["grouped"] == true,
                    unread: r["unread"] == true,
                    changeable: r["changeable"] == true,
                })
                .collect();
            s.set_more(x["more"] == true);
            s.set_history_loading(false);
            s.set_messages(model(rows));
        }
    }
    if let Some(info) = v.get("incoming") {
        let hide = w.get_streamer_privacy();
        notices::message(
            w,
            &string(&info["id"]),
            if hide {
                "Messages"
            } else {
                info["name"].as_str().unwrap_or("Messages")
            },
            if hide {
                "New message"
            } else {
                info["preview"].as_str().unwrap_or("New message")
            },
        );
    }
    if v["typing"].is_string() && s.get_peer() == string(&v["typing"]) {
        s.set_typing(s.get_typing() + 1);
    }
    if let Some(p) = v["progress"].as_i64() {
        s.set_progress(p as i32);
    }
    if let Some(x) = v.get("preview") {
        s.set_upload_info(string(&v["uploadInfo"]));
        s.set_preview(img(x));
    }
    if let Some(x) = v.get("photo") {
        s.set_photo(img(x));
    }
    if let Some(x) = v.get("safety") {
        s.set_safety(string(x));
    }
    if let Some(url) = v.get("cardDraft") {
        if v["draftPeer"].as_str() == Some(s.get_peer().as_str()) && s.get_text().is_empty() {
            s.set_text(string(url));
        } else {
            s.set_error("Clear your draft before selecting a file.".into());
        }
    }
    if let Some(x) = v.get("evidence") {
        s.set_evidence(string(x));
        if s.get_evidence().is_empty() {
            s.set_panel("".into());
            s.set_report("".into());
            s.set_selection("".into());
        }
    }
    if let Some(card) = v.get("verified") {
        let mut selected_versions = serde_json::Map::new();
        s.set_verified(string(&card["title"]));
        s.set_destination("".into());
        let choices = if card["type"] == "modpack" {
            vec![SocialChoice {
                id: "new".into(),
                name: "New modpack".into(),
                enabled: true,
            }]
        } else {
            w.get_installations()
                .iter()
                .map(|i| {
                    let version = if i.version == "latest-release" {
                        w.global::<Servers>().get_latest_release()
                    } else {
                        i.version.clone()
                    };
                    let supports = |release: &Value| {
                        release["games"].as_array().is_some_and(|games|
                            games.iter().any(|game| game == version.as_str()))
                        && (card["type"] == "resourcepack"
                            || release["loaders"].as_array().is_some_and(|loaders|
                                loaders.iter().any(|loader| loader.as_str()
                                    .is_some_and(|name| name.eq_ignore_ascii_case(&i.loader)))))
                    };
                    let chosen = if supports(card) {
                        card["version"].as_str()
                    } else {
                        card["releases"].as_array().into_iter().flatten()
                            .find(|release| supports(release)).and_then(|release| release["id"].as_str())
                    };
                    let compatible = chosen.is_some();
                    if let Some(chosen) = chosen {
                        selected_versions.insert(i.id.to_string(), json!(chosen));
                    }
                    SocialChoice {
                        id: i.id,
                        name: format!(
                            "{} • {} {}",
                            i.name,
                            version,
                            if compatible { "" } else { "(incompatible)" }
                        )
                        .into(),
                        enabled: compatible,
                    }
                })
                .collect()
        };
        let mut card = card.clone();
        card["installation_versions"] = Value::Object(selected_versions);
        INSTALL.replace(card);
        s.set_installs(model(choices));
        s.set_panel("install".into());
    }
}
pub fn wire(w: &MainWindow, agent: Option<Arc<AgentClient>>, rt: Handle) {
    let s = w.global::<Social>();
    let search_agent = agent.clone();
    let search_rt = rt.clone();
    s.on_selected(|ids, id| ids.split(',').any(|v| v == id.as_str()));
    let weak = w.as_weak();
    s.on_action(move|op,id,value,reference,save,field|{
   let Some(w)=weak.upgrade()else{return};
   let ui=w.global::<Social>();
   if op=="chat_open"{roster(&w);}
   ui.set_error("".into());
   let Some(a)=agent.clone()else{ui.set_error("Agent unavailable.".into());return};
   let body=json!({"op":op.as_str(),"id":id.as_str(),"value":value.as_str(),"server":reference.as_str(),"save":save,"field":field.as_str()});
   let weak=weak.clone();
   rt.spawn(async move{
       if a.call::<Value>("friends_chat",body).await.is_err(){
           let _=weak.upgrade_in_event_loop(|w|w.global::<Social>().set_error("Social service unavailable.".into()));
       }
   });
 });
    let weak = w.as_weak();
    s.on_search_projects(move |query, kind, more| {
        let Some(w) = weak.upgrade() else { return };
        let ui = w.global::<Social>();
        let Some(agent) = search_agent.clone() else {
            ui.set_error("Modrinth search unavailable.".into());
            return;
        };
        let sequence = ui.get_project_request().wrapping_add(1);
        ui.set_project_request(sequence);
        let offset = if more { ui.get_projects().row_count() } else { 0 };
        if !more { ui.set_projects(model(Vec::new())); }
        ui.set_project_loading(true);
        let weak = weak.clone();
        let peer = ui.get_peer();
        let kind = kind.to_string();
        search_rt.spawn(async move {
            let result = agent.call::<Vec<Value>>("modrinth_search",
                json!({"query":query.as_str(),"project_type":kind,"limit":12,"offset":offset})).await;
            let _ = weak.upgrade_in_event_loop(move |w| {
                let ui = w.global::<Social>();
                if ui.get_project_request() != sequence || ui.get_peer() != peer || ui.get_panel() != "modrinth" {
                    return;
                }
                ui.set_project_loading(false);
                let Ok(items) = result else {
                    ui.set_error("Couldn't search Modrinth. Try again.".into());
                    return;
                };
                ui.set_project_more(items.len() == 12);
                let mut projects: Vec<_> = ui.get_projects().iter().collect();
                for item in items {
                    let id = item["project_id"].as_str().unwrap_or_default();
                    if id.is_empty() || !id.bytes().all(|b| b.is_ascii_alphanumeric()) { continue; }
                    let versions = item["versions"].as_array().into_iter().flatten()
                        .filter_map(Value::as_str).rev().take(5).collect::<Vec<_>>().join(", ");
                    projects.push(SocialProject {
                        title: string(&item["title"]), description: string(&item["description"]),
                        versions: versions.into(),
                        icon: item["icon_path"].as_str().and_then(|path| Image::load_from_path(path.as_ref()).ok()).unwrap_or_default(),
                        url: format!("https://modrinth.com/{kind}/{id}").into(),
                    });
                }
                ui.set_projects(model(projects));
            });
        });
    });
    let weak = w.as_weak();
    s.on_route(move |op, value| {
        let Some(w) = weak.upgrade() else { return };
        let ui = w.global::<Social>();
        match op.as_str() {
            "url" => {
                if value.starts_with("https://modrinth.com/")
                    || value.starts_with("https://nlc-friends.aboumazoued.workers.dev/")
                {
                    w.invoke_open_url(value);
                }
            }
            "redact" => notices::clear_friends(&w),
            "play" => w.set_current_tab("Play".into()),
            "friends" => {
                w.set_current_tab("Friends".into());
                ui.set_active(false);
            }
            "expand" => {
                w.set_current_tab("Friends".into());
                ui.set_drawer(false);
                ui.set_active(true);
            }
            "dock" => {
                w.set_notifications_open(false);
                ui.set_active(false);
                ui.set_drawer(true);
            }
            "join" => {
                ui.invoke_close();
                w.set_current_tab("Friends".into());
                w.global::<Friends>().invoke_send(
                    "join".into(),
                    value,
                    "".into(),
                    "".into(),
                    false,
                );
            }
            "mods" => {
                ui.set_panel("modrinth".into());
                ui.set_project_query("".into());
                ui.set_project_kind("mod".into());
                ui.invoke_search_projects("".into(), "mod".into(), false);
            }
            "install" => INSTALL.with_borrow(|x| {
                if ui.get_installs().iter().any(|c| c.id == value && c.enabled) {
                    w.invoke_modrinth_install(
                        string(&x["project"]),
                        string(&x["title"]),
                        string(&x["type"]),
                        value.clone(),
                        x["installation_versions"][value.as_str()].as_str()
                            .map(SharedString::from).unwrap_or_else(|| string(&x["version"])),
                    );
                }
            }),
            "draft" => {
                let weak = w.as_weak();
                let peer = ui.get_peer();
                let evidence = ui.get_evidence();
                slint::spawn_local(async move {
                    let file = rfd::AsyncFileDialog::new()
                        .set_file_name("NLC-report.eml")
                        .save_file()
                        .await;
                    if let (Some(w), Some(file)) = (weak.upgrade(), file) {
                        let s = w.global::<Social>();
                        if s.get_peer() == peer
                            && s.get_evidence() == evidence
                            && !evidence.is_empty()
                        {
                            s.invoke_run(
                                "draft".into(),
                                file.path().to_string_lossy().as_ref().into(),
                                "".into(),
                            );
                        }
                    }
                })
                .ok();
            }
            "pick" | "identify" => {
                let identify = op == "identify";
                let weak = w.as_weak();
                let peer = ui.get_peer();
                slint::spawn_local(async move {
                    let file = if identify {
                        rfd::AsyncFileDialog::new().add_filter(
                            "Look up a Modrinth file by hash",
                            &["jar", "mrpack", "zip"],
                        )
                    } else {
                        rfd::AsyncFileDialog::new()
                            .add_filter("Screenshot", &["png", "jpg", "jpeg", "webp"])
                    }
                    .pick_file()
                    .await;
                    if let (Some(w), Some(file)) = (weak.upgrade(), file) {
                        let s = w.global::<Social>();
                        if s.get_peer() == peer {
                            s.invoke_run(
                                (if identify { "identify" } else { "preview" }).into(),
                                file.path().to_string_lossy().as_ref().into(),
                                "".into(),
                            );
                        }
                    }
                })
                .ok();
            }
            _ => {}
        }
    });
}
