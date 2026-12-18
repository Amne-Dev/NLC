// Run the schema change inside the Hub's synchronous storage transaction.
export function migrateLinks(sql: SqlStorage) {
  const create =
    "CREATE TABLE IF NOT EXISTS links(provider TEXT,subject TEXT,uid TEXT,change_after INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(provider,subject))";
  const old = sql
    .exec("SELECT sql FROM sqlite_master WHERE type='table' AND name='links'")
    .toArray()[0];
  if (old && !String(old.sql).includes("change_after")) {
    sql.exec("ALTER TABLE links RENAME TO legacy_links");
    sql.exec(create);
    sql.exec(
      "INSERT INTO links(provider,subject,uid) SELECT provider,subject,uid FROM legacy_links",
    );
    sql.exec("DROP TABLE legacy_links");
  } else sql.exec(create);
  sql.exec("CREATE INDEX IF NOT EXISTS links_owner ON links(uid)");
}

// Called only after OAuth proves ownership. An ordinary link never moves an account.
export function bindAccount(
  sql: SqlStorage,
  provider: string,
  subject: string,
  uid: string,
  move: boolean,
  now: number,
) {
  const prior = sql
    .exec(
      "SELECT uid,change_after FROM links WHERE provider=? AND subject=?",
      provider,
      subject,
    )
    .toArray()[0];
  if (!prior) {
    if (move)
      throw new RangeError("No existing link. Choose Link account instead.");
    sql.exec(
      "INSERT INTO links(provider,subject,uid) VALUES(?,?,?)",
      provider,
      subject,
      uid,
    );
    return "";
  }
  if (prior.uid === uid) return "";
  if (!move)
    throw new RangeError(
      "This account already has a Friends ID. Use Move link to change it.",
    );
  if (Number(prior.change_after) > now)
    throw new RangeError(
      "You can move this link again on " +
        new Date(Number(prior.change_after) * 1000)
          .toISOString()
          .slice(0, 16)
          .replace("T", " ") +
        " UTC.",
    );
  sql.exec(
    "UPDATE links SET uid=?,change_after=? WHERE provider=? AND subject=?",
    uid,
    now + 7 * 86400,
    provider,
    subject,
  );
  return String(prior.uid);
}
