"""Device-local chat. All mutations run on the Friends action queue."""

import hashlib
import io
import json
import os
import re
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageGrab, ImageOps

from .chat_store import Vault, decode, encode, pack, require, seal, unseal

CHUNK = 262144
MAX = 10_000_000
TYPES = ("mod", "modpack", "resourcepack")
REACTIONS = ("👍", "❤️", "😂", "🔥", "👀", "🎉")


def now():
    return int(time.time())


def image_bytes(data, thumbnail=False):
    require(len(data) <= MAX, "Screenshot exceeds 10 MB.")
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as source:
        require(
            source.width * source.height <= 24_000_000 and max(source.size) <= 10000,
            "Image dimensions exceed limits.",
        )
        img = ImageOps.exif_transpose(source).convert("RGB")
        img.info.clear()
        img.thumbnail(
            (320, 180) if thumbnail else (1920, 1920), Image.Resampling.LANCZOS
        )
        out = io.BytesIO()
        img.save(out, "WEBP", quality=75)
        require(out.tell() <= MAX, "Encoded image exceeds 10 MB.")
        return out.getvalue()


def project_icon(url):
    if not isinstance(url, str):
        return ""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "cdn.modrinth.com":
        return ""
    try:
        with requests.get(url, stream=True, timeout=3, allow_redirects=False) as response:
            if response.status_code != 200:
                return ""
            data = io.BytesIO()
            for part in response.iter_content(16384):
                data.write(part)
                if data.tell() > 256 * 1024:
                    return ""
            data.seek(0)
            with Image.open(data, formats=("PNG", "JPEG", "WEBP")) as icon:
                if max(icon.size) > 2048:
                    return ""
                icon.thumbnail((40, 40), Image.Resampling.LANCZOS)
                out = io.BytesIO()
                icon.convert("RGBA").save(out, format="PNG")
                return encode(out.getvalue())
    except (OSError, ValueError, Image.DecompressionBombError, requests.RequestException):
        return ""


def modrinth(value, with_icon=False, with_releases=False):
    """Resolve IDs independently. Shared cards never supply executable URLs."""
    u = urlsplit(value.strip())
    require(
        u.scheme == "https" and u.netloc == "modrinth.com",
        "Paste an HTTPS Modrinth link.",
    )
    m = re.fullmatch(
        r"/(mod|modpack|resourcepack)/([\w-]+)(?:/version/([\w.+-]+))?/?",
        u.path,
        re.ASCII,
    )
    require(m, "Choose a Modrinth mod, modpack or resource pack.")
    kind, project, version = m.groups()

    def fetch(path):
        r = requests.get(
            "https://api.modrinth.com/v2/" + path,
            headers={"User-Agent": "Amne-Dev/NLC social (web.get-nlc.tech)"},
            allow_redirects=False,
            timeout=12,
        )
        require(r.status_code == 200, "Modrinth project unavailable.")
        return r.json()

    meta = fetch("project/" + project)
    require(meta["project_type"] == kind)
    releases = fetch("project/" + project + "/version") if not version or with_releases else []
    v = (
        fetch("version/" + version)
        if version
        else next(
            (
                x
                for x in releases
                if x["version_type"] == "release"
            ),
            None,
        )
    )
    require(
        v and v["project_id"] == meta["id"] and v.get("files"),
        "No verified release for this project.",
    )
    file = next((f for f in v["files"] if f.get("primary")), v["files"][0])
    require(
        urlsplit(file["url"]).netloc == "cdn.modrinth.com"
        and urlsplit(file["url"]).path.startswith(
            "/data/" + meta["id"] + "/versions/" + v["id"] + "/"
        )
        and file["url"].startswith("https://")
        and re.fullmatch("[0-9a-f]{40}", file["hashes"]["sha1"]),
        "Unverified Modrinth download.",
    )
    return {
        "download": file["url"],
        "project": meta["id"],
        "version": v["id"],
        "type": kind,
        "title": meta["title"][:90],
        "description": str(meta.get("description") or "")[:240],
        "icon": project_icon(meta.get("icon_url")) if with_icon else "",
        "detail": kind
        + " • "
        + v["version_number"][:40]
        + " • "
        + ", ".join(v["game_versions"][:4])
        + " • "
        + ", ".join(v["loaders"][:4]),
        "url": f"https://modrinth.com/{kind}/{meta['id']}/version/{v['id']}",
        "project_url": f"https://modrinth.com/{kind}/{meta['id']}",
        "releases": [
            {"id": release["id"], "games": release["game_versions"], "loaders": release["loaders"]}
            for release in releases
            if with_releases and release.get("version_type") == "release"
            and release.get("project_id") == meta["id"] and release.get("files")
            and re.fullmatch("[A-Za-z0-9]{1,32}", release.get("id", ""))
        ],
        "games": v["game_versions"],
        "loaders": v["loaders"],
    }


class Chat:
    def __init__(self, client):
        self.c = client
        credentials = client.store()
        self.uid = credentials["uid"]
        path = client.path.parent / "conversations.db"
        if "vault" not in credentials:
            require(
                not path.exists(),
                "Restore the original device key to access this history.",
            )
            credentials["vault"] = encode(os.urandom(32))
            client.store(credentials)
        self.v = Vault(path, decode(credentials["vault"]), self.uid)
        self.db = self.v.db
        self.cancel = threading.Event()
        self.peer = self.query = self.first_unread = ""
        self.limit = 50
        self.last_typing = 0
        self.delays = {}
        self.draft = None
        self.report = None

    def close(self):
        self.cancel.set()
        self.db.close()

    def enroll(self):
        self.device = self.c.request("chat_keys", bundle=self.v.bundle(), zlib=1)[
            "device"
        ]
        self.c.ws.send('{"inbox":true}')
        pending = [
            r[0]
            for r in self.db.execute(
                "SELECT mid FROM messages WHERE status='waiting' OR (kind='image' AND status='delivered' AND stamp>?)",
                (now() - 604800,),
            )
        ]
        for offset in range(0, len(pending), 100):
            for r in self.c.request("chat_status", ids=pending[offset : offset + 100])[
                "states"
            ]:
                self.delivery(r)
        self.view()
        for (mid,) in self.db.execute(
            "SELECT mid FROM outbox ORDER BY rowid LIMIT 20"
        ).fetchall():
            self.c.submit({"op": "chat_retry", "server": mid})

    def permitted(self, peer, key, default=True):
        prefs = self.c.prefs
        local = prefs.get("contacts", {}).get(peer, {})
        if key == "muted":
            return local.get(key, False)
        return prefs.get(key, default) and local.get(key, True)

    def contacts(self):
        return {
            r["id"]: r["tag"]
            for r in self.c.snapshot.get("rows", [])
            if r["kind"] == "friend"
        }

    def view(self):
        counts = {}
        for peer, count, latest in self.db.execute(
            "SELECT peer,sum(unread),max(stamp) FROM messages GROUP BY peer"
        ):
            counts[peer] = {"unread": count, "stamp": latest}
        items = []
        if self.peer:
            data = self.db.execute(
                """SELECT mid,author,stamp,kind,body,status FROM messages
                WHERE peer=? AND instr(lower(json_extract(body,'$.text')),lower(?))>0 ORDER BY stamp DESC,rowid DESC LIMIT ?""",
                (self.peer, self.query, self.limit),
            ).fetchall()
            prev = None
            for mid, author, stamp, kind, body, status in reversed(data):
                v = json.loads(body)
                tm = time.localtime(stamp)
                date = time.strftime("%d %b", tm)
                reply = self.db.execute(
                    "SELECT body FROM messages WHERE mid=? AND peer=?",
                    (v.get("reply", ""), self.peer),
                ).fetchone()
                quote = json.loads(reply[0])["text"][:72] if reply else ""
                thumb = (
                    self.db.execute(
                        "SELECT thumb FROM media WHERE mid=?", (mid,)
                    ).fetchone()
                    if kind == "image"
                    else None
                )
                if thumb and not thumb[0]:
                    raw = self.db.execute(
                        "SELECT blob FROM media WHERE mid=?", (mid,)
                    ).fetchone()[0]
                    thumb = (image_bytes(raw, True),)
                    self.db.execute(
                        "UPDATE media SET thumb=? WHERE mid=?", (thumb[0], mid)
                    )
                card = v.get("card", {})
                items.append(
                    {
                        "id": mid,
                        "mine": author == self.uid,
                        "unread": mid == self.first_unread,
                        "grouped": bool(
                            prev
                            and prev[0] == author
                            and stamp - prev[1] < 300
                            and prev[2] == date
                        ),
                        "time": time.strftime("%H:%M", tm),
                        "date": date if not prev or prev[2] != date else "",
                        "text": v["text"],
                        "quote": quote,
                        "kind": kind,
                        "status": status,
                        "edited": v.get("edited", False),
                        "reactions": " ".join(v.get("reactions", {}).values()),
                        "thumb": encode(thumb[0]) if thumb else "",
                        "detail": card.get("detail", ""),
                        "description": card.get("description", ""),
                        "projectIcon": card.get("icon", ""),
                        "url": card.get("project_url") or card.get("url", ""),
                        "changeable": now() - stamp < 86400,
                    }
                )
                prev = (author, stamp, date)
        media = self.db.execute(
            "SELECT coalesce(sum(length(blob)),0) FROM media"
        ).fetchone()[0]
        self.db.commit()
        size = self.v.path.stat().st_size
        self.c.send(
            chat={
                "peer": self.peer,
                "rows": items,
                "counts": counts,
                "more": len(items) == self.limit,
                "usage": f"Database {size / 1048576:.1f} MiB • images {media / 1048576:.1f} MiB • {self.db.execute('SELECT count(*) FROM outbox').fetchone()[0]} pending",
            }
        )

    def delivery(self, r):
        with self.db:
            self.db.execute(
                "UPDATE messages SET status=? WHERE mid=? AND (status IN ('waiting','sending') OR (status='delivered' AND kind='image' AND ?='expired'))",
                (r["status"], r["id"], r["status"]),
            )

    def apply(self, peer, author, event, stamp, status):
        mid, kind = event["id"], event["kind"]
        incoming = author != self.uid
        if kind in ("text", "image", "card"):
            text = event["text"]
            require(isinstance(text, str) and 0 < len(text) <= 4000)
            record = {"text": text, "reply": str(event.get("reply", ""))[:36]}
            if kind == "image":
                require(
                    len(decode(event["key"])) == 32 and 0 < event["bytes"] <= MAX + 28
                )
                record.update(key=event["key"], bytes=event["bytes"], text="Screenshot")
            elif kind == "card":
                require(
                    event["type"] in TYPES
                    and all(
                        re.fullmatch("[A-Za-z0-9]{1,32}", event[k])
                        for k in ("project", "version")
                    )
                )
                url = f"https://modrinth.com/{event['type']}/{event['project']}/version/{event['version']}"
                try:
                    card = modrinth(url, with_icon=True)
                    record.update(card=card, text=card["title"])
                except (ValueError, KeyError, requests.RequestException):
                    record.update(text="Modrinth content unavailable")
            self.db.execute(
                "INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?,?,?)",
                (
                    mid,
                    peer,
                    author,
                    stamp,
                    kind,
                    pack(record),
                    status,
                    int(incoming and peer != self.peer),
                ),
            )
            return
        ref = event.get("ref", "")
        if kind == "read":
            if incoming:
                self.db.execute(
                    "UPDATE messages SET status='read' WHERE author=? AND peer=? AND stamp<=(SELECT stamp FROM messages WHERE mid=? AND peer=?)",
                    (self.uid, peer, ref, peer),
                )
            return
        row = self.db.execute(
            "SELECT author,stamp,body,kind FROM messages WHERE mid=? AND peer=?",
            (ref, peer),
        ).fetchone()
        if not row or row[3] == "deleted":
            return
        body = json.loads(row[2])
        if kind == "reaction":
            reaction = event["text"]
            require(reaction in REACTIONS)
            current = body.setdefault("reactions", {})
            if current.get(author) == reaction:
                current.pop(author)
            else:
                current[author] = reaction
        else:
            require(
                row[0] == author and stamp - row[1] <= 86400,
                "The 24-hour window has closed.",
            )
            if kind == "delete":
                body = {"text": "Message deleted"}
                self.db.execute("DELETE FROM media WHERE mid=?", (ref,))
                self.db.execute(
                    "UPDATE messages SET kind='deleted' WHERE mid=?", (ref,)
                )
            elif kind == "edit":
                require(row[3] == "text" and 0 < len(event["text"]) <= 4000)
                body.update(text=event["text"], edited=True)
        self.db.execute("UPDATE messages SET body=? WHERE mid=?", (pack(body), ref))

    def unavailable(self, notice):
        peer, mid = notice["src"], notice["mid"]
        if peer not in self.contacts():
            return
        require(str(uuid.UUID(mid)) == mid)
        kind = notice["kind"]
        text = {
            "image": "This image is no longer available. Ask the player to send it again.",
            "group": "Some earlier messages are no longer available.",
        }.get(kind, "This message is no longer available.")
        with self.db:
            if kind == "image":
                self.db.execute(
                    """UPDATE messages SET kind='unavailable',body=? WHERE mid=? AND peer=? AND author=? AND kind='image'
                    AND NOT EXISTS(SELECT 1 FROM media WHERE mid=?)""",
                    (pack({"text": text}), mid, peer, peer, mid),
                )
                self.db.execute(
                    "DELETE FROM state WHERE k LIKE ?", ("chunk:" + mid + ":%",)
                )
            if not self.db.execute("SELECT 1 FROM seen WHERE mid=?", (mid,)).fetchone():
                self.db.execute(
                    "INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?,?,?)",
                    (
                        mid,
                        peer,
                        peer,
                        notice["stamp"],
                        "unavailable",
                        pack({"text": text}),
                        "expired",
                        int(peer != self.peer),
                    ),
                )
                self.db.execute("INSERT INTO seen VALUES(?)", (mid,))
        if self.c.ws:
            self.c.ws.send(pack({"ack": mid}))
        self.view()

    def receive(self, frame):
        if "missing" in frame:
            return self.unavailable(frame["missing"])
        if "delivery" in frame:
            self.delivery(frame["delivery"])
            self.view()
            return
        env = frame["mail"]
        mid = env["mid"]
        peer = env["dst"] if env["src"] == self.uid else env["src"]
        if peer not in self.contacts():
            return
        require(str(uuid.UUID(mid)) == mid)
        if not self.db.execute("SELECT 1 FROM seen WHERE mid=?", (mid,)).fetchone():
            with self.db:
                first = not self.db.execute(
                    "SELECT 1 FROM pins WHERE peer=? AND device=?",
                    (env["src"], env["device"]),
                ).fetchone()
                event = self.v.decrypt(self.device, env)
                kind = event["kind"]
                if kind == "typing":
                    if self.permitted(peer, "typing") and peer == self.peer:
                        self.c.send(typing=peer)
                    return
                if not self.permitted(peer, "chat") or (
                    kind in ("card", "image") and not self.permitted(peer, kind)
                ):
                    return
                self.apply(
                    peer,
                    env["src"],
                    event,
                    env["stamp"],
                    "received" if env["src"] != self.uid else "sent",
                )
                self.db.execute("INSERT INTO seen VALUES(?)", (mid,))
            if first:
                self.c.send(
                    message="New encrypted chat device. Compare safety codes in chat settings."
                )
            if env["src"] != self.uid and kind in ("text", "card", "image"):
                if peer == self.peer and self.permitted(peer, "read", False):
                    self.c.submit({"op": "chat_read", "id": peer, "server": mid})
                if (
                    peer != self.peer
                    and not self.permitted(peer, "muted")
                    and self.c.prefs.get("notifications", True)
                ):
                    self.c.send(
                        incoming={
                            "id": peer,
                            "name": "" if self.c.streamer else self.contacts()[peer],
                            "preview": event["text"][:120]
                            if kind == "text"
                            and not self.c.streamer
                            and self.permitted(peer, "preview")
                            else "New message",
                        }
                    )
                if kind == "image" and self.c.prefs.get("auto"):
                    self.c.submit({"op": "chat_download", "id": peer, "server": mid})
        if self.c.ws and env["dst"] == self.uid:
            self.c.ws.send(pack({"ack": mid}))
        self.view()

    def transmit(self, mid):
        try:
            self._transmit(mid)
            self.delays.pop(mid, None)
        except (requests.RequestException, ValueError) as exc:
            if isinstance(exc, ValueError) and not str(exc).startswith(
                (
                    "Temporary storage",
                    "Rate limit",
                    "Daily screenshot allowance",
                    "Friends unavailable",
                )
            ):
                raise
            if self.c.retired:
                return
            delay = min(self.delays.get(mid, 5) * 2, 300)
            self.delays[mid] = delay

            def retry():
                if (
                    not self.c.retired
                    and self.c.connected
                    and self.delays.get(mid) == delay
                ):
                    self.c.submit({"op": "chat_retry", "server": mid})

            timer = threading.Timer(delay, retry)
            timer.daemon = True
            timer.start()
            with self.db:
                self.db.execute(
                    "UPDATE messages SET status='queued' WHERE mid=?", (mid,)
                )
            self.c.send(progress=-1)
            self.view()

    def _transmit(self, mid):
        row = self.db.execute(
            "SELECT peer,event,packet,stamp FROM outbox WHERE mid=?", (mid,)
        ).fetchone()
        if not row:
            return
        peer, raw, packet, stamp = row
        event = json.loads(raw)
        if now() - stamp > 604800:
            with self.db:
                self.db.execute("DELETE FROM outbox WHERE mid=?", (mid,))
                self.db.execute("DELETE FROM state WHERE k=?", ("upload:" + mid,))
                self.db.execute(
                    "UPDATE messages SET status='expired' WHERE mid=?", (mid,)
                )
            self.view()
            return
        if event["kind"] == "image" and not packet:
            raw = self.db.execute(
                "SELECT blob FROM media WHERE mid=?", (mid,)
            ).fetchone()[0]
            self.upload(peer, event, raw)
        if not packet:
            directory = self.c.request("chat_directory", id=peer)
            with self.db:
                packet = pack(self.v.encrypt(peer, self.device, event, directory))
                self.db.execute("UPDATE outbox SET packet=? WHERE mid=?", (packet, mid))
        try:
            answer = self.c.request("chat_send", **json.loads(packet))
        except ValueError as exc:
            if event["kind"] != "image" or str(exc) != "Incomplete upload.":
                raise
            # A reservation can expire after encryption but before the relay accepts the envelope.
            raw = self.db.execute(
                "SELECT blob FROM media WHERE mid=?", (mid,)
            ).fetchone()[0]
            self.upload(peer, event, raw)
            answer = self.c.request("chat_send", **json.loads(packet))
        with self.db:
            self.db.execute("DELETE FROM state WHERE k=?", ("upload:" + mid,))
            if event["kind"] not in ("text", "image", "card", "typing"):
                self.apply(peer, self.uid, event, stamp, "sent")
            self.db.execute(
                "UPDATE messages SET status=? WHERE mid=?", (answer["status"], mid)
            )
            self.db.execute("DELETE FROM outbox WHERE mid=?", (mid,))
        self.view()

    def compose(self, peer, kind, text="", ref="", extra=None):
        require(
            self.c.connected and peer in self.contacts(),
            "Choose a connected Friends identity and an accepted friend.",
        )
        require(
            len(text) <= 4000 and (kind not in ("text", "edit") or text.strip()),
            "Enter up to 4,000 characters.",
        )
        require(self.permitted(peer, "chat"), "Chat disabled.")
        mid = str(uuid.uuid4())
        data = {
            "id": mid,
            "kind": kind,
            "text": text,
            "ref": ref,
            "reply": ref if kind == "text" else "",
        }
        stamp = now()
        if kind == "typing":
            if time.monotonic() - self.last_typing < 3 or not self.permitted(
                peer, "typing"
            ):
                return
            self.last_typing = time.monotonic()
            directory = self.c.request("chat_directory", id=peer)
            with self.db:
                packet = self.v.encrypt(peer, self.device, data, directory)
            self.c.request("chat_send", **packet)
            return
        with self.db:
            if kind == "image":
                require(
                    self.draft and self.draft[0] == peer, "Preview the image first."
                )
                raw = self.draft[1]
                data.update(
                    text="Screenshot", key=encode(os.urandom(32)), bytes=len(raw) + 28
                )
                self.db.execute(
                    "INSERT INTO media VALUES(?,?,?)",
                    (mid, raw, image_bytes(raw, True)),
                )
                self.draft = None
            if kind == "card":
                card = modrinth(text)
                data.update({k: card[k] for k in ("type", "project", "version")})
                data["text"] = "Modrinth"
            if kind in ("text", "card", "image"):
                self.apply(peer, self.uid, data, stamp, "sending")
            self.db.execute(
                "INSERT INTO outbox VALUES(?,?,?,?,?)",
                (mid, peer, pack(data), "", stamp),
            )
        self.view()
        try:
            self.transmit(mid)
        except Exception:
            with self.db:
                self.db.execute(
                    "UPDATE messages SET status='failed' WHERE mid=? AND status!='cancelled'",
                    (mid,),
                )
            self.view()
            raise

    def upload(self, peer, event, raw):
        self.cancel.clear()
        mid = event["id"]
        # Persist one exact ciphertext so a resumed upload never mixes nonces.
        key = "upload:" + mid
        encrypted = self.v.get(key)
        data = decode(encrypted) if encrypted else seal(decode(event["key"]), raw, mid)
        if not encrypted:
            with self.db:
                self.v.set(key, encode(data))
        parts = self.c.request("chat_blob_start", id=peer, mid=mid, bytes=len(data))[
            "parts"
        ]
        for n, offset in enumerate(range(0, len(data) + CHUNK, CHUNK)):
            if self.cancel.is_set() or self.c.retired:
                with self.db:
                    self.db.execute("DELETE FROM outbox WHERE mid=?", (mid,))
                    self.db.execute("DELETE FROM state WHERE k=?", (key,))
                    self.db.execute(
                        "UPDATE messages SET status='cancelled' WHERE mid=?", (mid,)
                    )
                self.c.send(progress=-1)
                self.c.request("chat_blob_cancel", id=peer, mid=mid)
                raise ValueError("Upload cancelled.")
            if offset >= len(data):
                break
            if n not in parts:
                self.c.request(
                    "chat_blob_put",
                    id=peer,
                    mid=mid,
                    n=n,
                    data=encode(data[offset : offset + CHUNK]),
                )
            self.c.send(progress=min(100, int(100 * (offset + CHUNK) / len(data))))

        self.c.send(progress=-1)

    def download(self, peer, mid):
        self.cancel.clear()
        row = self.db.execute(
            "SELECT body FROM messages WHERE mid=? AND peer=? AND kind='image'",
            (mid, peer),
        ).fetchone()
        require(row)
        event = json.loads(row[0])
        chunks = []
        for n, offset in enumerate(range(0, event["bytes"], CHUNK)):
            require(
                not self.cancel.is_set() and not self.c.retired, "Download cancelled."
            )
            k = f"chunk:{mid}:{n}"
            data = self.v.get(k)
            if not data:
                try:
                    data = self.c.request("chat_blob_get", id=peer, mid=mid, n=n)[
                        "data"
                    ]
                except ValueError as exc:
                    if str(exc) != "Screenshot expired or deleted.":
                        raise
                    stamp = self.db.execute(
                        "SELECT stamp FROM messages WHERE mid=?", (mid,)
                    ).fetchone()[0]
                    self.c.send(progress=-1)
                    return self.unavailable(
                        {"src": peer, "mid": mid, "kind": "image", "stamp": stamp}
                    )
                with self.db:
                    self.v.set(k, data)
            chunks.append(decode(data))
            self.c.send(progress=min(100, int(100 * (offset + CHUNK) / event["bytes"])))
        raw = unseal(decode(event["key"]), b"".join(chunks), mid)
        thumb = image_bytes(raw, True)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO media VALUES(?,?,?)", (mid, raw, thumb)
            )
            self.db.execute(
                "DELETE FROM state WHERE k LIKE ?", ("chunk:" + mid + ":%",)
            )
        self.c.send(progress=-1)
        self.view()
        self.c.request("chat_blob_done", id=peer, mid=mid)

    def handle(self, b):
        op = b["op"].removeprefix("chat_")
        peer, text, ref = b.get("id", ""), b.get("value", ""), b.get("server", "")
        if op == "receive":
            return self.receive(b["event"])
        if op == "open":
            self.peer, self.limit, self.query = peer, 50, ""
            self.report = self.draft = None
            first = self.db.execute(
                "SELECT mid FROM messages WHERE peer=? AND unread=1 ORDER BY rowid LIMIT 1",
                (peer,),
            ).fetchone()
            self.first_unread = first[0] if first else ""
            if peer:
                row = self.db.execute(
                    "SELECT mid FROM messages WHERE peer=? AND unread=1 ORDER BY rowid DESC LIMIT 1",
                    (peer,),
                ).fetchone()
                with self.db:
                    self.db.execute(
                        "UPDATE messages SET unread=0 WHERE peer=?", (peer,)
                    )
                if row and self.c.connected and self.permitted(peer, "read", False):
                    self.c.submit({"op": "chat_read", "id": peer, "server": row[0]})
        elif op == "more":
            self.limit += 50
        elif op == "search":
            self.query, self.limit = text, 50
        elif op == "retry":
            return self.transmit(ref)
        elif op == "download":
            return self.download(peer, ref)
        elif op == "preview":
            if text == "clipboard":
                img = ImageGrab.grabclipboard()
                require(isinstance(img, Image.Image), "Copy an image first.")
                buf = io.BytesIO()
                img.save(buf, "PNG")
                raw = buf.getvalue()
            else:
                path = Path(text)
                require(
                    not text.startswith(("\\\\", "//"))
                    and path.is_file()
                    and path.stat().st_size <= MAX,
                    "Choose a local image up to 10 MB.",
                )
                raw = path.read_bytes()
            self.draft = (peer, image_bytes(raw))
            try:
                remaining = self.c.request("chat_budget")["remaining"]
                quota = f"{remaining / 1000000:.2f} MB left today"
            except (ValueError, requests.RequestException):
                quota = "Daily balance unavailable"
            self.c.send(
                preview=encode(image_bytes(self.draft[1], True)),
                uploadInfo=f"{len(self.draft[1]) / 1000000:.3f} MB compressed • {quota}",
            )
            return
        elif op == "photo":
            row = self.db.execute(
                "SELECT blob FROM media WHERE mid=?", (ref,)
            ).fetchone()
            require(row)
            img = Image.open(io.BytesIO(row[0]))
            img.thumbnail((1280, 800))
            buf = io.BytesIO()
            img.save(buf, "PNG")
            self.c.send(photo=encode(buf.getvalue()))
            return
        elif op == "safety":
            directory = self.c.request("chat_directory", id=peer)
            with self.db:
                for uid, which in [(peer, "devices"), (self.uid, "mine")]:
                    for k in directory[which]:
                        self.v.verify(uid, k["device"], k)
            self.c.send(safety=self.v.safety(peer))
        elif op in ("verify", "file_link"):
            row = self.db.execute(
                "SELECT body FROM messages WHERE mid=? AND peer=? AND kind='card'",
                (ref, peer),
            ).fetchone()
            require(row)
            card = modrinth(json.loads(row[0])["card"]["url"], with_releases=(op == "verify"))
            if op == "file_link":
                webbrowser.open(card["download"])
            else:
                self.c.send(verified=card)
            return
        elif op == "identify":
            path = Path(text)
            require(
                path.is_file() and path.suffix.lower() in (".jar", ".mrpack", ".zip")
            )
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha512").hexdigest()

            def lookup(endpoint):
                response = requests.get(
                    "https://api.modrinth.com/v2/" + endpoint,
                    headers={"User-Agent": "Amne-Dev/NLC social (web.get-nlc.tech)"},
                    timeout=12,
                    allow_redirects=False,
                )
                require(response.status_code == 200, "No matching Modrinth release.")
                return response.json()

            version = lookup("version_file/" + digest + "?algorithm=sha512")
            require(
                any(file["hashes"]["sha512"] == digest for file in version["files"])
            )
            project = lookup("project/" + version["project_id"])
            require(project["project_type"] in TYPES)
            url = f"https://modrinth.com/{project['project_type']}/{project['id']}/version/{version['id']}"
            self.c.send(draftPeer=peer, cardDraft=modrinth(url)["url"])
            return
        elif op == "report":
            evidence = []
            attachments = []
            ids = list(filter(None, ref.split(",")))
            require(len(ids) <= 10, "Select up to ten messages.")
            for mid in ids:
                row = self.db.execute(
                    "SELECT author,stamp,body,kind FROM messages WHERE mid=? AND peer=?",
                    (mid, peer),
                ).fetchone()
                require(row, "This message is no longer available.")
                item = {
                    "author": row[0],
                    "time": row[1],
                    "text": json.loads(row[2])["text"],
                }
                if row[3] == "image":
                    media = self.db.execute(
                        "SELECT blob FROM media WHERE mid=?", (mid,)
                    ).fetchone()
                    require(media, "Download the screenshot before selecting it.")
                    attachments.append(image_bytes(media[0], True))
                    item["attachment"] = f"preview-{len(attachments)}.webp"
                evidence.append(item)
            require(text.strip(), "Describe the issue.")
            preview = json.dumps(
                {
                    "reporter": self.uid,
                    "profile": peer,
                    "reason": text[:500],
                    "messages": evidence,
                },
                ensure_ascii=False,
                indent=2,
            )
            self.report = (peer, preview, attachments)
            self.c.send(evidence=preview)
            return
        elif op == "draft":
            from email.message import EmailMessage
            from email.policy import SMTP

            require(
                self.report
                and self.report[0] == peer
                and Path(text).suffix.lower() == ".eml"
            )
            draft = EmailMessage(policy=SMTP)
            draft["X-Unsent"] = "1"
            draft["To"] = "amdev+report@email.com"
            draft["Subject"] = "NLC Social report"
            draft.set_content(self.report[1])
            for i, data in enumerate(self.report[2], 1):
                draft.add_attachment(
                    data, maintype="image", subtype="webp", filename=f"preview-{i}.webp"
                )
            with open(text, "xb") as stream:
                stream.write(draft.as_bytes())
            self.report = None
            self.c.send(
                message="Draft saved. Review it in your mail app before sending.",
                evidence="",
            )
        elif op == "clear":
            require(b.get("save"))
            with self.db:
                if text == "thumbs":
                    self.db.execute("UPDATE media SET thumb=NULL")
                elif text == "images":
                    self.db.execute(
                        "DELETE FROM outbox WHERE mid IN (SELECT mid FROM media)"
                    )
                    self.db.execute("DELETE FROM media")
                else:
                    require(text == "all" or bool(peer))
                    cond, args = (
                        ("1", ())
                        if text == "all"
                        else ("peer=? AND (?='' OR mid=?)", (peer, ref, ref))
                    )
                    self.db.execute(
                        "DELETE FROM media WHERE mid IN (SELECT mid FROM messages WHERE "
                        + cond
                        + ")",
                        args,
                    )
                    self.db.execute("DELETE FROM outbox WHERE " + cond, args)
                    self.db.execute("DELETE FROM messages WHERE " + cond, args)
                if text != "thumbs":
                    self.db.execute(
                        "DELETE FROM state WHERE k LIKE 'chunk:%' OR (k LIKE 'upload:%' AND substr(k,8) NOT IN (SELECT mid FROM outbox))"
                    )
            self.db.execute("VACUUM")
        elif op in (
            "text",
            "image",
            "card",
            "reaction",
            "read",
            "typing",
            "edit",
            "delete",
        ):
            if op == "text" and text.startswith("https://modrinth.com/"):
                op = "card"
            return self.compose(peer, op, text, ref)
        self.view()
