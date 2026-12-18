"""Local consent and Minecraft-profile to Friends-identity routing."""

import hashlib
import json
import threading
import time
from pathlib import Path

from .friends import POLICY, Friends


class Social:
    def __init__(self, directory, emit, config, launch, save, clipboard):
        self.root = Path(directory)
        self.emit = emit
        self.config = config
        self.callbacks = (config, launch, save, clipboard)
        self.lock = threading.RLock()
        self.current = None
        self.active_games = set()
        self.profile = ""
        self.pending = None
        self.client_origin = Friends(directory, emit, *self.callbacks).url
        suffix = hashlib.sha256(self.client_origin.encode()).hexdigest()[:16]
        self.base = self.root / "social" / suffix
        self.index = self.base / "identities.json"
        try:
            self.data = json.loads(self.index.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {"accounts": {}, "choices": {}}
        initial = config()
        self.streamer = bool(initial.get("streamer_mode", initial.get("streamer_privacy", False)))

    @property
    def enabled(self):
        return self.current and self.current.enabled

    def persist(self):
        self.base.mkdir(parents=True, exist_ok=True)
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        tmp.replace(self.index)

    def status(self, **extra):
        self.emit(
            "friends",
            {
                "social": {
                    "accepted": self.data.get("policy") == POLICY,
                    "choices": [
                        {"id": uid, "tag": tag}
                        for uid, tag in self.data["accounts"].items()
                    ],
                    "provider": getattr(self, "provider", ""),
                    "profile": getattr(self, "name", ""),
                    **extra,
                }
            },
        )

    def migrate(self):
        old = Friends(self.root, self.emit, *self.callbacks)
        if not old.enabled or self.data.get("migrated"):
            return
        credentials = old.store()
        uid = credentials.get("uid") or old.snapshot.get("id")
        if uid and credentials.get("refresh"):
            credentials["uid"] = uid
            client = self.new(uid)
            client.store(credentials)
            client.snapshot, client.known = old.snapshot, old.known
            client.persist()
            self.data["accounts"][uid] = old.snapshot.get("tag", "Saved identity")
            self.data["migrated"] = True
            self.persist()
            old.store({})
            old.path.unlink(missing_ok=True)

    def new(self, uid=""):
        def publish(_, event):
            with self.lock:
                if client is not self.current:
                    return
                if "deleted" in event:
                    self.data["accounts"].pop(uid, None)
                    self.data["choices"] = {
                        k: v
                        for k, v in self.data["choices"].items()
                        if v.get("id") != uid
                    }
                    self.persist()
                    self.stop()
                    self.activate(True)
                    return
                if "snapshot" in event:
                    tag = event["snapshot"].get("tag")
                    if tag and tag != self.data["accounts"].get(uid):
                        self.data["accounts"][uid] = tag
                        self.persist()
                self.emit("friends", event)

        client = Friends(
            self.base / "identities" / (uid or "pending"), publish, *self.callbacks
        )
        client.streamer = self.streamer
        client.game_active = bool(self.active_games)
        client.approved = True

        def restored(data):
            with self.lock:
                if client is not self.current:
                    return
                self.pending = data
                self.status(
                    confirm=data.get("tag", "Verified identity"), target=data["uid"]
                )

        client.restored = restored
        return client

    def stop(self):
        old, self.current = self.current, None
        if old:
            old.retired = True
            if old.chat:
                old.chat.cancel.set()
            old.generation += 1
            old.enabled = False
            old.connected = False
            if old.ws:
                old.ws.abort()
            if not old.commands.full():
                old.commands.put_nowait({"op": "stop"})
        self.pending = None
        self.emit("friends", {"deleted": True})

    def choose(self, uid, data=None):
        if uid and not data and uid not in self.data["accounts"]:
            raise ValueError("Unknown identity.")
        previous = self.data["choices"].get(self.profile, {}).get("id")
        changing = bool(uid and previous and previous != uid)
        now = int(time.time())
        if (
            uid
            and previous != uid
            and self.data.get("changes", {}).get(self.profile, 0) > now
        ):
            self.emit(
                "friends",
                {
                    "error": "This profile can change Friends ID only once every seven days."
                },
            )
            return
        self.stop()
        self.current = self.new(uid)
        if data:
            self.current.credentials(data)
            self.current.snapshot = {"tag": data.get("tag", ""), "rows": []}
            self.current.enabled = True
            self.data["accounts"][uid] = data.get("tag", "Verified identity")
        if changing:
            self.data.setdefault("changes", {})[self.profile] = now + 7 * 86400
        if uid:
            self.data["choices"][self.profile] = {"id": uid}
        self.persist()
        self.status()
        if uid:
            self.current.submit({"op": "start"})

    def activate(self, force=False):
        with self.lock:
            if self.data.get("policy") != POLICY:
                self.status()
                return
            cfg = self.config()
            rows = cfg.get("profiles") or []
            idx = cfg.get("active_profile_index", cfg.get("current_profile_index", 0))
            if not isinstance(idx, int):
                idx = -1
            p = rows[idx] if 0 <= idx < len(rows) else {}

            def key(row):
                return hashlib.sha256(
                    (
                        str(row.get("type", "offline"))
                        + ":"
                        + str(
                            row.get("uuid")
                            or row.get("id")
                            or row.get("name")
                            or "guest"
                        )
                    ).encode()
                ).hexdigest()

            profile = key(p)
            if self.profile == profile and not force:
                return
            self.profile = profile
            self.name = p.get("name", "")
            self.provider = {
                "microsoft": "Microsoft",
                "ely.by": "Ely.by",
                "elyby": "Ely.by",
            }.get(str(p.get("type", "")).lower(), "")
            choice = self.data["choices"].get(profile, {})
            self.choose(choice.get("id", ""))
            if not choice and (self.provider or self.data["accounts"]):
                self.status(prompt=True)

    def game(self, session, action, *args, **kwargs):
        # Keep the idle override across identity switches without sharing addresses.
        with self.lock:
            if action == "start":
                self.active_games.add(session)
            elif action == "end":
                self.active_games.discard(session)
            client = self.current
            if client:
                client.game_active = bool(self.active_games)
        if client:
            client.game(session, action, *args, **kwargs)

    def submit(self, b):
        op = b["op"]
        with self.lock:
            if op == "start":
                self.activate()
            elif op == "consent":
                if b.get("value") != POLICY or not b.get("save"):
                    raise ValueError("Confirm eligibility and social terms.")
                self.data["policy"] = POLICY
                self.migrate()
                self.activate(True)
            elif self.data.get("policy") != POLICY:
                self.status()
            elif op == "choose":
                uid = b.get("id", "")
                data = (
                    self.pending
                    if self.pending and self.pending["uid"] == uid
                    else None
                )
                if (
                    data
                    and uid in self.data["accounts"]
                    and self.new(uid).store().get("refresh")
                    and b.get("value") != "restore"
                ):
                    data = None
                if uid or self.profile not in self.data["choices"]:
                    self.choose(uid, data)
            elif op == "publish":
                if self.current:
                    self.current.streamer = self.streamer
                    self.current.submit(b)
            elif self.current:
                return self.current.submit(b)
        return {"queued": True}
