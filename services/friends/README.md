# NLC Friends

The launcher connects only after the player enables Friends or restores an identity. The production origin is https://nlc-friends.aboumazoued.workers.dev. Local development overrides it with NLC_FRIENDS_URL. The service URL is separate from the player's Microsoft and Ely.by Minecraft sign-in settings. All friends must use the same Worker.

## Local development

Use Node 26, npm and a Python environment with the repository requirements. Run these commands in services/friends.

```powershell
npm ci
npm run check
$env:NLC_TEST_PYTHON = (Get-Command python).Source
npm test
npm run dev -- --port 8794 --local
```

The Python test option needs pytest and the backend requirements. The test runner creates a disposable local Worker. It exercises two launcher clients with simulated game events and a launch stub. The test does not require Minecraft or a Cloudflare login.

In a separate terminal at the repository root, launch the desktop client with the same Python environment.

```powershell
$env:NLC_FRIENDS_URL = 'http://127.0.0.1:8794'
cargo run --manifest-path src/frontend/Cargo.toml
```

Only loopback development URLs may use plain HTTP. Changing the origin selects a separate keyring entry. Use isolated OS profiles for different players. The local Worker keeps development state under .wrangler, so resetting it loses all local identities. Back up your recovery key before changing devices. Anyone who has the key can recover the identity. Recovery rotates the key and signs out existing devices.

## Production configuration

1. Use an NLC-controlled Workers Free account. Verify the plan, subdomain and service name before deploying. Do not enable paid overages. Run `npx wrangler deploy --dry-run` to validate the bundle. Deploy with `npx wrangler deploy` only to the intended account.
2. Register a web client with Microsoft for personal accounts and a web application with Ely.by. Set the exact redirect URL to the HTTPS Worker origin followed by `/callback`. Microsoft uses OpenID Connect with profile. Ely.by uses account_info. Registration proves provider account control, not Minecraft ownership or ownership of the chosen NLC name.
3. Set the Worker secrets using `npx wrangler secret put` separately for `MS_ID`, `MS_SECRET`, `ELY_ID` and `ELY_SECRET`. For local OAuth testing, use .dev.vars in this folder with separate test applications. Never put provider secrets in a launcher build. Missing keys disable only that provider.
4. For a different deployment, supply `NLC_FRIENDS_URL` to the launcher process with the published HTTPS origin, without a path. Verify a clean registration, link, sign-in on another device, revoke, block and deletion before distribution.
5. Keep the previous Worker deployment available for rollback. The v1 migration creates the SQLite Durable Object namespace. Preserve the namespace and its binding when updating. Never roll back by deleting the namespace.

## Behavior and limits

The /v1 endpoint accepts JSON commands and bearer-authenticated WebSocket upgrades. The launcher stores rotating credentials in the OS keyring and an offline roster and recent local server rules in friends.json. The Worker stores account IDs, hashed credentials, friend relationships, the optional registration head, preferences and rate limits. Server overrides use SHA-256 address fingerprints, which are not secret for guessable domains. The last published destination lives in the socket attachment only. Routine presence contains the server label and optional game version. The join endpoint checks the current relationship and live session twice, once for preview and again for launch.

The launcher needs to remain open. Client logs provide best-effort activity. Unsupported log formats, proxies and missing disconnect messages can cause missing or stale activity. Only use Join with people you trust. Address validation checks public DNS and SRV answers at preview and launch. Minecraft resolves DNS independently and can receive different results. An address disclosed before a privacy change cannot be recalled. Running games and manually saved entries are unaffected by revocation.

This is a small-community deployment with one SQLite identity hub and six bounded SQLite attachment shards. Check the Cloudflare dashboard for Worker requests, Durable Object requests, duration, storage rows and errors. Investigate sustained usage above 70% of any daily allowance before inviting more users. WebSockets use hibernation, a one-minute heartbeat and a periodic expiry sweep while connected. The service does not fall back to a paid product. Cloudflare quota failures can make Friends unavailable. The launcher retains an offline roster and retries with backoff. Ordinary Minecraft launch does not depend on Friends.

See [Cloudflare limits](https://developers.cloudflare.com/durable-objects/platform/pricing/), [Microsoft identity claims](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference) and [Ely.by OAuth](https://docs.ely.by/en/oauth.html).

## Social v2 rollout

The v2 migration adds Media while retaining the existing Hub namespace, IDs and provider links. Deploy from a checkout that includes web/terms.html and web/privacy.html. The Worker serves those documents directly at /terms.html and /privacy.html. Clients must acknowledge social-2 before making requests. Older clients need to update. Bump both policy constants together when materially changing the terms.

After consent, the launcher migrates saved credentials to a local per-identity keyring entry. Choosing a profile is a convenience on a trusted computer. Anyone using the same unlocked OS account can select saved identities. A Minecraft profile alone cannot establish ownership of a remote ID. Verification uses provider authorization or a recovery key.

The launcher encrypts chat with per-device Olm sessions using signed fallback keys. The service distributes public keys. Compare safety codes over another channel to detect unexpected devices. Local history uses SQLCipher. Losing the local key makes that history inaccessible. A newly enrolled device cannot decrypt earlier envelopes. The relay drops a queued envelope on the first recipient device acknowledgment and expires pending deliveries after seven days. Uploads use encrypted chunks, six 500 MB reservations and a daily UTC allowance per identity. The relay reclaims expired and downloaded files first, then the uploader’s oldest eligible screenshot and finally the oldest eligible file globally. Active transfers hold a renewable two-minute lease. The inbox evicts the same sender’s oldest envelope first, then the recipient’s oldest remaining envelope. Bounded notices are retained for up to seven days. The social-2 client supports legacy ciphertext and negotiates zlib per device.

Reports are saved as plaintext .eml drafts only after review. The user sends the draft independently. Before distribution verify that amdev+report@email.com and amdev+privacy@email.com reach monitored inboxes and arrange the stated retention process. Keep recovery keys, credential stores, conversation databases, .eml files and local Wrangler state out of version control.
