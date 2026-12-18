"""Opt-in Friends client. Never send Minecraft logs or game credentials to the hub."""

import hashlib
import ipaddress
import json
import os
import queue
import random
import re
import socket
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlparse


from . import servers


POLICY = "social-2"


def canonical(address):
    host, port = servers.parse_address(address)
    host = host.lower().rstrip(".")
    return (
        servers.quick_play_address(host)
        if port in (None, 25565)
        else (servers.quick_play_address(host) + ":" + str(port))
    )


def fingerprint(address):
    return hashlib.sha256(canonical(address).encode()).hexdigest()


def public_address(address):
    import dns.resolver

    address = canonical(address)
    host, port = servers.parse_address(address)

    def check(name):
        records = socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)
        if not records:
            raise ValueError("Unresolved destination.")
        for record in records:
            ip = ipaddress.ip_address(record[4][0])
            if (
                not ip.is_global
                or ip.is_multicast
                or ip.is_reserved
                or getattr(ip, "ipv4_mapped", None)
            ):
                raise ValueError("Only public servers can be shared.")

    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith(
            (".local", ".localhost", ".internal", ".lan", ".home.arpa")
        ):
            raise ValueError("Only public servers can be shared.")
        if not port:
            try:
                records = dns.resolver.resolve(
                    "_minecraft._tcp." + host + ".", "SRV", lifetime=2
                )
            except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
                records = ()
            for entry in records:
                check(str(entry.target))
            if records:
                try:
                    check(host)
                except socket.gaierror as exc:
                    if exc.errno != socket.EAI_NONAME:
                        raise
                return address
    check(host)
    return address


# Match the client logger prefix before looking at the message. Chat and server
# thread text must never be interpreted as a destination or a confirmation.
CLIENT = re.compile(
    r"^\[\d\d:\d\d:\d\d\] \[(?:Render thread|Client thread|Netty Client IO #\d+)/(?:INFO|WARN|ERROR)\](?: \[(?:minecraft/)?[\w.$]+/?\])?: (.*)$"
)


class Game:
    def __init__(self, version, loader):
        self.version, self.loader = version, loader
        self.pending = self.address = ""
        self.activity = "Launching"
        self.since = 0

    def feed(self, line):
        match = CLIENT.fullmatch(line)
        if not match:
            return False
        msg = match[1]
        if msg.startswith("Connecting to "):
            self.address = self.pending = ""
            self.activity = "Playing"
            parts = re.fullmatch(r"Connecting to ([\w.:\[\]-]+), (\d+)", msg)
            if parts:
                try:
                    host, _ = servers.parse_address(parts[1])
                    self.pending = canonical(
                        servers.quick_play_address(host) + ":" + parts[2]
                    )
                    self.since = time.monotonic()
                except ValueError:
                    pass
        elif msg.startswith(
            ("Starting integrated minecraft server", "Starting integrated server")
        ):
            self.activity, self.pending, self.address = "Singleplayer", "", ""
        elif msg.startswith(
            (
                "Disconnected",
                "Lost connection",
                "Disconnecting",
                "Failed to connect",
                "Couldn't connect",
                "Connection lost",
                "Stopping server",
                "Stopping!",
                "Stopping singleplayer",
                "Realms",
                "Connecting to Realms",
            )
        ):
            self.activity, self.pending, self.address = "Playing", "", ""
        elif self.pending and re.fullmatch(
            r"(?:Loaded \d+ advancements|Joining world|Received \d+ recipes)", msg
        ):
            if time.monotonic() - self.since <= 90:
                self.activity, self.address = "Multiplayer", self.pending
            self.pending = ""
        else:
            return False
        return True


def _service_origin():
    raw = os.getenv(
        "NLC_FRIENDS_URL", "https://nlc-friends.aboumazoued.workers.dev"
    ).rstrip("/")
    # Only public origins may participate in storage identifiers or requests.
    # Leave Friends unavailable on a bad override without blocking launcher startup.
    try:
        parsed = urlparse(raw)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or raw != f"{parsed.scheme}://{parsed.netloc}"
            or "\\" in parsed.netloc
            or any(c.isspace() for c in raw)
            or parsed.port == 0
        ):
            return ""
        if parsed.scheme == "https" or (
            parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")
        ):
            return raw
    except ValueError:
        pass
    return ""


def _keyring_account(path, origin):
    # Public account label, never a password or encryption key. Keep the exact
    # legacy bytes so existing OS keyring entries and cached identities resolve.
    label = hashlib.sha256(usedforsecurity=False)
    label.update(str(path.resolve()).encode("utf-8"))
    label.update(origin.encode("utf-8"))
    return label.hexdigest()


class Friends:
    def __init__(self, directory, emit, config, launch, save, clipboard):
        self.url = _service_origin()
        self.emit, self.config, self.launch, self.save, self.clipboard = (
            emit,
            config,
            launch,
            save,
            clipboard,
        )
        self.path = Path(directory) / "friends.json"
        self.keyring_account = _keyring_account(self.path, self.url)
        self.lock = threading.RLock()
        self.auth = threading.RLock()
        self.games = {}
        self.game_active = False
        self.known = {}
        self.snapshot = {}
        self.access = ""
        self.until = 0
        self.connected = False
        self.ws = None
        self.commands = queue.Queue(maxsize=1024)
        self.approved = False
        self.chat = None
        self.restored = None
        self.retired = False
        self.generation = 0
        self.preview = None
        self.prefs = {}
        self.streamer = False
        self.idle = False
        self.cache = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("key") == self.keyring_account:
                self.cache = data
                self.known = data.get("known", {})
                self.snapshot = data.get("snapshot", {})
        except (OSError, ValueError):
            pass
        self.enabled = bool(self.cache)
        self.worker = None

    def store(self, data=None):
        import keyring

        if data is None:
            entry = keyring.get_password("NLC Friends", self.keyring_account)
            return json.loads(entry or "{}")
        keyring.set_password("NLC Friends", self.keyring_account, json.dumps(data))

    def persist(self):
        with self.lock:
            snap = dict(self.snapshot)
            snap["rows"] = [
                {k: r[k] for k in ("tag", "kind", "id", "verified", "head") if k in r}
                for r in snap.get("rows", [])
            ]
            self.path.parent.mkdir(exist_ok=True, parents=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"key": self.keyring_account, "known": self.known, "snapshot": snap}),
                encoding="utf-8",
            )
            tmp.replace(self.path)

    def send(self, **data):
        self.emit("friends", data)

    def request(self, op, **body):
        import requests
        if not self.url:
            raise ValueError("Friends service is not configured.")
        if not self.approved or self.retired:
            raise ValueError("Social consent required.")
        headers = {"X-NLC-Policy": POLICY}
        if op not in ("register", "login", "refresh", "recover", "poll"):
            with self.auth:
                if time.monotonic() >= self.until:
                    creds = self.store()
                    if not creds.get("refresh"):
                        raise ValueError("Sign in again.")
                    self.credentials(self.request("refresh", refresh=creds["refresh"]))
                headers["Authorization"] = "Bearer " + self.access
        response = requests.post(
            self.url + "/v1",
            json=dict(op=op, **body),
            headers=headers,
            timeout=(4, 8),
            allow_redirects=False,
        )
        if response.status_code in (429, 503) or response.status_code >= 500:
            raise requests.ConnectionError("Temporary service limit.")
        result = response.json()
        if not response.ok or result.get("error"):
            raise ValueError(result.get("error", "Friends unavailable."))
        return result

    def credentials(self, data):
        with self.auth:
            old = self.store()
            if data["uid"] != old.get("uid"):
                old = {}
            self.store(
                {
                    **old,
                    "uid": data["uid"],
                    "refresh": data["refresh"],
                    "recovery": data.get("recovery", old.get("recovery", "")),
                }
            )
            self.access, self.until = data["access"], time.monotonic() + 810

    def connect(self):
        import websocket

        if self.retired:
            return
        self.generation += 1
        generation = self.generation
        if self.ws:
            self.ws.abort()
        self.enabled = True
        self.persist()

        def listen():
            import requests
            delay = 2
            while self.enabled and generation == self.generation:
                ws = None
                try:
                    with self.auth:
                        if time.monotonic() >= self.until:
                            self.credentials(
                                self.request(
                                    "refresh", refresh=self.store().get("refresh", "")
                                )
                            )
                        token = self.access
                    ws = websocket.create_connection(
                        "ws" + self.url[4:] + "/v1",
                        timeout=10,
                        header={
                            "Authorization": "Bearer " + token,
                            "X-NLC-Policy": POLICY,
                        },
                    )
                    if generation != self.generation:
                        return
                    self.ws = ws
                    first = True
                    delay = 2
                    deadline = time.monotonic() + 60
                    pong = False
                    while generation == self.generation:
                        ws.settimeout(max(0.1, deadline - time.monotonic()))
                        try:
                            message = ws.recv()
                        except websocket.WebSocketTimeoutException:
                            message = None
                        if message == "":
                            if generation == self.generation:
                                self.until = 0
                            break
                        if message == "pong":
                            pong = False
                        elif message:
                            event = json.loads(message)
                            if generation != self.generation:
                                return
                            if "snapshot" in event:
                                self.connected = True
                                self.snapshot = event["snapshot"]
                                self.prefs = self.snapshot["prefs"]
                                self.persist()
                                self.send(
                                    snapshot=self.snapshot,
                                    connected=True,
                                    known=self.known,
                                )
                                self.submit({"op": "publish"})
                                if first:
                                    self.submit({"op": "chat_setup"})
                                    first = False
                            elif (
                                "mail" in event
                                or "delivery" in event
                                or "missing" in event
                            ):
                                self.submit({"op": "chat_receive", "event": event})
                            elif "presence" in event or "selfPresence" in event:
                                self.send(**event)
                        if time.monotonic() >= deadline:
                            if pong:
                                break
                            ws.send("ping")
                            pong = True
                            deadline = time.monotonic() + 60
                except ValueError as exc:
                    if str(exc) == "Sign in again.":
                        self.send(error="Device revoked. Sign in again.")
                        return
                except (
                    OSError,
                    websocket.WebSocketException,
                    requests.RequestException,
                    KeyError,
                ):
                    # Back off on transport failures, keeping secrets out of logs.
                    delay = max(delay, 2)
                finally:
                    if ws:
                        ws.shutdown()
                    if generation == self.generation:
                        self.connected = False
                        self.ws = None
                        self.send(connected=False)
                time.sleep(random.uniform(delay / 2, delay))
                delay = min(120, delay * 2)

        threading.Thread(target=listen, daemon=True, name="friends-presence").start()

    def game(self, session, action, line="", version="", loader=""):
        if not self.enabled:
            return
        with self.lock:
            if action == "start":
                self.games[session] = Game(version, loader)
            elif action == "end":
                self.games.pop(session, None)
            elif session in self.games:
                g = self.games[session]
                if action == "running":
                    g.activity = "Playing"
                    g.version = version or g.version
                elif not g.feed(line):
                    return
            else:
                return
        self.submit({"op": "publish"})

    def publish(self):
        import dns.exception

        ws = self.ws
        if not self.connected or not ws:
            return
        with self.lock:
            game = next(reversed(self.games.values()), None)
            activity = game.activity if game else "In launcher"
            address = game.address if game else ""
        msg = {"activity": activity, "private": self.streamer}
        if (
            self.idle
            and not game
            and not self.game_active
            and self.prefs.get("autoAway", True)
        ):
            msg["idle"] = True
        if self.streamer:
            msg["activity"] = "In launcher"
        if address and not self.streamer:
            key = fingerprint(address)
            if key not in self.known:
                self.known[key] = address
                if len(self.known) > 100:
                    del self.known[next(iter(self.known))]
                self.persist()
                self.send(known=self.known)
            mode = self.prefs.get("exceptions", {}).get(key, self.prefs.get("sharing"))
            if mode == "Private" or self.prefs.get("paused"):
                msg["activity"] = "Playing"
            elif mode == "Multiplayer":
                msg["key"] = key
            if (
                mode == "Share"
                and not self.prefs.get("paused")
                and self.prefs.get("status") in ("Online", "DND")
            ):
                try:
                    public_address(address)
                    name = next(
                        (
                            row["name"]
                            for row in self.config().get("launch_servers", [])
                            if fingerprint(row["address"]) == key
                        ),
                        "",
                    )
                    if address.lower() in name.lower() or re.search(r"[.:/]", name):
                        name = ""
                    msg.update(
                        key=key,
                        address=address,
                        label=name or "Public server",
                        version=game.version,
                        loader=game.loader,
                    )
                except (OSError, ValueError, dns.exception.DNSException):
                    msg["activity"] = "Playing"
        with self.lock:
            if (
                game is next(reversed(self.games.values()), None)
                and (not game or game.address == address)
                and not (self.streamer and not msg["private"])
            ):
                ws.send(json.dumps(msg))

    def authorize(self, op, provider):
        data = self.request(op, provider=provider)
        webbrowser.open(data["url"])

        def wait():
            import requests
            for _ in range(60):
                time.sleep(5)
                try:
                    result = self.request("poll", poll=data["poll"])
                    if result.get("waiting"):
                        continue
                    if result.get("problem"):
                        self.send(error=result["problem"])
                        return
                    if result.get("unlinked"):
                        self.send(
                            error="No linked ID. Choose or create one, then link it in Friends."
                        )
                        return
                    if op == "login":
                        self.submit({"op": "authenticated", "credentials": result})
                    else:
                        self.send(message="Account linked.")
                    return
                except (requests.RequestException, ValueError):
                    break
            self.send(error="Verification expired or failed.")

        threading.Thread(target=wait, daemon=True).start()

    def head(self):
        try:
            from PIL import Image

            cfg = self.config()
            path = cfg["profiles"][cfg.get("active_profile_index", 0)]["skin_path"]
            with Image.open(path) as skin:
                if skin.width == 64 and skin.height in (32, 64):
                    face = skin.convert("RGBA").crop((8, 8, 16, 16))
                    face.alpha_composite(skin.convert("RGBA").crop((40, 8, 48, 16)))
                    return face.convert("RGB").tobytes().hex()
        except (OSError, KeyError, IndexError, TypeError):
            pass
        return ""

    def handle(self, b):
        import requests
        op, value = b["op"], b.get("value", "")
        if op == "chat_setup":
            from .chat import Chat

            if not self.chat:
                self.chat = Chat(self)
            self.chat.enroll()
            return
        if op.startswith("chat_"):
            if (
                not self.chat
                and op == "chat_open"
                and (self.path.parent / "conversations.db").is_file()
            ):
                from .chat import Chat

                self.chat = Chat(self)
            if not self.chat:
                raise ValueError("Encrypted chat is starting.")
            self.chat.handle(b)
            return
        if op == "start":
            if self.enabled:
                self.send(snapshot=self.snapshot, connected=False, known=self.known)
                self.connect()
            return
        if op in ("login", "link", "relink"):
            self.authorize(op, value)
            return
        if op in ("register", "recover", "authenticated"):
            import keyring

            if keyring.get_keyring().priority <= 0:
                raise ValueError("OS credential storage unavailable.")
            if self.connected:
                raise ValueError("Already signed in.")
            if op == "authenticated":
                data = b["credentials"]
            elif op == "register":
                data = self.request(op, name=value, head=self.head())
            else:
                data = self.request(op, key=value.strip())
            if self.restored:
                self.restored(data)
                return
            self.credentials(data)
            self.snapshot, self.known = {}, {}
            self.connect()
            return
        if op == "publish":
            self.publish()
            return
        if op == "retry":
            if self.enabled:
                self.connect()
            return
        if op == "export":
            key = self.store().get("recovery")
            if not key:
                raise ValueError("Use your linked provider for recovery.")
            self.clipboard({"text": key})
            self.send(
                message="Recovery key copied. Store it privately and clear your clipboard."
            )
            return
        if not self.connected:
            raise ValueError("Friends is offline.")
        if op in ("join", "launch"):
            target = b["id"]
            if op == "launch" and (not self.preview or self.preview[0] != target):
                raise ValueError("Open the join preview again.")
            result = self.request(
                "join", id=target, ticket=self.preview[1] if op == "launch" else ""
            )
            address = public_address(result["address"])
            if op == "join":
                self.preview = (target, result["ticket"], address)
                self.send(
                    join={
                        "id": target,
                        "address": address,
                        "version": result["version"],
                        "loader": result["loader"],
                    }
                )
            else:
                if self.preview[2] != address:
                    raise ValueError("Server changed. Try again.")
                servers.installation(self.config(), value)
                if b.get("save"):
                    saved = self.save(
                        {
                            "operation": "save",
                            "name": address[:128],
                            "address": address,
                            "installation_id": value,
                        }
                    )
                    self.send(saved=saved)
                self.launch({"installation_id": value, "friend_address": address})
                self.preview = None
                self.send(launched=True)
            return
        if op == "idle":
            self.idle = bool(b.get("idle"))
            self.publish()
            return
        if op == "prefs":
            key = b["id"]
            args = {
                "key": key,
                "value": value
                if key in ("sharing", "status", "exception", "custom")
                else value == "true",
            }
            if key == "custom":
                from datetime import datetime, timedelta

                tomorrow = (datetime.now() + timedelta(days=1)).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                args["seconds"] = {
                    "0": 1800,
                    "1": 3600,
                    "2": 14400,
                    "3": max(1, int(tomorrow.timestamp() - time.time())),
                    "4": 0,
                }[b["server"]]
            if key == "contact":
                args.update(peer=b["server"], field=b["field"])
            if key == "exception":
                address = canonical(b["server"])
                args["server"] = fingerprint(address)
                self.known[args["server"]] = address
            try:
                self.request(op, **args)
                if key in ("custom", "status", "autoAway"):
                    self.send(message="Presence preferences saved.")
            except (requests.RequestException, ValueError, OSError):
                # A failed privacy update must not leave this session advertised.
                if self.ws:
                    self.ws.abort()
                self.streamer = True
                raise ValueError(
                    "Privacy update failed. Activity hidden until restart."
                )
        elif op == "request":
            self.request(op, tag=value.strip())
            self.send(message="Request sent if this player accepts requests.")
        elif op == "rename":
            self.request(op, name=value)
        elif op in ("accept", "remove", "block", "unblock", "revoke", "delete"):
            self.request(op, id=b.get("id", ""))
            if op == "delete":
                self.enabled = False
                self.generation += 1
                self.store({})
                self.path.unlink(missing_ok=True)
                self.snapshot, self.known, self.games = {}, {}, {}
                self.access, self.until, self.connected = "", 0, False
                self.send(deleted=True)
            elif op == "revoke":
                self.send(message="Other devices signed out.")

    def submit(self, b):
        if self.retired:
            return {"queued": False}
        if b.get("op") == "chat_cancel" and self.chat:
            self.chat.cancel.set()
            return {"queued": True}
        with self.lock:
            if self.worker is None:
                self.worker = threading.Thread(
                    target=self.run, daemon=True, name="friends-actions"
                )
                self.worker.start()
        try:
            self.commands.put_nowait(b)
        except queue.Full:
            if self.ws:
                self.ws.abort()
            self.send(error="Too many requests. Try again later.")
        return {"queued": True}

    def run(self):
        while True:
            try:
                command = self.commands.get()
                if self.retired or command["op"] == "stop":
                    if self.chat:
                        self.chat.close()
                    return
                self.handle(command)
            except ValueError as exc:
                self.send(progress=-1, error=str(exc)[:120])
            except Exception:  # noqa: BLE001 - isolate optional OS keyring and transport failures
                self.send(
                    error="Friends unavailable. Check your connection and credential storage."
                )
