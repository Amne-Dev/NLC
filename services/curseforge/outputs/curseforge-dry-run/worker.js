var __defProp = Object.defineProperty;
var __name = (target, value) => __defProp(target, "name", { value, configurable: true });

// worker.mjs
var API = "https://api.curseforge.com/v1";
var CLASSES = { mod: 6, modpack: 4471, resourcepack: 12, shader: 6552 };
var LOADERS = { forge: 1, fabric: 4, quilt: 5, neoforge: 6 };
var SORT = { relevance: 1, downloads: 6, updated: 3 };
var ID = "[1-9][0-9]{0,9}";
var PROJECT = new RegExp("^/v1/projects/(" + ID + ")(/files)?$");
function response(data, status = 200) {
  return Response.json(data, {
    status,
    headers: { "Cache-Control": "no-store" }
  });
}
__name(response, "response");
function upstreamRoute(url) {
  const input = url.searchParams;
  const query = new URLSearchParams({ pageSize: "20" });
  const offset = input.get("offset") ?? "0";
  if (!/^\d{1,4}$/.test(offset)) return null;
  query.set("index", offset);
  const version = input.get("version");
  if (version) {
    if (!/^[a-zA-Z0-9._-]{1,40}$/.test(version)) return null;
    query.set("gameVersion", version);
  }
  const loader = input.get("loader");
  if (loader) {
    if (!Object.hasOwn(LOADERS, loader)) return null;
    query.set("modLoaderType", String(LOADERS[loader]));
  }
  if (url.pathname === "/v1/search") {
    const kind = input.get("type") ?? "mod";
    const sort = input.get("sort") ?? "relevance";
    const phrase = input.get("query") ?? "";
    if (!Object.hasOwn(CLASSES, kind) || !Object.hasOwn(SORT, sort) || phrase.length > 120) return null;
    query.set("gameId", "432");
    query.set("classId", String(CLASSES[kind]));
    query.set("searchFilter", phrase);
    query.set("sortField", String(SORT[sort]));
    query.set("sortOrder", "desc");
    return "/mods/search?" + query;
  }
  const project = PROJECT.exec(url.pathname);
  if (!project) return null;
  return "/mods/" + project[1] + (project[2] ? "/files?" + query : "");
}
__name(upstreamRoute, "upstreamRoute");
var worker_default = {
  async fetch(request, env) {
    if (request.method !== "GET") return response({ error: "Method not allowed." }, 405);
    const route = upstreamRoute(new URL(request.url));
    if (!route) return response({ error: "Invalid CurseForge browser request." }, 400);
    if (!env.CURSEFORGE_API_KEY || !env.BROWSER_RATE_LIMIT) {
      return response({ error: "The CurseForge browser service is unavailable." }, 503);
    }
    const client = request.headers.get("CF-Connecting-IP");
    if (!client || !(await env.BROWSER_RATE_LIMIT.limit({ key: client })).success) {
      return response({ error: "Too many CurseForge requests. Try again shortly." }, 429);
    }
    try {
      const upstream = await fetch(API + route, {
        headers: { "x-api-key": env.CURSEFORGE_API_KEY, Accept: "application/json" },
        redirect: "error",
        signal: AbortSignal.timeout(12e3)
      });
      if (upstream.status === 404) return response({ error: "CurseForge project not found." }, 404);
      if (upstream.status === 429) return response({ error: "CurseForge rate limit reached." }, 429);
      if (!upstream.ok) return response({ error: "CurseForge could not complete the request." }, 502);
      const { data, pagination } = await upstream.json();
      return response({ data, pagination });
    } catch {
      return response({ error: "CurseForge could not complete the request." }, 502);
    }
  }
};
export {
  worker_default as default
};
//# sourceMappingURL=worker.js.map
