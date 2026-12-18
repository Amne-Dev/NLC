import { DurableObject } from "cloudflare:workers";

type Data = Record<string, any>;
type Host = {
  sql: SqlStorage;
  rows(q: string, ...args: string[]): Data[];
  one(q: string, ...args: string[]): Data;
  user(id: string): Data;
  sockets(id: string): WebSocket[];
  rate(key: string, limit: number, seconds: number): void;
  send(id: string, data: Data): void;
};
export interface SocialEnv {
  MEDIA: DurableObjectNamespace<Media>;
  MEDIA_SHARD_BYTES?: string;
}
const now = () => Math.floor(Date.now() / 1000);
const week = 604800,
  chunk = 262144;
const idPattern = /^[a-f0-9-]{36}$/;
const keyPattern = /^[a-zA-Z0-9+/]{43}$/;
const size = (v: string) => new TextEncoder().encode(v).length;
function requireOk(ok: unknown, message = "Chat unavailable"): asserts ok {
  if (!ok) throw new RangeError(message);
}
export const policy = "social-2";
export class Media extends DurableObject {
  constructor(ctx: DurableObjectState, env: SocialEnv) {
    super(ctx, env);
    this.ctx.storage.sql.exec(
      "CREATE TABLE IF NOT EXISTS chunks(id TEXT,n INT,body BLOB,expires INT,PRIMARY KEY(id,n));CREATE INDEX IF NOT EXISTS expiry ON chunks(expires)",
    );
  }
  async put(id: string, n: number, data: ArrayBuffer, expires: number) {
    this.ctx.storage.sql.exec(
      "INSERT OR REPLACE INTO chunks VALUES(?,?,?,?)",
      id,
      n,
      data,
      expires,
    );
    if (!(await this.ctx.storage.getAlarm()))
      await this.ctx.storage.setAlarm(Date.now() + 3600000);
  }
  async get(id: string, n: number) {
    return this.ctx.storage.sql
      .exec(
        "SELECT body FROM chunks WHERE id=? AND n=? AND expires>?",
        id,
        n,
        now(),
      )
      .toArray()[0]?.body as ArrayBuffer;
  }
  async drop(id: string) {
    this.ctx.storage.sql.exec("DELETE FROM chunks WHERE id=?", id);
  }
  async alarm() {
    this.ctx.storage.sql.exec("DELETE FROM chunks WHERE expires<=?", now());
    if (
      this.ctx.storage.sql.exec("SELECT 1 FROM chunks LIMIT 1").toArray().length
    )
      await this.ctx.storage.setAlarm(Date.now() + 3600000);
  }
}

export class Social {
  constructor(
    private h: Host,
    private env: SocialEnv,
    private ctx: DurableObjectState,
  ) {
    h.sql.exec(
      "CREATE TABLE IF NOT EXISTS missing(mid TEXT PRIMARY KEY,src TEXT,dst TEXT,stamp INT,kind TEXT,until INT);CREATE INDEX IF NOT EXISTS missing_dst ON missing(dst,stamp);CREATE INDEX IF NOT EXISTS missing_exp ON missing(until);" +
        "CREATE TABLE IF NOT EXISTS reclaim(id TEXT PRIMARY KEY,shard INT,bytes INT);CREATE TABLE IF NOT EXISTS leases(id TEXT PRIMARY KEY,until INT);" +
        "CREATE TABLE IF NOT EXISTS consent(device TEXT PRIMARY KEY,uid TEXT,version TEXT,stamp INT);" +
        "CREATE TABLE IF NOT EXISTS keys(device TEXT PRIMARY KEY,uid TEXT,bundle TEXT);CREATE INDEX IF NOT EXISTS key_owner ON keys(uid);" +
        "CREATE TABLE IF NOT EXISTS mailbox(mid TEXT PRIMARY KEY,src TEXT,dst TEXT,stamp INT,bytes INT,payload TEXT);CREATE INDEX IF NOT EXISTS inbox ON mailbox(dst,stamp);" +
        "CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,src TEXT,dst TEXT,shard INT,bytes INT,stamp INT,parts TEXT,readers TEXT);" +
        "CREATE INDEX IF NOT EXISTS upload_time ON uploads(stamp);" +
        "CREATE TABLE IF NOT EXISTS budgets(uid TEXT PRIMARY KEY,day INT,bytes INT);" +
        "CREATE TABLE IF NOT EXISTS receipts(mid TEXT PRIMARY KEY,src TEXT,dst TEXT,stamp INT,status TEXT);" +
        "CREATE INDEX IF NOT EXISTS receipt_time ON receipts(stamp);CREATE INDEX IF NOT EXISTS queue_time ON mailbox(stamp)",
    );
  }
  private area(n: number) {
    return this.env.MEDIA.get(this.env.MEDIA.idFromName("media-" + n));
  }
  private dropping = new Map<string, Promise<void>>();
  private drop(r: Data) {
    this.h.sql.exec(
      "INSERT OR IGNORE INTO reclaim VALUES(?,?,?)",
      r.id,
      r.shard,
      r.bytes,
    );
    this.h.sql.exec("DELETE FROM uploads WHERE id=?", r.id);
    this.h.sql.exec("DELETE FROM leases WHERE id=?", r.id);
    this.ctx.waitUntil(this.release(r));
  }
  private release(r: Data) {
    const running = this.dropping.get(r.id);
    if (running) return running;
    const job = this.area(r.shard)
      .drop(r.id)
      .then(() => {
        this.h.sql.exec("DELETE FROM reclaim WHERE id=?", r.id);
      })
      .finally(() => this.dropping.delete(r.id));
    this.dropping.set(r.id, job);
    return job;
  }
  private mark(
    mid: string,
    src: string,
    dst: string,
    stamp: number,
    kind: string,
  ) {
    const h = this.h;
    h.sql.exec("DELETE FROM mailbox WHERE mid=?", mid);
    h.sql.exec("UPDATE receipts SET status='expired' WHERE mid=?", mid);
    h.send(src, { delivery: { id: mid, status: "expired" } });
    if (!["text", "image", "card"].includes(kind)) return;
    h.sql.exec(
      "INSERT OR REPLACE INTO missing VALUES(?,?,?,?,?,?)",
      mid,
      src,
      dst,
      stamp,
      kind,
      now() + week,
    );
    h.send(dst, { missing: { mid, src, stamp, kind } });
    if (h.one("SELECT count(*) n FROM missing WHERE dst=?", dst).n > 100) {
      const group = h.one(
        "SELECT src,min(stamp) stamp FROM missing WHERE dst=? GROUP BY src HAVING count(*)>1 ORDER BY stamp LIMIT 1",
        dst,
      );
      if (group) {
        h.sql.exec("DELETE FROM missing WHERE dst=? AND src=?", dst, group.src);
        h.sql.exec(
          "INSERT INTO missing VALUES(?,?,?,?,?,?)",
          crypto.randomUUID(),
          group.src,
          dst,
          group.stamp,
          "group",
          now() + week,
        );
      }
    }
    this.ctx.waitUntil(this.schedule());
  }
  private evict(r: Data) {
    const kind = JSON.parse(r.payload).kind;
    this.mark(r.mid, r.src, r.dst, r.stamp, kind);
    if (kind === "image") {
      const file = this.h.one("SELECT * FROM uploads WHERE id=?", r.mid);
      if (file) this.drop(file);
    }
  }
  private room(src: string, dst: string, bytes: number) {
    const h = this.h;
    for (const row of h.rows(
      "SELECT * FROM mailbox WHERE dst=? AND stamp<=?",
      dst,
      String(now() - week),
    ))
      this.evict(row);
    h.sql.exec("DELETE FROM missing WHERE dst=? AND until<=?", dst, now());
    const { n, used } = h.one(
      "SELECT count(*) n,coalesce(sum(bytes),0) used FROM mailbox WHERE dst=?",
      dst,
    );
    let count = n,
      total = used + bytes;
    // Account for bounded tombstones without reducing the empty inbox allowance.
    const markers = h.one("SELECT count(*) n FROM missing WHERE dst=?", dst).n;
    let reserved = markers * 200;
    if (count >= 500 || total + reserved > 1000000) {
      for (const r of h.rows(
        "SELECT * FROM mailbox WHERE dst=? AND NOT EXISTS(SELECT 1 FROM leases WHERE id=mid AND until>?) ORDER BY (src=?) DESC,stamp,rowid",
        dst,
        String(now()),
        src,
      )) {
        if (count < 500 && total + reserved <= 1000000) break;
        this.evict(r);
        count--;
        total -= r.bytes;
        reserved = Math.min(20000, reserved + 200);
      }
    }
    requireOk(
      count < 500 && total + reserved <= 1000000,
      "Temporary storage busy. Retry later.",
    );
    if (h.sql.databaseSize >= 850000000) {
      // Reuse pages from old rows. Do not treat the high-water file size as live usage.
      const live = h.one(
        "SELECT coalesce(sum(bytes),0) used FROM mailbox",
      ).used;
      let needed = live + bytes - 700000000;
      if (needed > 0) {
        for (const r of h.rows(
          "SELECT * FROM mailbox WHERE NOT EXISTS(SELECT 1 FROM leases WHERE id=mid AND until>?) ORDER BY (src=?) DESC,stamp,rowid LIMIT 64",
          String(now()),
          src,
        )) {
          this.evict(r);
          needed -= r.bytes;
          if (needed <= 0) break;
        }
        requireOk(needed <= 0, "Temporary storage busy. Retry later.");
      }
    }
  }
  private async space(uid: string, bytes: number) {
    const h = this.h;
    const limit = Math.min(
      500000000,
      Number(this.env.MEDIA_SHARD_BYTES) || 500000000,
    );
    requireOk(bytes <= limit, "Screenshot exceeds shard capacity.");
    for (let step = 0; step < 24; step++) {
      const shards = Array(6).fill(0);
      for (const row of h.rows(
        "SELECT shard,sum(bytes) used FROM (SELECT shard,bytes FROM uploads UNION ALL SELECT shard,bytes FROM reclaim) GROUP BY shard",
      ))
        shards[row.shard] = row.used;
      const n = shards.indexOf(Math.min(...shards));
      if (shards[n] + bytes <= limit) return n;
      const pending = h.one("SELECT * FROM reclaim LIMIT 1");
      if (pending) {
        await this.release(pending);
        continue;
      }
      const r = h.one(
        "SELECT u.* FROM uploads u LEFT JOIN leases l ON l.id=u.id WHERE coalesce(l.until,0)<=? ORDER BY (u.stamp<=? OR u.readers!='[]') DESC,(u.src=?) DESC,u.stamp,u.rowid LIMIT 1",
        String(now()),
        String(now() - week),
        uid,
      );
      requireOk(r, "Temporary storage busy. Retry later.");
      const receipt = h.one("SELECT stamp FROM receipts WHERE mid=?", r.id);
      if (receipt && r.readers === "[]")
        this.mark(r.id, r.src, r.dst, receipt.stamp, "image");
      this.drop(r);
      await this.release(r);
    }
    throw new RangeError("Temporary storage busy. Retry later.");
  }
  private starting = false;
  private lease(id: string) {
    this.h.sql.exec(
      "INSERT OR REPLACE INTO leases VALUES(?,?)",
      id,
      now() + 120,
    );
  }
  private async schedule() {
    if (!(await this.ctx.storage.getAlarm()))
      await this.ctx.storage.setAlarm(Date.now() + 15000);
  }
  sweep() {
    const h = this.h;
    h.sql.exec("DELETE FROM missing WHERE until<=?", now());
    for (const r of h.rows("SELECT * FROM reclaim LIMIT 10"))
      this.ctx.waitUntil(this.release(r));
    for (const row of h.rows(
      "SELECT * FROM mailbox WHERE stamp<=? ORDER BY stamp LIMIT 100",
      String(now() - week),
    ))
      this.evict(row);

    h.sql.exec("DELETE FROM budgets WHERE day<?", Math.floor(now() / 86400));
    for (const r of h.rows(
      "SELECT * FROM uploads WHERE stamp<=?",
      String(now() - week),
    )) {
      const receipt = h.one("SELECT stamp FROM receipts WHERE mid=?", r.id);
      if (receipt && r.readers === "[]")
        this.mark(r.id, r.src, r.dst, receipt.stamp, "image");
      this.drop(r);
    }
    h.sql.exec("DELETE FROM receipts WHERE stamp<=?", now() - week);
    return !!(
      h.one("SELECT 1 FROM mailbox LIMIT 1") ||
      h.one("SELECT 1 FROM reclaim LIMIT 1") ||
      h.one("SELECT 1 FROM missing LIMIT 1") ||
      h.one("SELECT 1 FROM uploads LIMIT 1") ||
      h.one("SELECT 1 FROM receipts LIMIT 1")
    );
  }
  forget(id: string, keep = "", deleting = false) {
    for (const table of ["keys", "consent"])
      this.h.sql.exec(
        "DELETE FROM " + table + " WHERE uid=? AND device<>?",
        id,
        keep,
      );
    if (deleting) {
      for (const table of ["mailbox", "receipts", "missing"])
        this.h.sql.exec(
          "DELETE FROM " + table + " WHERE src=? OR dst=?",
          id,
          id,
        );
      this.h.sql.exec("DELETE FROM budgets WHERE uid=?", id);
      for (const row of this.h.rows(
        "SELECT * FROM uploads WHERE src=? OR dst=?",
        id,
        id,
      ))
        this.drop(row);
    }
  }
  unlink(a: string, b: string) {
    for (const table of ["mailbox", "receipts", "missing"])
      this.h.sql.exec(
        "DELETE FROM " +
          table +
          " WHERE (src=? AND dst=?) OR (src=? AND dst=?)",
        a,
        b,
        b,
        a,
      );
    for (const row of this.h.rows(
      "SELECT * FROM uploads WHERE (src=? AND dst=?) OR (src=? AND dst=?)",
      a,
      b,
      b,
      a,
    ))
      this.drop(row);
  }
  consent(uid: string, device: string) {
    const h = this.h;
    if (
      !h.one(
        "SELECT 1 FROM consent WHERE device=? AND version=?",
        device,
        policy,
      )
    )
      h.sql.exec(
        "INSERT OR REPLACE INTO consent VALUES(?,?,?,?)",
        device,
        uid,
        policy,
        now(),
      );
  }
  allowed(src: string, dst: string, kind = "chat") {
    if (src === dst) return;
    const h = this.h;
    requireOk(
      h.one(
        "SELECT 1 FROM edges WHERE src=? AND dst=? AND kind='friend'",
        src,
        dst,
      ),
      "Friends only.",
    );
    for (const [who, other] of [
      [src, dst],
      [dst, src],
    ]) {
      const p = JSON.parse(h.user(who).prefs);
      const custom = p.contacts?.[other] || {};
      requireOk(p.chat !== false && custom.chat !== false, "Chat is disabled.");
      if (kind === "image" || kind === "card")
        requireOk(
          p[kind] !== false && custom[kind] !== false,
          "Attachment type disabled.",
        );
    }
  }
  private devices(uid: string) {
    return this.h
      .rows(
        "SELECT k.device,k.bundle FROM keys k JOIN devices d ON d.id=k.device WHERE k.uid=?",
        uid,
      )
      .map((k) => ({ device: k.device, ...JSON.parse(k.bundle) }));
  }
  private deliver(ws: WebSocket, row: Data) {
    const a = ws.deserializeAttachment();
    const env = JSON.parse(row.payload);
    if (!env.boxes[a.device]) return;
    ws.send(
      JSON.stringify({
        mail: {
          ...env,
          boxes: { [a.device]: env.boxes[a.device] },
          stamp: row.stamp,
        },
      }),
    );
  }
  pending(ws: WebSocket) {
    const a = ws.deserializeAttachment();
    // Receipt row order breaks ties for messages sent during the same second.
    for (const row of this.h.rows(
      `SELECT q.* FROM (
        SELECT mid,src,stamp,kind,NULL payload FROM missing WHERE dst=? AND until>?
        UNION ALL
        SELECT mid,src,stamp,NULL kind,payload FROM mailbox WHERE dst=? AND stamp>?
      ) q LEFT JOIN receipts r ON q.mid=r.mid ORDER BY q.stamp,r.rowid`,
      a.id,
      String(now()),
      a.id,
      String(now() - week),
    )) {
      try {
        this.allowed(row.src, a.id);
        if (row.payload) this.deliver(ws, row);
        else
          ws.send(
            JSON.stringify({
              missing: {
                mid: row.mid,
                src: row.src,
                stamp: row.stamp,
                kind: row.kind,
              },
            }),
          );
      } catch {
        continue;
      }
    }
  }
  ack(uid: string, device: string, mid: string) {
    const row = this.h.one(
      "SELECT * FROM mailbox WHERE mid=? AND dst=?",
      mid,
      uid,
    );
    if (!row) {
      this.h.sql.exec("DELETE FROM missing WHERE mid=? AND dst=?", mid, uid);
      return;
    }
    if (!JSON.parse(row.payload).boxes[device]) return;
    this.h.sql.exec("DELETE FROM mailbox WHERE mid=?", mid);
    this.h.sql.exec("UPDATE receipts SET status='delivered' WHERE mid=?", mid);
    this.h.send(row.src, { delivery: { id: mid, status: "delivered" } });
  }
  async act(uid: string, device: string, b: Data): Promise<Data> {
    const h = this.h;
    if (b.op === "chat_budget") {
      const used =
        h.one(
          "SELECT bytes FROM budgets WHERE uid=? AND day=?",
          uid,
          String(Math.floor(now() / 86400)),
        )?.bytes || 0;
      return { remaining: 100000000 - used };
    }
    if (b.op === "chat_keys") {
      const k = b.bundle;
      requireOk(
        k &&
          keyPattern.test(k.curve) &&
          keyPattern.test(k.sign) &&
          keyPattern.test(k.pre) &&
          typeof k.sig === "string" &&
          k.sig.length === 86,
      );
      const prev = h.one("SELECT bundle FROM keys WHERE device=?", device);
      if (prev)
        requireOk(
          JSON.parse(prev.bundle).sign === k.sign,
          "Device identity changed. Restore this device.",
        );
      const bundle = JSON.stringify({
        zlib: b.zlib === 1 ? 1 : 0,
        sign: k.sign,
        curve: k.curve,
        pre: k.pre,
        sig: k.sig,
      });
      if (!prev && this.devices(uid).length >= 6)
        throw new RangeError("Six devices enrolled. Revoke unused devices.");
      if (prev?.bundle !== bundle)
        h.sql.exec(
          "INSERT OR REPLACE INTO keys VALUES(?,?,?)",
          device,
          uid,
          bundle,
        );
      return { device };
    }
    if (b.op === "chat_status") {
      requireOk(Array.isArray(b.ids) && b.ids.length <= 100);
      return {
        states: b.ids.map((id: string) => ({
          id,
          status:
            h.one("SELECT status FROM receipts WHERE src=? AND mid=?", uid, id)
              ?.status || "expired",
        })),
      };
    }
    const other = String(b.id || "");
    requireOk(idPattern.test(other) && uid !== other);
    this.allowed(uid, other, b.kind);
    if (b.op === "chat_directory") {
      return {
        devices: this.devices(other),
        mine: this.devices(uid).filter(
          (r) =>
            r.device !== device &&
            h
              .sockets(uid)
              .some((s) => s.deserializeAttachment().device === r.device),
        ),
      };
    }
    if (b.op.startsWith("chat_blob")) return this.blob(uid, device, other, b);
    requireOk(
      b.op === "chat_send" &&
        idPattern.test(b.mid) &&
        [
          "text",
          "image",
          "card",
          "edit",
          "delete",
          "reaction",
          "typing",
          "read",
        ].includes(b.kind),
    );
    const previous = h.one(
      "SELECT status FROM receipts WHERE mid=? AND src=? AND dst=?",
      b.mid,
      uid,
      other,
    );
    if (previous) return previous;
    const ephemeral = b.kind === "typing";
    h.rate((ephemeral ? "typing" : "chat") + uid, ephemeral ? 4 : 20, 10);
    if (!ephemeral) h.rate("minute" + uid, 60, 60);
    const key = h.one(
      "SELECT bundle FROM keys WHERE device=? AND uid=?",
      device,
      uid,
    );
    requireOk(key);
    const available = this.devices(other);
    const boxes: Data = {},
      copies: Data = {};
    for (const r of available)
      if (typeof b.boxes?.[r.device] === "string")
        boxes[r.device] = b.boxes[r.device];
    for (const r of this.devices(uid))
      if (r.device !== device && typeof b.boxes?.[r.device] === "string")
        copies[r.device] = b.boxes[r.device];
    requireOk(
      Object.keys(boxes).length,
      "Recipient has not enabled encrypted chat.",
    );
    const envelope = {
      src: uid,
      dst: other,
      mid: b.mid,
      kind: b.kind,
      device,
      key: JSON.parse(key.bundle),
      boxes,
    };
    const payload = JSON.stringify(envelope);
    const bytes = size(payload);
    requireOk(bytes <= 196608, "Message too large.");
    if (!ephemeral) {
      requireOk(
        !h.one("SELECT 1 FROM receipts WHERE mid=?", b.mid),
        "Duplicate message ID.",
      );
      if (["delete", "edit"].includes(b.kind)) {
        const orig = h.one(
          "SELECT stamp FROM receipts WHERE src=? AND dst=? AND mid=?",
          uid,
          other,
          String(b.ref),
        );
        requireOk(
          orig && orig.stamp >= now() - 86400,
          "Change window expired.",
        );
        if (b.kind === "delete") {
          h.sql.exec("DELETE FROM mailbox WHERE mid=?", b.ref);
          for (const r of h.rows(
            "SELECT * FROM uploads WHERE id=? AND src=?",
            b.ref,
            uid,
          ))
            this.drop(r);
        }
      }
      if (b.kind === "image") {
        const upload = h.one(
          "SELECT * FROM uploads WHERE id=? AND src=? AND dst=?",
          b.mid,
          uid,
          other,
        );
        requireOk(
          upload &&
            upload.stamp > now() - week &&
            JSON.parse(upload.parts).length === Math.ceil(upload.bytes / chunk),
          "Incomplete upload.",
        );
      }
      this.room(uid, other, bytes);
      if (b.kind === "image")
        h.sql.exec("DELETE FROM leases WHERE id=?", b.mid);
      h.sql.exec(
        "INSERT INTO mailbox VALUES(?,?,?,?,?,?)",
        b.mid,
        uid,
        other,
        now(),
        bytes,
        payload,
      );
      h.sql.exec(
        "INSERT INTO receipts VALUES(?,?,?,?,?)",
        b.mid,
        uid,
        other,
        now(),
        "waiting",
      );
      this.ctx.waitUntil(this.schedule());
    }
    for (const ws of h.sockets(other))
      this.deliver(ws, { payload, stamp: now() });
    for (const ws of h.sockets(uid))
      this.deliver(ws, {
        payload: JSON.stringify({ ...envelope, boxes: copies }),
        stamp: now(),
      });
    return { status: "waiting" };
  }
  private async blob(uid: string, device: string, other: string, b: Data) {
    this.allowed(uid, other, "image");
    const h = this.h,
      id = String(b.mid);
    requireOk(idPattern.test(id));
    const r = h.one("SELECT * FROM uploads WHERE id=?", id);
    if (b.op === "chat_blob_start" && !r) {
      requireOk(!this.starting, "Temporary storage busy. Retry later.");
      h.rate("uploads" + uid, 5, 60);
      const bytes = Number(b.bytes),
        day = Math.floor(now() / 86400);
      requireOk(
        Number.isSafeInteger(bytes) && bytes > 28 && bytes <= 10000028,
        "Screenshot exceeds 10 MB.",
      );
      const used =
        h.one(
          "SELECT bytes FROM budgets WHERE uid=? AND day=?",
          uid,
          String(day),
        )?.bytes || 0;
      requireOk(
        used + bytes - 28 <= 100000000,
        "Daily screenshot allowance exhausted.",
      );
      requireOk(
        !h.one("SELECT 1 FROM reclaim WHERE id=?", id) &&
          !h.one("SELECT 1 FROM receipts WHERE mid=?", id),
      );
      this.starting = true;
      let n: number;
      try {
        n = await this.space(uid, bytes);
      } finally {
        this.starting = false;
      }
      this.allowed(uid, other, "image");
      this.lease(id);
      h.sql.exec(
        "INSERT OR REPLACE INTO budgets VALUES(?,?,?)",
        uid,
        day,
        used + bytes - 28,
      );
      h.sql.exec(
        "INSERT INTO uploads VALUES(?,?,?,?,?,?,'[]','[]')",
        id,
        uid,
        other,
        n,
        bytes,
        now(),
      );
      this.ctx.waitUntil(this.schedule());
      return { parts: [] };
    }
    requireOk(r && r.stamp > now() - week, "Screenshot expired or deleted.");
    const sender = r.src === uid && r.dst === other,
      recipient = r.src === other && r.dst === uid;
    requireOk(sender || recipient);
    const parts: number[] = JSON.parse(r.parts);
    const n = Number(b.n);
    if (b.op === "chat_blob_start" && sender) {
      requireOk(!h.one("SELECT 1 FROM receipts WHERE mid=?", id));
      requireOk(r.bytes === b.bytes);
      this.lease(id);
      return { parts };
    }
    if (b.op === "chat_blob_cancel" && sender) {
      requireOk(!h.one("SELECT 1 FROM receipts WHERE mid=?", id));
      this.drop(r);
      return {};
    }
    if (b.op === "chat_blob_done" && recipient) {
      const readers = [...new Set([...JSON.parse(r.readers), device])];
      if (
        h
          .sockets(uid)
          .every((ws) => readers.includes(ws.deserializeAttachment().device))
      )
        this.drop(r);
      else
        h.sql.exec(
          "UPDATE uploads SET readers=?,stamp=? WHERE id=?",
          JSON.stringify(readers),
          Math.min(r.stamp, now() - week + 90),
          id,
        );
      return {};
    }
    requireOk(Number.isInteger(n) && n >= 0 && n < Math.ceil(r.bytes / chunk));
    if (b.op === "chat_blob_put" && sender) {
      this.lease(id);
      const raw = Uint8Array.from(atob(b.data), (c) => c.charCodeAt(0));
      requireOk(raw.length === Math.min(chunk, r.bytes - n * chunk));
      if (!parts.includes(n)) {
        await this.area(r.shard).put(id, n, raw.buffer, r.stamp + week);
        if (!h.one("SELECT 1 FROM uploads WHERE id=?", id)) {
          await this.area(r.shard).drop(id);
          throw new RangeError("Cancelled.");
        }
        const saved = JSON.parse(
          h.one("SELECT parts FROM uploads WHERE id=?", id).parts,
        );
        h.sql.exec(
          "UPDATE uploads SET parts=? WHERE id=?",
          JSON.stringify([...new Set([...saved, n])]),
          id,
        );
      }
      return {};
    }
    requireOk(b.op === "chat_blob_get" && recipient && parts.includes(n));
    this.lease(id);
    const raw = await this.area(r.shard).get(id, n);
    this.allowed(uid, other, "image");
    requireOk(raw && h.one("SELECT 1 FROM uploads WHERE id=?", id));
    let s = "";
    const arr = new Uint8Array(raw);
    for (let i = 0; i < arr.length; i += 8192)
      s += String.fromCharCode(...arr.subarray(i, i + 8192));
    return { data: btoa(s) };
  }
}
