# CurseForge catalog service

The Worker provides a read-only Minecraft catalog for the Ny-Luna browser. It uses an approved CurseForge API key from the host secret store. The launcher does not need the key.

| Request | Supported filters |
| --- | --- |
| `GET /v1/search` | `query`, `type` (mod, modpack, resourcepack, shader), `loader`, `version`, `sort`, `offset` |
| `GET /v1/projects/{id}` | Project metadata |
| `GET /v1/projects/{id}/files` | `loader`, `version`, `offset` |

The Worker requires the `CURSEFORGE_API_KEY` secret and a Cloudflare rate limiting binding named `BROWSER_RATE_LIMIT`. The binding limits requests by client IP at each Cloudflare location. It does not establish an account-wide quota.

Run `node --test services/curseforge/worker.test.mjs` for the mocked catalog tests.

For launcher integration testing, override `NLC_CURSEFORGE_URL` with an HTTPS Worker origin before starting the launcher. The agent exposes the read-only `curseforge_catalog` RPC with actions `search`, `project`, and `files`. Project and file-list requests accept a `project_id`.

Authenticated file delivery is a separate part of the integration. Use [CurseForge's documented CDN authentication](https://blog.curseforge.com/introducing-api-key-authentication-for-curseforge-file-downloads/) and honor project distribution settings. Keep the shared key out of launcher requests, redirects, and download URLs.
