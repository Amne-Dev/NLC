//! Session history owns operation state. Toasts are short-lived presentations of those records.
use crate::{MainWindow, NotificationItemData as Item};
use slint::{ComponentHandle, Model, VecModel};
use std::{
    cell::RefCell,
    rc::Rc,
    time::{Duration, Instant},
};

const LIMIT: usize = 100;
const EXIT: Duration = Duration::from_millis(140);

struct Record {
    item: Item,
    created: Instant,
    updated: Instant,
    popup: bool,
    due: Option<Instant>,
    hovered: Option<Instant>,
}

#[derive(Default)]
struct Inbox {
    rows: Vec<Record>,
    timer: slint::Timer,
}

thread_local! {
    // Slint callbacks and IPC deliveries both run on the window thread.
    static INBOX: RefCell<Inbox> = RefCell::default();
}

fn lifetime(item: &Item) -> Option<Duration> {
    if item.active {
        return None;
    }
    let secs = match item.status.as_str() {
        _ if !item.action.is_empty() => 10,
        "error" => 10,
        "warning" => 7,
        "completed" => 4,
        _ => 5,
    };
    Some(Duration::from_secs(secs))
}

fn age(elapsed: Duration) -> String {
    match elapsed.as_secs() {
        0..60 => "Just now".into(),
        s @ 60..3600 => format!("{}m ago", s / 60),
        s @ 3600..86400 => format!("{}h ago", s / 3600),
        s => format!("{}d ago", s / 86400),
    }
}

impl Record {
    fn hide(&mut self, now: Instant, animated: bool) {
        if !self.popup || self.item.leaving {
            return;
        }
        self.hovered = None;
        self.item.leaving = animated;
        self.popup = animated;
        self.due = animated.then_some(now + EXIT);
    }

    fn hover(&mut self, now: Instant, inside: bool) {
        if !self.popup || self.item.leaving {
            return;
        }
        if inside {
            self.hovered.get_or_insert(now);
        } else if let Some(start) = self.hovered.take() {
            if let Some(due) = self.due.as_mut() {
                *due += now.duration_since(start);
            }
        }
    }
}

impl Inbox {
    fn put(&mut self, mut item: Item, now: Instant) {
        let old = self.rows.iter().position(|r| r.item.id == item.id);
        let mut previous = old.map(|i| self.rows.remove(i));
        let ongoing = previous.as_ref().is_some_and(|r| r.item.active);
        if let Some(ref mut r) = previous {
            if ongoing && item.active {
                if item.progress < 0.0 {
                    item.progress = r.item.progress;
                }
                if item.task.is_empty() {
                    item.task = r.item.task.clone();
                }
                item.is_read = r.item.is_read;
                item.leaving = r.item.leaving;
                r.item = item;
                r.updated = now;
                self.rows.insert(old.unwrap(), previous.unwrap());
                return;
            }
        }
        let due = lifetime(&item).map(|delay| now + delay);
        let created = previous
            .as_ref()
            .filter(|_| ongoing)
            .map_or(now, |r| r.created);
        let hovered = previous.and_then(|r| r.hovered).map(|_| now);
        self.rows.insert(
            0,
            Record {
                item,
                created,
                updated: now,
                popup: true,
                due,
                hovered,
            },
        );
        let mut finished = 0;
        self.rows.retain(|r| {
            if r.item.active {
                return true;
            }
            finished += 1;
            finished <= LIMIT
        });
    }

    fn visible(&mut self, now: Instant, limit: usize, open: bool, motion: bool) -> Vec<Item> {
        let mut candidates = Vec::new();
        for (index, r) in self.rows.iter_mut().enumerate() {
            if !r.popup {
                continue;
            }
            if open || (r.item.leaving && (!motion || r.due <= Some(now))) {
                r.popup = false;
                r.hovered = None;
                continue;
            }
            if r.hovered.is_none() && r.due.is_some_and(|d| d <= now) {
                r.hide(now, motion);
            }
            if r.popup {
                candidates.push(index);
            }
        }
        candidates.sort_by_key(|&i| {
            let item = &self.rows[i].item;
            item.status != "error" && item.action.is_empty()
        });
        for i in candidates.drain(limit.min(candidates.len())..) {
            self.rows[i].popup = false;
            self.rows[i].hovered = None;
        }
        candidates.sort_unstable();
        candidates
            .into_iter()
            .enumerate()
            .map(|(rank, i)| {
                let mut item = self.rows[i].item.clone();
                item.rank = rank as i32;
                item
            })
            .collect()
    }

    fn render(&mut self, w: &MainWindow) {
        let now = Instant::now();
        let open = w.get_notifications_open();
        let items = self.visible(
            now,
            w.get_toast_limit().max(1) as usize,
            open,
            w.get_smooth_animations(),
        );
        w.set_unread_notifications(self.rows.iter().filter(|r| !r.item.is_read).count() as i32);
        if open {
            let filter = w.get_notification_filter();
            w.set_notification_friends(
                self.rows
                    .iter()
                    .filter(|r| r.item.category == "Friends")
                    .count() as i32,
            );
            w.set_notification_total(self.rows.len() as i32);
            w.set_active_downloads_count(
                self.rows
                    .iter()
                    .filter(|r| r.item.category == "Downloads")
                    .count() as i32,
            );
            w.set_notification_sessions(
                self.rows
                    .iter()
                    .filter(|r| r.item.category == "Sessions")
                    .count() as i32,
            );
            let history = self
                .rows
                .iter()
                .filter(|r| filter == "All" || r.item.category == filter)
                .map(|r| {
                    let mut row = r.item.clone();
                    row.timestamp = age(now.duration_since(r.updated)).into();
                    row
                })
                .collect::<Vec<_>>();
            sync(&w.get_notifications(), history, false);
        }
        sync(&w.get_active_toasts(), items, true);
        self.timer.stop();
        let next = self
            .rows
            .iter()
            .filter(|r| r.popup && r.hovered.is_none())
            .filter_map(|r| r.due)
            .min();
        let wake = if open && !self.rows.is_empty() {
            Some(now + Duration::from_secs(30))
        } else {
            next
        };
        if let Some(at) = wake {
            let weak = w.as_weak();
            self.timer.start(
                slint::TimerMode::SingleShot,
                at.saturating_duration_since(now)
                    .max(Duration::from_millis(1)),
                move || {
                    if let Some(w) = weak.upgrade() {
                        change(&w, |_| {});
                    }
                },
            );
        }
    }
}

// Preserve popup components by ID. Only rank changes when another card moves above one.
fn sync(model: &slint::ModelRc<Item>, mut rows: Vec<Item>, stable: bool) {
    let Some(model) = model.as_any().downcast_ref::<VecModel<Item>>() else {
        return;
    };
    if stable {
        for i in (0..model.row_count()).rev() {
            let old = model.row_data(i).unwrap();
            if let Some(pos) = rows.iter().position(|r| r.id == old.id) {
                let next = rows.remove(pos);
                if old != next {
                    model.set_row_data(i, next);
                }
            } else {
                model.remove(i);
            }
        }
        for r in rows {
            model.push(r);
        }
    } else {
        while model.row_count() > rows.len() {
            model.remove(model.row_count() - 1);
        }
        for (i, r) in rows.into_iter().enumerate() {
            if i == model.row_count() {
                model.push(r);
            } else if model.row_data(i).as_ref() != Some(&r) {
                model.set_row_data(i, r);
            }
        }
    }
}

fn change(win: &MainWindow, f: impl FnOnce(&mut Vec<Record>)) {
    INBOX.with_borrow_mut(|inbox| {
        f(&mut inbox.rows);
        inbox.render(win);
    });
}

fn publish(win: &MainWindow, item: Item) {
    INBOX.with_borrow_mut(|inbox| {
        let quiet =
            item.category == "Friends" && win.global::<crate::Friends>().get_status() == "DND";
        inbox.put(item, Instant::now());
        if quiet {
            if let Some(row) = inbox.rows.first_mut() {
                row.popup = false;
                row.due = None;
            }
        }
        inbox.render(win);
    });
}

fn notice(id: &str, title: &str, detail: &str, status: &str) -> Item {
    let status = if status == "failed" { "error" } else { status };
    let category = if id.starts_with("friend-") {
        "Friends"
    } else if id.starts_with("dl-") {
        "Downloads"
    } else if id.starts_with("sess-") || id.starts_with("launch-") {
        "Sessions"
    } else {
        "System"
    };
    Item {
        id: id.into(),
        title: title.into(),
        description: detail.into(),
        category: category.into(),
        status: status.into(),
        progress: -1.,
        error: if status == "error" {
            detail.into()
        } else {
            Default::default()
        },
        ..Default::default()
    }
}

pub fn push_toast(win: &MainWindow, id: &str, title: &str, detail: &str, status: &str) {
    publish(win, notice(id, title, detail, status));
}

pub fn clear_friends(win: &MainWindow) {
    change(win, |rows| rows.retain(|r| r.item.category != "Friends"));
}

pub fn message(win: &MainWindow, peer: &str, name: &str, preview: &str) {
    let mut item = notice(&format!("friend-chat-{peer}"), name, preview, "info");
    item.action = "Reply".into();
    publish(win, item);
}
pub fn friend_request(win: &MainWindow, id: &str, tag: &str) {
    let mut item = notice(
        &format!("friend-request-{id}"),
        "Friend request",
        tag,
        "info",
    );
    item.action = "Review".into();
    publish(win, item);
}

pub fn update_available(win: &MainWindow, version: &str) {
    let mut item = notice(
        "updater",
        "Ready to restart",
        &format!("Version {version} is verified. Dismiss to install later."),
        "info",
    );
    item.action = "Restart & Update".into();
    publish(win, item);
}

pub fn download(
    win: &MainWindow,
    id: &str,
    title: &str,
    detail: &str,
    status: &str,
    progress: f32,
    task: &str,
) {
    let mut item = notice(id, title, detail, status);
    item.active = matches!(status, "normal" | "paused");
    item.paused = status == "paused";
    item.task = task.into();
    item.progress = progress.clamp(-1., 100.);
    publish(win, item);
}

// Install RPCs can finish without a final progress event. Prefer the event when present.
pub fn finish_install(win: &MainWindow, project: &str, title: &str, error: Option<&str>) {
    let id = format!("dl-proj-{project}");
    if INBOX.with_borrow(|inbox| {
        inbox
            .rows
            .iter()
            .any(|r| r.item.id == id.as_str() && r.item.active)
    }) {
        match error {
            Some(err) => push_toast(win, &id, title, err, "error"),
            None => push_toast(win, &id, title, "Installation complete", "completed"),
        }
    }
}

pub fn task(id: &str) -> Option<(String, bool)> {
    INBOX.with_borrow(|inbox| {
        inbox
            .rows
            .iter()
            .find(|r| r.item.id == id && r.item.active && !r.item.task.is_empty())
            .map(|r| (r.item.task.to_string(), r.item.paused))
    })
}

pub fn wire(w: &MainWindow) {
    w.set_notifications(Rc::new(VecModel::<Item>::default()).into());
    w.set_active_toasts(Rc::new(VecModel::<Item>::default()).into());
    let weak = w.as_weak();
    w.on_refresh_notices(move || {
        if let Some(w) = weak.upgrade() {
            change(&w, |_| {});
        }
    });
    let weak = w.as_weak();
    w.on_clear_notifications(move || {
        if let Some(w) = weak.upgrade() {
            change(&w, |rows| rows.retain(|r| r.item.active));
        }
    });
    let weak = w.as_weak();
    w.on_dismiss_notification(move |id| {
        if let Some(w) = weak.upgrade() {
            change(&w, |rows| rows.retain(|r| r.item.id != id || r.item.active));
        }
    });
    let weak = w.as_weak();
    w.on_dismiss_toast(move |id| {
        if let Some(w) = weak.upgrade() {
            change(&w, |rows| {
                if let Some(r) = rows.iter_mut().find(|r| r.item.id == id) {
                    r.hide(Instant::now(), w.get_smooth_animations());
                }
            });
        }
    });
    // Row visibility can change during layout. Defer model edits until layout finishes.
    let weak = w.as_weak();
    w.on_notice_seen(move |id| {
        let id = id.to_string();
        let _ = weak.upgrade_in_event_loop(move |w| {
            change(&w, |rows| {
                for r in rows {
                    if id.is_empty() || r.item.id == id.as_str() {
                        r.item.is_read = true;
                    }
                }
            })
        });
    });
    let hover = |inside: bool| {
        let weak = w.as_weak();
        move |id: slint::SharedString| {
            let id = id.to_string();
            let _ = weak.upgrade_in_event_loop(move |w| {
                change(&w, |rows| {
                    if let Some(r) = rows.iter_mut().find(|r| r.item.id == id.as_str()) {
                        r.hover(Instant::now(), inside);
                    }
                })
            });
        }
    };
    w.on_pause_toast(hover(true));
    w.on_resume_toast(hover(false));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hidden_download_keeps_progress_and_reports_completion() {
        let mut inbox = Inbox::default();
        let now = Instant::now();
        let mut item = notice("dl-a", "A", "", "normal");
        item.active = true;
        item.progress = 42.;
        item.task = "task".into();
        inbox.put(item.clone(), now);
        inbox.rows[0].hide(now, false);
        inbox.rows[0].item.is_read = true;
        item.progress = -1.;
        item.paused = true;
        inbox.put(item, now);
        assert!(inbox.visible(now, 3, false, false).is_empty());
        assert_eq!(inbox.rows[0].item.progress, 42.);
        assert!(inbox.rows[0].item.is_read);
        inbox.put(notice("dl-a", "A", "", "completed"), now);
        assert_eq!(inbox.rows.len(), 1);
        assert!(!inbox.visible(now, 3, false, false)[0].is_read);
    }

    #[test]
    fn hover_freezes_timeout_and_exit_finishes() {
        let mut inbox = Inbox::default();
        let now = Instant::now();
        inbox.put(notice("saved", "", "", "completed"), now);
        inbox.rows[0].hover(now, true);
        let later = now + Duration::from_secs(20);
        assert_eq!(inbox.visible(later, 3, false, true).len(), 1);
        inbox.rows[0].hover(later, false);
        let end = later + Duration::from_secs(4);
        assert!(inbox.visible(end, 3, false, true)[0].leaving);
        assert!(inbox.visible(end + EXIT, 3, false, true).is_empty());
    }

    #[test]
    fn history_cap_preserves_active_and_opening_drawer_retires_popups() {
        let mut inbox = Inbox::default();
        let now = Instant::now();
        let mut item = notice("dl-1", "", "", "normal");
        item.active = true;
        inbox.put(item, now);
        for i in 0..120 {
            inbox.put(notice(&i.to_string(), "", "", "info"), now);
        }
        assert_eq!(inbox.rows.len(), LIMIT + 1);
        assert!(inbox.rows.last().unwrap().item.active);
        let cards = inbox.visible(now, 3, false, false);
        assert_eq!(cards.len(), 3);
        assert_eq!(cards[0].id, "119");
        assert!(inbox.visible(now, 3, true, false).is_empty());
        assert!(inbox.visible(now, 3, false, false).is_empty());
    }
}
