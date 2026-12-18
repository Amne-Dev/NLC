import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { migrateLinks, bindAccount } from "../links.ts";

test("legacy links migrate once and each verified account has an independent cooldown", () => {
  const db = new DatabaseSync(":memory:");
  const sql = {
    exec(q, ...params) {
      const rows = db.prepare(q).all(...params);
      return { toArray: () => rows };
    },
  };
  db.exec(
    "CREATE TABLE links(provider TEXT,subject TEXT,uid TEXT,PRIMARY KEY(provider,subject),UNIQUE(uid,provider)); INSERT INTO links VALUES('Microsoft','one','old')",
  );
  migrateLinks(sql);
  migrateLinks(sql);
  const move = (subject, id, ts, confirm = true) =>
    bindAccount(sql, "Microsoft", subject, id, confirm, ts);
  assert.throws(() => move("one", "new", 101, false), /already/);
  assert.equal(move("one", "new", 101), "old");
  assert.equal(move("one", "new", 102), "");
  assert.equal(move("two", "new", 102, false), "");
  assert.equal(
    db.prepare("SELECT count(*) n FROM links WHERE uid='new'").get().n,
    2,
  );
  assert.equal(move("two", "other", 103), "new");
  migrateLinks(sql);
  assert.throws(() => move("one", "old", 101 + 604799), /again/);
  assert.equal(move("one", "old", 101 + 604800), "new");
  assert.throws(() => move("one", "new", 102 + 604800), /again/);
  db.close();
});
