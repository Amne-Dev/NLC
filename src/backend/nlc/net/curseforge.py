"""Client for Ny-Luna's hosted CurseForge catalog."""

import os
import re
from urllib.parse import urlsplit

PROJECT_PREFIX = "cf-"
PROJECT_TYPES = {6: "mod", 12: "resourcepack", 4471: "modpack", 6552: "shader"}
PROJECT_SECTIONS = {"mod": "mc-mods", "modpack": "modpacks", "resourcepack": "texture-packs", "shader": "shaders"}
LOADERS = {1: "forge", 4: "fabric", 5: "quilt", 6: "neoforge"}


def catalog_request(session, payload):
    endpoint = os.environ.get("NLC_CURSEFORGE_URL", "https://nlc-curseforge.aboumazoued.workers.dev").strip().rstrip("/")
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        return {"status": "error", "msg": "The Ny-Luna CurseForge catalog is not configured."}

    action = payload.get("action", "search")
    if action == "search":
        path = "/v1/search"
        fields = ("type", "query", "version", "loader", "sort", "offset")
    elif action in ("project", "files"):
        project_id = str(payload.get("project_id", ""))
        if not re.fullmatch(r"[1-9][0-9]{0,9}", project_id):
            return {"status": "error", "msg": "Invalid CurseForge project ID."}
        path = f"/v1/projects/{project_id}"
        fields = ()
        if action == "files":
            path += "/files"
            fields = ("version", "loader", "offset")
    else:
        return {"status": "error", "msg": "Unknown CurseForge catalog action."}

    params = {key: payload[key] for key in fields if payload.get(key) is not None}
    try:
        reply = session.get(endpoint + path, params=params, timeout=15, allow_redirects=False)
        if reply.status_code != 200:
            messages = {
                400: "The CurseForge search or filter is invalid.",
                404: "The CurseForge project could not be found.",
                429: "Too many CurseForge requests. Try again shortly.",
            }
            return {"status": "error", "msg": messages.get(reply.status_code, "The CurseForge catalog is unavailable.")}
        result = reply.json()
    except (ValueError, OSError):
        return {"status": "error", "msg": "The CurseForge catalog could not be reached."}
    data = result.get("data") if isinstance(result, dict) else None
    expected = dict if action == "project" else list
    if not isinstance(data, expected):
        return {"status": "error", "msg": "The CurseForge catalog returned an invalid response."}
    return {"status": "success", "data": data, "pagination": result.get("pagination")}


def _catalog_data(session, payload):
    result = catalog_request(session, payload)
    if result["status"] != "success":
        raise RuntimeError(result["msg"])
    return result["data"]


def _project_card(project):
    project_id = int(project["id"])
    slug = project.get("slug", "")
    kind = PROJECT_TYPES.get(project.get("classId"))
    if project_id <= 0 or not kind or not re.fullmatch(r"[a-zA-Z0-9_-]+", slug):
        return None
    file_indexes = project.get("latestFilesIndexes") or []
    versions = list(dict.fromkeys(i["gameVersion"] for i in file_indexes if i.get("gameVersion")))
    loaders = list(dict.fromkeys(LOADERS[i["modLoader"]] for i in file_indexes if i.get("modLoader") in LOADERS))
    logo = (project.get("logo") or {}).get("thumbnailUrl") or ""
    host = urlsplit(logo).hostname or ""
    icon = logo if logo.startswith("https://") and host.endswith(".forgecdn.net") else ""
    authors = project.get("authors") or []
    return {
        "project_id": f"{PROJECT_PREFIX}{project_id}",
        "slug": slug,
        "title": project.get("name") or slug,
        "description": project.get("summary") or "",
        "icon_url": icon,
        "author": authors[0].get("name", "") if authors else "",
        "project_type": kind,
        "categories": loaders,
        "versions": versions,
        "downloads": int(project.get("downloadCount") or 0),
        "website_url": f"https://www.curseforge.com/minecraft/{PROJECT_SECTIONS[kind]}/{slug}",
    }


def search_projects(session, payload, kind):
    request = {"type": kind, "query": payload.get("query", ""), "offset": payload.get("offset") or 0}
    version = payload.get("version")
    loader = payload.get("loader")
    if version and version.lower() != "all":
        request["version"] = version
    if loader and loader.lower() in LOADERS.values() and kind in ("mod", "modpack"):
        request["loader"] = loader.lower()
    sort = (payload.get("sort") or "").lower()
    request["sort"] = sort if sort in ("downloads", "updated") else "relevance"
    return [card for project in _catalog_data(session, request) if (card := _project_card(project))]


def project_details(session, source_id, include_files=False):
    project_id = source_id.removeprefix(PROJECT_PREFIX)
    card = _project_card(_catalog_data(session, {"action": "project", "project_id": project_id}))
    if not card or card["project_id"] != source_id:
        raise RuntimeError("CurseForge project is unavailable.")
    card["id"] = source_id
    card["loaders"] = card["categories"]
    if not include_files:
        return card

    files = _catalog_data(session, {"action": "files", "project_id": project_id})
    card["versions"] = [
        {
            "id": str(file["id"]),
            "name": file.get("displayName") or file.get("fileName") or "File",
            "game_versions": [v for v in file.get("gameVersions", []) if re.match(r"^\d", v)],
            "loaders": [v.lower() for v in file.get("gameVersions", []) if v.lower() in LOADERS.values()],
            "files": [{"filename": file.get("fileName") or "", "size": file.get("fileLength") or 0}],
        }
        for file in files if isinstance(file.get("id"), int) and file["id"] > 0
    ]
    return card
