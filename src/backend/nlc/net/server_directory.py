"""Opt-in, locally cached Java server directory."""
import json
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

import requests

from nlc.core.servers import address_key, parse_address
from nlc.net import server_status

_URL = "https://minecraftserverslist.org/api/v1/servers"
_lock = threading.Lock()
_attempts = {}
_icon_lock = threading.Lock()
_icon_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="directory-icons")
_icon_pending = {}
_ICON_TTL = 24 * 60 * 60
_ICON_RETRY = 30 * 60


def _read(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("rows"), list):
            if type(value.get("time", 0)) in (int, float):
                return value
        return {}
    except (OSError, ValueError):
        return {}



def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        temporary = tmp.name
        json.dump(data, tmp)
    try:
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def browse(path, refresh=True):
    with _lock:
        cached = _read(path)
        now = time.time()
        if (not refresh or now - cached.get("time", 0) < 86400
                or now - _attempts.get(path, 0) < 900):
            return cached.get("rows", [])
        _attempts[path] = now
        try:
            rows, seen = [], set()
            for page in range(1, 5):
                response = requests.get(
                    _URL, params={"page": page}, timeout=5, allow_redirects=False,
                    headers={"User-Agent": "Amne-Dev/NLC server discovery"},
                )
                response.raise_for_status()
                result = response.json()
                for entry in result["servers"]:
                    address = entry.get("javaAddress")
                    try:
                        key = address_key(address)
                    except (ValueError, TypeError, AttributeError):
                        continue
                    if key in seen:
                        continue
                    seen.add(key)
                    players = entry.get("players")
                    rows.append({
                        "key": key, "address": address, "name": str(entry.get("name") or address)[:128],
                        "version": str(entry.get("version") or "")[:80],
                        "players": max(0, min(players, 2147483647)) if type(players) is int else -1,
                        "online": entry.get("online") is True,
                    })
                    if len(rows) == 100:
                        break
                if len(rows) == 100 or page >= result["pages"]:
                    break
            _write(path, {"time": now, "rows": rows})
            return rows
        except (OSError, ValueError, TypeError, KeyError, AttributeError, requests.RequestException):
            if cached:
                return cached["rows"]
            raise ValueError("Server discovery is unavailable. Try again later.")


def lookup(path, key):
    row = next((r for r in browse(path, refresh=False) if r["key"] == key), None)
    if row is None:
        raise ValueError("Refresh discovery to find this server again.")
    return row



def _fetch_icon(address, icon_dir):
    try:
        host, port = parse_address(address)
        info, _ = server_status.public_status(host, port)
        favicon = info.get("favicon")
        if not favicon:
            return ""
        return server_status.thumbnail(favicon, icon_dir, True)
    except (OSError, EOFError, ValueError, TypeError, AttributeError, Image.DecompressionBombError):
        return ""



def _icon_records(path):
    records = {}
    for row in _read(path).get("rows", []):
        if not isinstance(row, dict):
            continue
        key, icon, stamp = row.get("key"), row.get("icon"), row.get("time")
        if not isinstance(key, str) or type(stamp) not in (int, float) or not isinstance(icon, str):
            continue
        if icon and (len(icon) != 64 or any(char not in "0123456789abcdef" for char in icon)):
            continue
        records[key] = row
    return records


def visible_icons(path, keys, icon_dir):
    """Return cached thumbnails first on future visits and bound new probes per batch."""
    icon_index = path.with_name("directory-icons.json")
    rows = {row["key"]: row for row in _read(path).get("rows", [])}
    if not isinstance(keys, list):
        return {}
    keys = list(dict.fromkeys(key for key in keys[:20] if isinstance(key, str) and key in rows))
    if not keys:
        return {}
    now = time.time()
    result, waiting = {}, {}
    with _icon_lock:
        cached = _icon_records(icon_index)
        for key in keys:
            entry = cached.get(key, {})
            icon = entry.get("icon", "")
            if icon and (icon_dir / f"{icon}.png").is_file() and now - entry.get("time", 0) < _ICON_TTL:
                result[key] = icon
            elif entry and not icon and now - entry["time"] < _ICON_RETRY:
                result[key] = ""
            else:
                request = (icon_index, key)
                future = _icon_pending.get(request)
                if future is None:
                    future = _icon_workers.submit(_fetch_icon, rows[key]["address"], icon_dir)
                    _icon_pending[request] = future
                waiting[key] = future

    updates = {key: future.result() for key, future in waiting.items()}
    if updates:
        with _icon_lock:
            cached = _icon_records(icon_index)
            for key, icon in updates.items():
                _icon_pending.pop((icon_index, key), None)
                cached[key] = {"key": key, "icon": icon, "time": now}
            newest = sorted(cached.values(), key=lambda row: row["time"], reverse=True)[:256]
            try:
                _write(icon_index, {"rows": newest})
            except OSError:
                pass
        result.update(updates)
    return result


def details(path, key, icon_dir):
    row = dict(lookup(path, key))
    host, port = parse_address(row["address"])
    try:
        info, _ = server_status.query(host, port, 3, None)
    except (OSError, ValueError, EOFError):
        return row
    version = info.get("version")
    if isinstance(version, dict):
        row["version"] = str(version.get("name") or row["version"])[:80]
    players = info.get("players")
    if isinstance(players, dict) and type(players.get("online")) is int:
        row["players"] = max(0, min(players["online"], 2147483647))
    row["online"] = True
    if info.get("favicon"):
        try:
            row["icon"] = server_status.thumbnail(info["favicon"], icon_dir, True)
        except (ValueError, OSError, TypeError, AttributeError, Image.DecompressionBombError):
            pass
    return row
