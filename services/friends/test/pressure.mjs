import { test } from "node:test";
import assert from "node:assert/strict";
import { unstable_dev } from "wrangler";

test("storage pressure prioritizes own items, then falls back globally and protects active transfers", async (t) => {
  const worker = await unstable_dev("index.ts", {
    ip: "127.0.0.1",
    port: 0,
    persist: false,
    local: true,
    vars: { MEDIA_SHARD_BYTES: "512" },
    experimental: { disableExperimentalWarning: true },
  });
  t.after(() => worker.stop());
  async function call(user, op, body = {}) {
    const response = await fetch("http://127.0.0.1:" + worker.port + "/v1", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-NLC-Policy": "social-2",
        Authorization: "Bearer " + user?.access,
      },
      body: JSON.stringify({ op, ...body }),
    });
    const value = await response.json();
    assert.ok(!value.error, op + " " + value.error);
    return value;
  }
  const users = [];
  for (const name of ["Viewer", "Alpha", "Bravo", "Charlie"]) {
    const u = await call(null, "register", { name });
    await call(u, "chat_keys", {
      bundle: {
        curve: "a".repeat(43),
        sign: "b".repeat(43),
        pre: "c".repeat(43),
        sig: "d".repeat(86),
      },
      zlib: 1,
    });
    users.push(u);
  }
  const [viewer, a, b, c] = users;
  const id = viewer.uid;
  for (const u of [a, b, c]) {
    await call(u, "request", { tag: viewer.tag });
    await call(viewer, "accept", { id: u.uid });
  }
  async function send(u, kind = "image") {
    const mid = crypto.randomUUID();
    if (kind === "image") {
      await call(u, "chat_blob_start", { mid, id, bytes: 512 });
      await call(u, "chat_blob_put", {
        mid,
        id,
        n: 0,
        data: Buffer.alloc(512).toString("base64"),
      });
    }
    await call(u, "chat_send", {
      id,
      mid,
      kind,
      boxes: {
        [viewer.device]: kind === "image" ? "opaque" : "x".repeat(175000),
      },
    });
    return mid;
  }
  async function status(u, mid) {
    return (await call(u, "chat_status", { ids: [mid] })).states[0].status;
  }
  const first = await send(b),
    second = await send(a);
  await send(a);
  await send(b);
  await send(a);
  await send(b);
  await send(a);
  assert.equal(await status(a, second), "expired");
  assert.equal(await status(b, first), "waiting");
  await send(c);
  assert.equal(await status(b, first), "expired");
  assert.equal((await call(c, "chat_budget")).remaining, 100000000 - 484);
  const held = crypto.randomUUID();
  await call(b, "chat_blob_start", { id, mid: held, bytes: 512 });
  await send(c);
  await call(b, "chat_blob_put", {
    id,
    mid: held,
    n: 0,
    data: Buffer.alloc(512).toString("base64"),
  });
  await call(b, "chat_blob_cancel", { id, mid: held });
  for (const u of [a, b, c]) {
    await call(viewer, "prefs", {
      key: "contact",
      peer: u.uid,
      field: "chat",
      value: false,
    });
    await call(viewer, "prefs", {
      key: "contact",
      peer: u.uid,
      field: "chat",
      value: true,
    });
  }
  const oldest = await send(b, "text"),
    own = await send(a, "text");
  for (let i = 0; i < 3; i++) await send(b, "text");
  await send(a, "text");
  assert.equal(await status(a, own), "expired");
  assert.equal(await status(b, oldest), "waiting");
  await send(c, "text");
  assert.equal(await status(b, oldest), "expired");
});
