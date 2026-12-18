import { test } from "node:test";
import assert from "node:assert/strict";

import { unstable_dev } from "wrangler";
import { after } from "node:test";

const worker = await unstable_dev("index.ts", {
  ip: "127.0.0.1",
  port: 0,
  persist: false,
  local: true,
  experimental: { disableExperimentalWarning: true },
});
after(() => worker.stop());
const url = "http://127.0.0.1:" + worker.port + "/v1";
assert.equal(new URL(url).hostname, "127.0.0.1");
async function call(user, op, data = {}) {
  const response = await fetch(url, {
    method: "POST",
    headers: {
      "X-NLC-Policy": "social-2",
      "Content-Type": "application/json",
      Authorization: "Bearer " + user?.access,
    },
    body: JSON.stringify({ op, ...data }),
  });
  return response.json();
}
test("consent gate and published policy pages", async () => {
  for (const path of ["terms.html", "privacy.html"]) {
    const response = await fetch(new URL(path, url));
    assert.equal(response.status, 200);
    assert.match(await response.text(), /Social version 2/);
  }
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ op: "register", name: "Test" }),
  });
  assert.match((await response.json()).error, /social terms/);
});
async function until(test) {
  for (let i = 0; i < 100; i++) {
    if (test()) return;
    await new Promise((r) => setTimeout(r, 30));
  }
  assert.fail("WebSocket update missing");
}
test("identity, refresh, relationships, join revocation, block and recovery", async (t) => {
  const register = async (name) => {
    const user = await call(null, "register", { name });
    assert.ok(user.uid, user.error);
    t.after(async () => {
      user.ws?.close();
      await call(user, "delete");
    });
    return user;
  };
  const a = await register("Frost"),
    b = await register("Frost");
  const old = a.refresh;
  Object.assign(a, await call(null, "refresh", { refresh: old }));
  assert.ok((await call(null, "refresh", { refresh: old })).error);
  for (const u of [a, b]) {
    const ws = (u.ws = new WebSocket(url.replace("http", "ws"), {
      headers: {
        "X-NLC-Policy": "social-2",
        Authorization: "Bearer " + u.access,
      },
    }));
    ws.onmessage = (e) => {
      if (e.data === "pong") return;
      const msg = JSON.parse(e.data);
      if (msg.snapshot) u.state = msg.snapshot;
      if (msg.presence) u.last = msg.presence;
      if (msg.missing) (u.missing ??= []).push(msg.missing);
      if (msg.mail) (u.mail ??= []).push(msg.mail);
      if (msg.delivery) u.receipt = msg.delivery;
    };
    await until(() => u.state);
    assert.match(u.state.tag, /^Frost#[0-9]{4}$/);
  }
  assert.notEqual(a.state.tag, b.state.tag);
  await call(a, "request", { tag: b.state.tag });
  await until(() => b.state.rows[0]?.kind === "received");
  await call(b, "accept", { id: a.uid });
  await until(() => a.state.rows[0]?.kind === "friend");
  const contact = (peer, field, value) =>
    call(a, "prefs", { key: "contact", peer, field, value });
  for (const unsafe of ["__proto__", "constructor", "prototype"]) {
    assert.ok((await contact(unsafe, "muted", true)).error);
    assert.ok((await contact(b.uid, unsafe, true)).error);
  }
  assert.ok(!(await contact(b.uid, "muted", true)).error);
  assert.ok(!(await contact(b.uid, "preview", false)).error);
  await until(() => a.state.prefs.contacts?.[b.uid]?.preview === false);
  assert.equal(a.state.prefs.contacts[b.uid].muted, true);
  const bundle = {
    curve: "a".repeat(43),
    sign: "b".repeat(43),
    pre: "c".repeat(43),
    sig: "d".repeat(86),
  };
  for (const u of [a, b])
    assert.equal((await call(u, "chat_keys", { bundle })).device, u.device);
  const packet = {
    mid: crypto.randomUUID(),
    kind: "text",
    id: b.uid,
    boxes: { [b.device]: "opaque" },
  };
  assert.equal((await call(a, "chat_send", packet)).status, "waiting");
  await until(() => b.mail?.length === 1);
  b.ws.send(JSON.stringify({ inbox: true }));
  await until(() => b.mail.length === 2);
  b.ws.send(JSON.stringify({ ack: packet.mid }));
  await until(() => a.receipt?.status === "delivered");
  assert.equal((await call(a, "chat_send", packet)).status, "delivered");
  b.ws.send(JSON.stringify({ inbox: true }));
  assert.ok(
    (
      await call(a, "chat_blob_start", {
        id: b.uid,
        mid: crypto.randomUUID(),
        bytes: 10000029,
      })
    ).error,
  );
  assert.equal(b.mail.length, 2);
  const oldest = crypto.randomUUID();
  for (let i = 0; i < 6; i++) {
    const result = await call(a, "chat_send", {
      ...packet,
      mid: i ? crypto.randomUUID() : oldest,
      boxes: { [b.device]: "x".repeat(175000) },
    });
    assert.equal(result.status, "waiting", result.error);
  }
  await until(() => b.missing?.some((r) => r.mid === oldest));
  assert.equal(
    (await call(a, "chat_status", { ids: [oldest] })).states[0].status,
    "expired",
  );
  b.ws.send(JSON.stringify({ ack: oldest }));
  assert.equal((await call(a, "chat_budget")).remaining, 100000000);
  const game = {
    activity: "Multiplayer",
    address: "mc.example.org",
    key: "a".repeat(64),
    version: "1.21",
    label: "Example",
  };
  b.ws.send(JSON.stringify(game));
  await until(() => a.last?.activity === "Playing");
  assert.ok((await call(a, "join", { id: b.uid })).error);
  await call(b, "prefs", { key: "sharing", value: "Share" });
  b.ws.send(JSON.stringify(game));
  await until(() => a.last?.joinable);
  assert.equal(a.last.serverKey, game.key);
  assert.ok(!JSON.stringify(a.last).includes(game.address));
  const preview = await call(a, "join", { id: b.uid });
  assert.equal(preview.address, game.address);
  b.ws.send(
    JSON.stringify({ ...game, address: "other.example.org", label: "Other" }),
  );
  await until(() => a.last.server === "Other");
  assert.ok(
    (await call(a, "join", { id: b.uid, ticket: preview.ticket })).error,
  );
  await call(b, "prefs", { key: "sharing", value: "Multiplayer" });
  b.ws.send(JSON.stringify(game));
  await until(() => a.last.activity === "Multiplayer" && !a.last.joinable);
  assert.equal(a.last.serverKey, undefined);
  assert.ok((await call(a, "join", { id: b.uid })).error);
  await call(b, "prefs", { key: "custom", value: "Building", seconds: 1800 });
  await call(b, "prefs", { key: "status", value: "DND" });
  b.ws.send(JSON.stringify(game));
  await until(
    () => a.last?.dnd && a.last.custom === "Building" && !a.last.joinable,
  );
  assert.ok(
    (
      await call(b, "prefs", {
        key: "custom",
        value: "a".repeat(129),
        seconds: 0,
      })
    ).error,
  );
  await call(b, "prefs", { key: "status", value: "Online" });
  b.ws.send(JSON.stringify({ activity: "In launcher", idle: true }));
  await until(() => a.last?.activity === "Away");
  b.ws.send(JSON.stringify({ activity: "Playing", idle: true }));
  await until(() => a.last?.activity === "Playing");
  await call(b, "prefs", { key: "status", value: "Invisible" });
  b.ws.send(JSON.stringify(game));
  await until(() => a.last.activity === "Offline");
  assert.ok(!a.last.custom && !a.last.dnd);
  assert.equal((await call(b, "rename", { name: "Glacier" })).error, undefined);
  assert.ok((await call(b, "rename", { name: "Ice" })).error);
  await call(b, "block", { id: a.uid });
  await until(() => !a.state.rows.length);
  assert.ok((await call(a, "chat_directory", { id: b.uid })).error);
  await call(a, "request", { tag: b.state.tag });
  assert.equal(b.state.rows[0].kind, "blocked");
  await call(a, "request", { tag: "Missing#1234" });
  assert.match(
    (await call(a, "request", { tag: "Missing#1234" })).error,
    /Rate limit/,
  );
  const key = b.recovery;
  const recovered = await call(null, "recover", { key });
  assert.equal(recovered.uid, b.uid);
  Object.assign(b, recovered);
  assert.ok((await call(null, "recover", { key })).error);
});

test("launcher clients", { skip: !process.env.NLC_TEST_PYTHON }, async () => {
  const { spawn } = await import("node:child_process");
  const child = spawn(
    process.env.NLC_TEST_PYTHON,
    ["-m", "pytest", "-q", "tests/unit/test_friends.py"],
    {
      cwd: "../..",
      stdio: "inherit",
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONPATH: "src/backend",
        NLC_FRIENDS_TEST: "1",
        NLC_FRIENDS_TEST_PORT: String(worker.port),
      },
    },
  );
  assert.equal(
    await new Promise((resolve, reject) => {
      child.on("error", reject);
      child.on("exit", resolve);
    }),
    0,
  );
});
