import { migrateLinks, bindAccount } from "./links";
import terms from "../../web/terms.html";
import privacy from "../../web/privacy.html";
import { Social, type SocialEnv, policy } from "./social";
export { Media } from "./social";
import { DurableObject } from "cloudflare:workers";
import { authorization, verify, type ProviderConfig } from "./oauth";

interface Env extends ProviderConfig, SocialEnv {
  HUB: DurableObjectNamespace<Hub>;
}
type Data = Record<string, any>;
const now = () => Math.floor(Date.now() / 1000);
const secret = () => crypto.randomUUID() + crypto.randomUUID();
function tagSuffix(): string {
  // Accept only the 10,000 representable values, each with equal probability.
  const samples = new Uint16Array(16);
  for (;;) {
    crypto.getRandomValues(samples);
    for (const sample of samples) {
      if (sample < 10000) return String(sample).padStart(4, "0");
    }
  }
}
async function hash(s: string) {
  return Array.from(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)),
    ),
  )
    .map((x) => x.toString(16).padStart(2, "0"))
    .join("");
}
function check(ok: unknown, message = "Unavailable"): asserts ok {
  if (!ok) throw new RangeError(message);
}
function requirePolicy(req: Request) {
  check(
    req.headers.get("X-NLC-Policy") === policy,
    "Update NLC and accept the social terms to continue.",
  );
}
const defaults = {
  chat: true,
  image: true,
  card: true,
  typing: true,
  read: false,
  preview: true,
  auto: false,
  contacts: {},
  status: "Online",
  autoAway: true,
  custom: "",
  customUntil: 0,
  sharing: "Private",
  requests: true,
  versions: true,
  notifications: true,
  exceptions: {},
};
const modes = ["Private", "Multiplayer", "Share"];
const tagName = /^[a-zA-Z0-9_]{3,16}$/;

export default {
  async fetch(req: Request, env: Env) {
    const origin = new URL(req.url);
    if (
      req.method === "GET" &&
      ["/terms.html", "/privacy.html"].includes(origin.pathname)
    ) {
      const page = origin.pathname === "/terms.html" ? terms : privacy;
      const main = page.slice(
        page.indexOf("<main"),
        page.indexOf("</main>") + 7,
      );
      return new Response(
        `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>NLC Social</title><style>body{font:17px/1.6 system-ui;background:#17191d;color:#eee;margin:4vh auto;max-width:46em;padding:1em}a{color:#80d6ff}</style><a href="/terms.html">Terms</a> · <a href="/privacy.html">Privacy</a>${main}</html>`,
        {
          headers: {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Security-Policy":
              "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
          },
        },
      );
    }
    if (
      origin.protocol !== "https:" &&
      !["localhost", "127.0.0.1"].includes(origin.hostname)
    )
      return new Response(null, { status: 403 });
    if (
      new URL(req.url).pathname !== "/v1" &&
      new URL(req.url).pathname !== "/callback"
    )
      return new Response(null, { status: 404 });
    if (
      req.method === "POST" &&
      (!req.headers.has("content-length") ||
        Number(req.headers.get("content-length")) > 420000)
    )
      return new Response(null, { status: 413 });
    return env.HUB.get(env.HUB.idFromName("friends-v1")).fetch(req);
  },
};

export class Hub extends DurableObject<Env> {
  private social: Social;
  sql = this.ctx.storage.sql;
  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    this.social = new Social(this, env, ctx);
    ctx.storage.transactionSync(() => migrateLinks(this.sql));
    this.sql.exec(
      "CREATE TABLE IF NOT EXISTS status_expiry(uid TEXT PRIMARY KEY,expires INTEGER);CREATE INDEX IF NOT EXISTS status_due ON status_expiry(expires);" +
        "CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,tag TEXT UNIQUE COLLATE NOCASE,recovery TEXT UNIQUE,prefs TEXT,renamed INTEGER,head TEXT);" +
        "CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,uid TEXT,refresh TEXT UNIQUE,access TEXT UNIQUE,expires INTEGER);" +
        "CREATE INDEX IF NOT EXISTS owner ON devices(uid);" +
        "CREATE TABLE IF NOT EXISTS edges(src TEXT,dst TEXT,kind TEXT,stamp INTEGER,PRIMARY KEY(src,dst));" +
        "CREATE INDEX IF NOT EXISTS incoming ON edges(dst);" +
        "CREATE TABLE IF NOT EXISTS limits(k TEXT PRIMARY KEY,n INTEGER,until INTEGER);" +
        "CREATE TABLE IF NOT EXISTS flows(state TEXT PRIMARY KEY,poll TEXT UNIQUE,uid TEXT,provider TEXT,expires INTEGER,result TEXT)",
    );
  }
  rows(q: string, ...args: string[]): Data[] {
    return this.sql.exec(q, ...args).toArray();
  }
  one(q: string, ...args: string[]) {
    return this.rows(q, ...args)[0];
  }
  rate(key: string, max: number, seconds: number) {
    const r = this.one("SELECT * FROM limits WHERE k=?", key);
    if (!r || r.until <= now()) {
      this.sql.exec(
        "INSERT OR REPLACE INTO limits VALUES(?,1,?)",
        key,
        now() + seconds,
      );
      this.sql.exec("DELETE FROM limits WHERE until<=?", now());
      this.sql.exec("DELETE FROM flows WHERE expires<=?", now());
    } else {
      check(r.n < max, "Rate limit reached. Try again later.");
      this.sql.exec("UPDATE limits SET n=n+1 WHERE k=?", key);
    }
  }
  user(id: string) {
    return this.one("SELECT id,tag,prefs,renamed FROM users WHERE id=?", id);
  }
  peers(id: string) {
    return this.rows(
      "SELECT dst FROM edges WHERE src=? AND kind='friend'",
      id,
    ).map((x) => x.dst as string);
  }
  sockets(id: string) {
    return this.ctx.getWebSockets(id).filter((s) => s.readyState === 1);
  }
  send(id: string, data: Data) {
    for (const ws of this.sockets(id)) ws.send(JSON.stringify(data));
  }
  live(id: string) {
    return this.sockets(id)
      .map((s) => s.deserializeAttachment())
      .filter((x) => x?.at > now() - 150)
      .sort((a, b) => b.changed - a.changed)[0];
  }
  visibleTo(id: string, peer: string) {
    return JSON.parse(this.user(id).prefs).contacts?.[peer]?.activity !== false;
  }
  presence(id: string, peer = "") {
    if (peer && !this.visibleTo(id, peer))
      return { id, activity: "Offline", joinable: false };
    const p = this.live(id);
    return {
      id,
      activity: p?.activity || "Offline",
      custom:
        p && p.activity !== "Offline" && (!p.until || p.until > now())
          ? p.custom || ""
          : "",
      dnd: !!p?.dnd && p.activity !== "Offline",
      version: p?.version || "",
      loader: p?.loader || "",
      server: p?.label || "",
      joinable: !!p?.address,
      ...(p?.address && p.serverKey ? { serverKey: p.serverKey } : {}),
    };
  }
  broadcast(id: string) {
    const event = { presence: this.presence(id) };
    this.send(id, { selfPresence: event.presence });
    for (const other of this.peers(id))
      this.send(
        other,
        this.visibleTo(id, other)
          ? event
          : { presence: { id, activity: "Offline", joinable: false } },
      );
  }
  snapshot(id: string) {
    const u = this.user(id);
    const links = this.rows(
      "SELECT DISTINCT provider FROM links WHERE uid=?",
      id,
    ).map((l) => l.provider);
    const rows = this.rows(
      "SELECT u.id,u.tag,u.head,e.kind,EXISTS(SELECT 1 FROM links WHERE uid=u.id) AS verified FROM edges e JOIN users u ON u.id=e.dst WHERE e.src=? AND e.kind!='cooldown'",
      id,
    );
    return {
      id,
      tag: u.tag,
      prefs: JSON.parse(u.prefs),
      links,
      rows: rows.map((r) =>
        r.kind === "friend" ? { ...r, ...this.presence(r.id, id) } : r,
      ),
    };
  }
  update(...ids: string[]) {
    for (const id of new Set(ids))
      if (this.sockets(id).length)
        this.send(id, { snapshot: this.snapshot(id) });
  }
  clear(id: string, except = "") {
    for (const ws of this.sockets(id)) {
      const a = ws.deserializeAttachment();
      if (a.device !== except) {
        ws.serializeAttachment({ id, device: a.device, at: 0 });
        ws.close(4001, "Signed out");
      }
    }
    this.broadcast(id);
  }
  name(name: string) {
    check(
      typeof name === "string" && tagName.test(name),
      "Use 3–16 letters, numbers or underscores.",
    );
    for (let i = 0; i < 64; i++) {
      const tag = name + "#" + tagSuffix();
      if (!this.one("SELECT id FROM users WHERE tag=?", tag)) return tag;
    }
    throw new RangeError("Choose another name.");
  }
  async issue(uid: string, old = "", recover = false) {
    const refresh = secret(),
      access = secret(),
      recovery = secret();
    const [r, a, k] = await Promise.all([
      hash(refresh),
      hash(access),
      hash(recovery),
    ]);
    check(this.user(uid));
    const device = old || crypto.randomUUID();
    if (old)
      check(
        this.one("SELECT id FROM devices WHERE id=? AND uid=?", old, uid),
        "Sign in again.",
      );
    if (recover)
      this.sql.exec("UPDATE users SET recovery=? WHERE id=?", k, uid);
    this.sql.exec(
      "INSERT OR REPLACE INTO devices VALUES(?,?,?,?,?)",
      device,
      uid,
      r,
      a,
      now() + 900,
    );
    return {
      refresh,
      access,
      ...(recover ? { recovery } : {}),
      uid,
      tag: this.user(uid).tag,
      device,
    };
  }
  async fetch(req: Request): Promise<Response> {
    try {
      const url = new URL(req.url);
      if (url.pathname === "/callback") {
        const state = url.searchParams.get("state") || "";
        const flow = this.one("SELECT * FROM flows WHERE state=?", state);
        check(flow && flow.expires > now() && !flow.result);
        const subject = await verify(
          this.env,
          flow.provider,
          url.origin,
          state,
          url.searchParams.get("code") || "",
        );
        check(
          subject &&
            this.one(
              "SELECT state FROM flows WHERE state=? AND result=''",
              state,
            ),
        );
        const other = this.one(
          "SELECT uid FROM links WHERE provider=? AND subject=?",
          flow.provider,
          subject,
        );
        let uid = flow.uid;
        if (uid) {
          check(this.user(uid));
          let previous = "";
          try {
            previous = bindAccount(
              this.sql,
              flow.provider,
              subject,
              uid,
              state.startsWith("move-"),
              now(),
            );
          } catch (error) {
            if (!(error instanceof RangeError)) throw error;
            this.sql.exec(
              "UPDATE flows SET result=? WHERE state=?",
              "problem:" + error.message,
              state,
            );
            return new Response(error.message, {
              headers: { "Cache-Control": "no-store" },
            });
          }
          if (previous) {
            this.sql.exec(
              "DELETE FROM flows WHERE result=? AND uid=''",
              previous,
            );
            this.update(previous, ...this.peers(previous));
          }
          this.update(uid, ...this.peers(uid));
        } else {
          if (!other) {
            this.sql.exec(
              "UPDATE flows SET result='unlinked' WHERE state=?",
              state,
            );
            return new Response(
              "No Friends identity linked. Return to NLC to choose or create one.",
              { headers: { "Cache-Control": "no-store" } },
            );
          }
          uid = other.uid;
        }
        this.sql.exec("UPDATE flows SET result=? WHERE state=?", uid, state);
        return new Response("Account verified. Return to NLC.", {
          headers: { "Cache-Control": "no-store" },
        });
      }
      const socket = req.headers.get("Upgrade")?.toLowerCase() === "websocket";
      check(
        socket ||
          (req.method === "POST" &&
            req.headers.get("Content-Type") === "application/json"),
      );
      requirePolicy(req);
      const b: Data = socket ? {} : await req.json();
      const ip = await hash(req.headers.get("CF-Connecting-IP") || "local");
      if (["register", "recover", "login"].includes(b.op)) {
        this.rate(ip, 12, 3600);
        if (b.op === "register") {
          check(
            typeof b.name === "string" && tagName.test(b.name),
            "Use 3–16 letters, numbers or underscores.",
          );
          this.rate(ip + "new", 4, 86400);
          const id = crypto.randomUUID();
          this.sql.exec(
            "INSERT INTO users VALUES(?,?,NULL,?,0,?)",
            id,
            this.name(b.name),
            JSON.stringify(defaults),
            /^[a-f0-9]{384}$/.test(b.head) ? b.head : "",
          );
          return Response.json(await this.issue(id, "", true));
        }
        if (b.op === "recover") {
          const row = this.one(
            "SELECT id FROM users WHERE recovery=?",
            await hash(b.key),
          );
          check(row, "Invalid recovery key.");
          this.sql.exec("UPDATE users SET recovery=NULL WHERE id=?", row.id);
          this.sql.exec(
            "DELETE FROM flows WHERE uid=? OR result=?",
            row.id,
            row.id,
          );
          this.sql.exec("DELETE FROM devices WHERE uid=?", row.id);
          this.social.forget(row.id);
          this.clear(row.id);
          return Response.json(await this.issue(row.id, "", true));
        }
        return Response.json(await this.flow(url.origin, b.provider, ""));
      }
      if (b.op === "poll") {
        const row = this.one(
          "SELECT * FROM flows WHERE poll=?",
          await hash(b.poll),
        );
        check(row && row.expires > now(), "Verification expired.");
        if (!row.result) return Response.json({ waiting: true });
        this.sql.exec("DELETE FROM flows WHERE state=?", row.state);
        if (row.result.startsWith("problem:"))
          return Response.json({ problem: row.result.slice(8) });
        if (row.result === "unlinked") return Response.json({ unlinked: true });
        return Response.json(
          row.uid ? { linked: true } : await this.issue(row.result),
        );
      }
      if (b.op === "refresh") {
        const d = this.one(
          "SELECT * FROM devices WHERE refresh=?",
          await hash(b.refresh),
        );
        check(d, "Sign in again.");
        this.sql.exec("UPDATE devices SET refresh=NULL WHERE id=?", d.id);
        return Response.json(await this.issue(d.uid, d.id));
      }
      const d = this.one(
        "SELECT * FROM devices WHERE access=?",
        await hash(
          req.headers.get("Authorization")?.replace(/^Bearer /, "") || "",
        ),
      );
      check(d && d.expires > now(), "Session expired.");
      const id = d.uid;
      this.social.consent(id, d.id);
      if (typeof b.op === "string" && b.op.startsWith("chat_")) {
        this.rate(id + "social", 300, 60);
        return Response.json(await this.social.act(id, d.id, b));
      }
      if (socket) {
        for (const ws of this.sockets(id))
          if (ws.deserializeAttachment().device === d.id)
            ws.close(4000, "Reconnected");
        check(this.sockets(id).length < 6, "Too many devices.");
        const pair = new WebSocketPair();
        this.ctx.acceptWebSocket(pair[1], [id]);
        if (
          ((await this.ctx.storage.getAlarm()) ?? Infinity) >
          Date.now() + 15000
        )
          await this.ctx.storage.setAlarm(Date.now() + 15000);
        pair[1].serializeAttachment({
          id,
          device: d.id,
          at: now(),
          changed: 0,
          activity: "Offline",
        });
        pair[1].send(JSON.stringify({ snapshot: this.snapshot(id) }));
        return new Response(null, { status: 101, webSocket: pair[0] });
      }
      this.rate(id + "actions", 60, 60);
      if (b.op === "link" || b.op === "relink")
        return Response.json(
          await this.flow(url.origin, b.provider, id, b.op === "relink"),
        );
      return Response.json(this.action(id, d.id, b, ip));
    } catch (e) {
      return Response.json(
        { error: e instanceof RangeError ? e.message : "Friends unavailable." },
        { status: 400 },
      );
    }
  }
  async flow(origin: string, provider: string, uid: string, move = false) {
    const state = (move ? "move-" : "") + secret(),
      poll = secret();
    const url = authorization(this.env, provider, origin, state);
    this.sql.exec(
      "INSERT INTO flows VALUES(?,?,?,?,?,'')",
      state,
      await hash(poll),
      uid,
      provider,
      now() + 300,
    );
    return { url, poll };
  }
  action(id: string, device: string, b: Data, ip: string): Data {
    const u = this.user(id),
      other = String(b.id || "");
    const edge = this.one(
      "SELECT kind FROM edges WHERE src=? AND dst=?",
      id,
      other,
    )?.kind;
    if (b.op === "join") {
      const p = this.live(other);
      check(
        edge === "friend" &&
          this.visibleTo(other, id) &&
          p?.address &&
          (!b.ticket || p.ticket === b.ticket),
        "This server is no longer available.",
      );
      return {
        address: p.address,
        version: p.version,
        loader: p.loader,
        ticket: p.ticket,
      };
    }
    if (b.op === "request") {
      const linked = !!this.one("SELECT uid FROM links WHERE uid=?", id);
      this.rate(ip + "requests", 60, 3600);
      this.rate(id + "hour", linked ? 15 : 3, 3600);
      this.rate(id + "day", linked ? 50 : 10, 86400);
      check(
        this.one("SELECT count(*) n FROM edges WHERE src=? AND kind='sent'", id)
          .n < (linked ? 30 : 10),
        "Too many pending requests.",
      );
      const target = this.one(
        "SELECT id,prefs FROM users WHERE tag=?",
        String(b.tag),
      );
      if (!target || target.id === id || !JSON.parse(target.prefs).requests)
        return {};
      const prior = this.one(
        "SELECT * FROM edges WHERE src=? AND dst=?",
        id,
        target.id,
      );
      if (prior && (prior.kind !== "cooldown" || prior.stamp > now() - 604800))
        return {};
      if (this.one("SELECT * FROM edges WHERE src=? AND dst=?", target.id, id))
        return {};
      if (
        this.one(
          "SELECT count(*) n FROM edges WHERE src=? AND kind='received'",
          target.id,
        ).n >= 100
      )
        return {};
      this.sql.exec(
        "INSERT OR REPLACE INTO edges VALUES(?,?,'sent',?),(?,?,'received',?)",
        id,
        target.id,
        now(),
        target.id,
        id,
        now(),
      );
      this.update(id, target.id);
      return {};
    }
    if (b.op === "prefs") {
      const prefs = JSON.parse(u.prefs);
      const key = String(b.key),
        v = b.value;
      if (key === "custom") {
        check(
          typeof v === "string" &&
            [...v].length <= 128 &&
            !/[\u0000-\u001f\u007f]/u.test(v),
          "Use one line of up to 128 characters.",
        );
        check(
          Number.isInteger(b.seconds) && b.seconds >= 0 && b.seconds <= 90000,
        );
        prefs.custom = v.trim();
        prefs.customUntil = prefs.custom && b.seconds ? now() + b.seconds : 0;
        if (prefs.customUntil) {
          this.sql.exec(
            "INSERT OR REPLACE INTO status_expiry VALUES(?,?)",
            id,
            prefs.customUntil,
          );
          this.ctx.waitUntil(this.ctx.storage.setAlarm(Date.now() + 15000));
        } else this.sql.exec("DELETE FROM status_expiry WHERE uid=?", id);
      } else if (key === "contact") {
        check(
          typeof b.peer === "string" &&
            /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(b.peer) &&
            this.peers(id).includes(b.peer) &&
            [
              "chat",
              "card",
              "image",
              "muted",
              "preview",
              "read",
              "typing",
              "activity",
            ].includes(b.field) &&
            typeof v === "boolean",
        );
        const contacts = prefs.contacts ?? {};
        const previous = Object.hasOwn(contacts, b.peer) ? contacts[b.peer] : {};
        prefs.contacts = {
          ...contacts,
          [b.peer]: { ...previous, [b.field]: v },
        };
        if (b.field === "chat" && !v) this.social.unlink(id, b.peer);
      } else if (key === "exception") {
        check(
          /^[0-9a-f]{64}$/.test(b.server) && [...modes, "Default"].includes(v),
        );
        if (v === "Default") delete prefs.exceptions[b.server];
        else prefs.exceptions[b.server] = v;
        check(
          Object.keys(prefs.exceptions).length <= 100,
          "Exception limit reached.",
        );
      } else {
        check(
          key === "status"
            ? ["Online", "Away", "Invisible", "Private", "DND"].includes(v)
            : key === "sharing"
              ? modes.includes(v)
              : [
                  "requests",
                  "versions",
                  "notifications",
                  "autoAway",
                  "paused",
                  "chat",
                  "card",
                  "image",
                  "typing",
                  "read",
                  "preview",
                  "auto",
                ].includes(key) && typeof v === "boolean",
        );
        prefs[key] = v;
        if (key === "chat" && !v)
          for (const peer of this.peers(id)) this.social.unlink(id, peer);
      }
      this.sql.exec(
        "UPDATE users SET prefs=? WHERE id=?",
        JSON.stringify(prefs),
        id,
      );
      for (const ws of this.sockets(id)) {
        const a = ws.deserializeAttachment();
        ws.serializeAttachment({
          id,
          device: a.device,
          at: now(),
          changed: 0,
          activity: "Offline",
        });
      }
      this.broadcast(id);
    } else if (b.op === "rename") {
      check(
        !u.renamed || u.renamed <= now() - 604800,
        "Names can change once a week.",
      );
      this.sql.exec(
        "UPDATE users SET tag=?,renamed=? WHERE id=?",
        this.name(b.name),
        now(),
        id,
      );
      this.update(...this.peers(id));
    } else if (b.op === "revoke" || b.op === "delete") {
      const deleting = b.op === "delete";
      this.sql.exec(
        "DELETE FROM devices WHERE uid=? AND id!=?",
        id,
        deleting ? "" : device,
      );
      this.sql.exec("DELETE FROM flows WHERE uid=? OR result=?", id, id);
      if (deleting) this.sql.exec("DELETE FROM status_expiry WHERE uid=?", id);
      this.social.forget(id, deleting ? "" : device, deleting);
      this.clear(id, deleting ? "" : device);
      if (deleting) {
        const peers = this.rows("SELECT src FROM edges WHERE dst=?", id);
        this.sql.exec("DELETE FROM edges WHERE src=? OR dst=?", id, id);
        this.sql.exec("DELETE FROM links WHERE uid=?", id);
        this.sql.exec("DELETE FROM users WHERE id=?", id);
        this.update(...peers.map((p) => p.src));
        return {};
      }
    } else {
      check(id !== other && this.user(other));
      if (b.op === "accept") {
        check(
          edge === "received" &&
            this.peers(id).length < 100 &&
            this.peers(other).length < 100,
          "Friend limit reached or request expired.",
        );
        this.sql.exec(
          "UPDATE edges SET kind='friend' WHERE (src=? AND dst=?) OR (src=? AND dst=?)",
          id,
          other,
          other,
          id,
        );
      } else if (b.op === "unblock") {
        check(edge === "blocked");
        this.sql.exec("DELETE FROM edges WHERE src=? AND dst=?", id, other);
      } else {
        check(
          ["friend", "received", "sent"].includes(edge) &&
            ["remove", "block"].includes(b.op),
        );
        this.sql.exec(
          "DELETE FROM edges WHERE (src=? AND dst=?) OR (src=? AND dst=?)",
          id,
          other,
          other,
          id,
        );
        this.social.unlink(id, other);
        if (b.op === "block")
          this.sql.exec(
            "INSERT INTO edges VALUES(?,?,'blocked',?)",
            id,
            other,
            now(),
          );
        else if (edge === "received")
          this.sql.exec(
            "INSERT INTO edges VALUES(?,?,'cooldown',?)",
            other,
            id,
            now(),
          );
      }
      this.update(other);
    }
    this.update(id);
    return {};
  }
  async alarm() {
    for (const { uid } of this.rows(
      "SELECT uid FROM status_expiry WHERE expires<=?",
      String(now()),
    )) {
      this.sql.exec("DELETE FROM status_expiry WHERE uid=?", uid);
      const user = this.one("SELECT prefs FROM users WHERE id=?", uid);
      if (user) {
        const prefs = JSON.parse(user.prefs);
        prefs.custom = "";
        prefs.customUntil = 0;
        this.sql.exec(
          "UPDATE users SET prefs=? WHERE id=?",
          JSON.stringify(prefs),
          uid,
        );
        this.update(uid);
        this.broadcast(uid);
      }
    }
    for (const ws of this.ctx.getWebSockets()) {
      const a = ws.deserializeAttachment();
      if (a?.at <= now() - 150) {
        ws.close(4002, "Expired");
        this.broadcast(a.id);
      }
    }
    const queued = this.social.sweep();
    const live = this.ctx.getWebSockets().length;
    const next = this.one("SELECT min(expires) due FROM status_expiry").due;
    if (live || queued || next)
      await this.ctx.storage.setAlarm(
        Math.min(
          Date.now() + (live ? 15000 : 3600000),
          next ? next * 1000 : Infinity,
        ),
      );
  }
  webSocketMessage(ws: WebSocket, message: string | ArrayBuffer) {
    if (typeof message !== "string" || message.length > 1024)
      return ws.close(1008, "Invalid message");
    const a = ws.deserializeAttachment();
    if (a.at <= now() - 150) return ws.close(4002, "Expired");
    if (message === "ping") {
      a.at = now();
      ws.serializeAttachment(a);
      ws.send("pong");
      return;
    }
    try {
      const b = JSON.parse(message),
        id = a.id;
      check(this.one("SELECT id FROM devices WHERE id=?", a.device));
      if (b.inbox) {
        this.social.pending(ws);
        return;
      }
      if (typeof b.ack === "string") {
        this.social.ack(id, a.device, b.ack);
        return;
      }
      const prefs = JSON.parse(this.user(id).prefs);
      const activity = [
        "In launcher",
        "Launching",
        "Playing",
        "Singleplayer",
        "Multiplayer",
      ].includes(b.activity)
        ? b.activity
        : "In launcher";
      const p: Data = {
        id,
        device: a.device,
        at: now(),
        changed: Date.now(),
        activity,
      };
      if (a.window > now() && a.count >= 30)
        return ws.close(1008, "Too many updates");
      p.window = a.window > now() ? a.window : now() + 60;
      p.count = a.window > now() ? a.count + 1 : 1;
      if (b.private || prefs.status === "Invisible") p.activity = "Offline";
      else if (
        prefs.status === "Online" &&
        prefs.autoAway !== false &&
        b.idle &&
        activity === "In launcher"
      )
        p.activity = "Away";
      else if (!["Online", "DND"].includes(prefs.status))
        p.activity = prefs.status === "Away" ? "Away" : "Online";
      else if (activity === "Multiplayer") {
        const mode = prefs.paused
          ? "Private"
          : prefs.exceptions[b.key] || prefs.sharing;
        if (mode === "Private") p.activity = "Playing";
        if (
          mode === "Share" &&
          typeof b.address === "string" &&
          /^[a-zA-Z0-9.:\[\]_-]{1,300}$/.test(b.address)
        ) {
          p.address = b.address;
          if (typeof b.key === "string" && /^[a-f0-9]{64}$/.test(b.key)) p.serverKey = b.key;
          p.ticket = a.address === b.address ? a.ticket : crypto.randomUUID();
          p.label = String(b.label || "Public server").slice(0, 40);
          if (prefs.versions) {
            p.version = String(b.version || "").slice(0, 32);
            p.loader = String(b.loader || "").slice(0, 20);
          }
        }
      }
      if (p.activity !== "Offline") {
        p.dnd = prefs.status === "DND";
        p.custom = prefs.custom || "";
        p.until = prefs.customUntil || 0;
      }
      ws.serializeAttachment(p);
      this.broadcast(id);
    } catch {
      ws.close(1008, "Invalid presence");
    }
  }
  webSocketClose(ws: WebSocket) {
    const a = ws.deserializeAttachment();
    if (ws.readyState !== 3) ws.close();
    if (a) this.broadcast(a.id);
  }
  webSocketError(ws: WebSocket) {
    this.webSocketClose(ws);
  }
}
