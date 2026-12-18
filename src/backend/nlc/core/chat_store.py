"""SQLCipher vault and authenticated Olm sessions. Only opened on the Friends action thread."""

import base64
import hashlib
import json
import os
import zlib
from pathlib import Path

import sqlcipher3
import vodozemac as olm
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def encode(raw):
    return base64.b64encode(raw).decode("ascii")


def decode(value):
    return base64.b64decode(value, validate=True)


def pack(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def seal(key, data, context):
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, data, context.encode())


def unseal(key, data, context):
    return AESGCM(key).decrypt(data[:12], data[12:], context.encode())


def require(condition, reason="Invalid encrypted message."):
    if not condition:
        raise ValueError(reason)


def wire_bytes(header, event, capable):
    raw = pack([header, event]).encode()
    if capable and event["kind"] in ("text", "edit"):
        compressed = b"Z1" + zlib.compress(raw)
        if len(compressed) < len(raw):
            return compressed
    return raw


def read_wire(data):
    if data.startswith(b"Z1"):
        stream = zlib.decompressobj()
        try:
            data = stream.decompress(data[2:], 32769)
        except zlib.error as exc:
            raise ValueError("Invalid compressed chat message.") from exc
        require(
            stream.eof and not stream.unused_data and len(data) <= 32768,
            "Invalid compressed chat message.",
        )
    return json.loads(data)


class Vault:
    def __init__(self, path, key, uid):
        self.uid = uid
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.key = key
        require(len(key) == 32)
        db = self.db = sqlcipher3.connect(str(path))
        db.execute(f"""PRAGMA key="x'{key.hex()}'" """)
        require(db.execute("PRAGMA cipher_version").fetchone(), "SQLCipher required.")
        db.executescript("""
        PRAGMA temp_store=MEMORY;
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT);
        CREATE TABLE IF NOT EXISTS pins(peer TEXT,device TEXT,sign TEXT,PRIMARY KEY(peer,device));
        CREATE TABLE IF NOT EXISTS sessions(peer TEXT,device TEXT,sid TEXT,data TEXT,PRIMARY KEY(peer,device,sid));
        CREATE TABLE IF NOT EXISTS seen(mid TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS messages(mid TEXT PRIMARY KEY,peer TEXT,author TEXT,stamp INT,kind TEXT,body TEXT,status TEXT,unread INT);
        CREATE INDEX IF NOT EXISTS timeline ON messages(peer,stamp);
        CREATE TABLE IF NOT EXISTS media(mid TEXT PRIMARY KEY,blob BLOB,thumb BLOB);
        CREATE TABLE IF NOT EXISTS outbox(mid TEXT PRIMARY KEY,peer TEXT,event TEXT,packet TEXT,stamp INT);
        """)
        if not self.get("account"):
            account = olm.Account()
            account.generate_fallback_key()
            self.set("pre", next(iter(account.fallback_key.values())).to_base64())
            self.set("account", account.pickle(key))
            db.commit()

    def get(self, k):
        row = self.db.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
        return row[0] if row else ""

    def set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (k, v))

    def account(self):
        return olm.Account.from_pickle(self.get("account"), self.key)

    def bundle(self):
        account = self.account()
        keys = {
            "curve": account.curve25519_key.to_base64(),
            "sign": account.ed25519_key.to_base64(),
            "pre": self.get("pre"),
        }
        keys["sig"] = account.sign(pack([self.uid, keys]).encode()).to_base64()
        return keys

    def verify(self, uid, device, k):
        sign = olm.Ed25519PublicKey.from_base64(k["sign"])
        public = {n: k[n] for n in ("curve", "sign", "pre")}
        sign.verify_signature(
            pack([uid, public]).encode(), olm.Ed25519Signature.from_base64(k["sig"])
        )
        old = self.db.execute(
            "SELECT sign FROM pins WHERE peer=? AND device=?", (uid, device)
        ).fetchone()
        require(
            not old or old[0] == k["sign"],
            "Device key changed. Verify the safety code before continuing.",
        )
        if not old:
            self.db.execute("INSERT INTO pins VALUES(?,?,?)", (uid, device, k["sign"]))
        return sign

    def session(self, peer, device, sid=""):
        row = self.db.execute(
            "SELECT data FROM sessions WHERE peer=? AND device=? AND (?='' OR sid=?) ORDER BY rowid DESC LIMIT 1",
            (peer, device, sid, sid),
        ).fetchone()
        if row:
            return olm.Session.from_pickle(row[0], self.key)

    def save(self, uid, device, s):
        self.db.execute(
            "INSERT OR REPLACE INTO sessions VALUES(?,?,?,?)",
            (uid, device, s.session_id, s.pickle(self.key)),
        )

    def encrypt(self, peer, device, event, directory):
        account = self.account()
        boxes = {}
        require(
            directory["devices"], "Your friend needs to enable encrypted chat first."
        )
        for uid, targets in [
            (peer, directory["devices"]),
            (self.uid, directory["mine"]),
        ]:
            for k in targets:
                dest = k["device"]
                self.verify(uid, dest, k)
                session = self.session(uid, dest)
                if session is None:
                    session = account.create_outbound_session(
                        olm.Curve25519PublicKey.from_base64(k["curve"]),
                        olm.Curve25519PublicKey.from_base64(k["pre"]),
                    )
                header = [self.uid, device, peer, dest, event["id"], event["kind"]]
                typ, data = session.encrypt(
                    wire_bytes(header, event, k.get("zlib") == 1)
                ).to_parts()
                body = [session.session_id, typ, encode(data)]
                sig = account.sign(pack([header, body]).encode()).to_base64()
                boxes[dest] = pack([body, sig])
                self.save(uid, dest, session)
        return {
            "id": peer,
            "mid": event["id"],
            "kind": event["kind"],
            "ref": event.get("ref", ""),
            "boxes": boxes,
        }

    def decrypt(self, device, env):
        uid, src = env["src"], env["device"]
        require(self.uid in (uid, env["dst"]))
        header = [uid, src, env["dst"], device, env["mid"], env["kind"]]
        sign = self.verify(uid, src, env["key"])
        body, sig = json.loads(env["boxes"][device])
        sign.verify_signature(
            pack([header, body]).encode(), olm.Ed25519Signature.from_base64(sig)
        )
        sid, typ, encoded = body
        msg = olm.AnyOlmMessage.from_parts(typ, decode(encoded))
        session = self.session(uid, src, sid)
        if session is None:
            require(typ == 0)
            account = self.account()
            session, data = account.create_inbound_session(
                olm.Curve25519PublicKey.from_base64(env["key"]["curve"]),
                msg.to_pre_key(),
            )
            self.set("account", account.pickle(self.key))
        else:
            data = session.decrypt(msg)
        expected, event = read_wire(data)
        require(
            expected == header
            and session.session_id == sid
            and event["id"] == env["mid"]
            and event["kind"] == env["kind"]
        )
        self.save(uid, src, session)
        return event

    def safety(self, peer):
        keys = self.db.execute(
            "SELECT sign FROM pins WHERE peer IN (?,?)", (peer, self.uid)
        ).fetchall()
        values = sorted({row[0] for row in keys} | {self.bundle()["sign"]})
        code = hashlib.sha256(pack(values).encode()).hexdigest()
        return " ".join(code[i : i + 4] for i in range(0, 32, 4))
