"""Bounded Java status requests and content-addressed launcher thumbnails."""
import base64
import hashlib
import io
import ipaddress
import json
import os
import socket
import struct
import threading
import time
import uuid
from concurrent.futures import Future
from pathlib import Path


from nlc.core.servers import parse_address

MAX_PACKET = 131072
ICON_LIMIT = 64
STATUS_LIMIT = 16
STATUS_TTL = 20
_lock = threading.Lock()
_pending = {}
_cache = {}


def thumbnail(source, directory, remote=False):
    if remote:
        if not source.startswith("data:image/png;base64,"):
            raise ValueError("Invalid server icon")
        source = io.BytesIO(base64.b64decode(source.split(",", 1)[1], validate=True))
    else:
        source = Path(source)
        if not source.is_file() or source.stat().st_size > 12 * 1024 * 1024:
            raise ValueError("Choose an image smaller than 12 MB.")
    from PIL import Image, ImageOps
    with Image.open(source, formats=("PNG", "JPEG", "WEBP")) as image:
        if image.width * image.height > (65536 if remote else 16777216):
            raise ValueError("Image dimensions are too large.")
        image.thumbnail((64, 64))
        out = io.BytesIO()
        ImageOps.pad(image.convert("RGBA"), (64, 64)).save(out, "PNG")
    data = out.getvalue()
    key = hashlib.sha256(data).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (key + ".png")
    with _lock:
        if not path.exists():
            temporary = directory / (uuid.uuid4().hex + ".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, path)
        else:
            path.touch()
        entries = sorted(directory.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for old in entries[:-ICON_LIMIT]:
            old.unlink(missing_ok=True)
    return key


def _resolve(host, port):
    if port or ":" in host or host.replace(".", "").isdigit():
        return host, port or 25565
    import dns.resolver
    try:
        records = dns.resolver.resolve("_minecraft._tcp." + host.rstrip(".") + ".", "SRV", lifetime=2)
        record = min(records, key=lambda r: r.priority)
        return str(record.target).rstrip("."), record.port
    except dns.exception.DNSException:
        return host, 25565


def _varint(value):
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    return bytes(out + bytes([value]))


def _query(host, port, timeout, cancel, endpoint=None):
    endpoint = endpoint or _resolve(host, port)
    if cancel.is_set():
        raise InterruptedError()
    start = time.monotonic()
    deadline = start + timeout
    with socket.create_connection(endpoint, timeout=timeout) as sock:
        latency = int((time.monotonic() - start) * 1000)
        raw_host = host.encode("ascii")
        packet = (b"\x00" + _varint(765) + _varint(len(raw_host)) + raw_host
                  + struct.pack(">H", port or 25565) + b"\x01")
        sock.sendall(_varint(len(packet)) + packet + b"\x01\x00")

        def read(size):
            data = bytearray()
            while len(data) < size:
                if cancel.is_set() or time.monotonic() >= deadline:
                    raise TimeoutError()
                sock.settimeout(0.25)
                try:
                    chunk = sock.recv(size - len(data))
                except TimeoutError:
                    continue
                if not chunk:
                    raise EOFError("Incomplete status packet")
                data.extend(chunk)
            return data

        def number():
            value = 0
            for shift in range(0, 35, 7):
                byte = read(1)[0]
                value |= (byte & 127) << shift
                if byte < 128:
                    return value
            raise ValueError("Invalid VarInt")

        length = number()
        if length > MAX_PACKET or number() != 0:
            raise ValueError("Invalid status packet")
        size = number()
        if size + 1 + len(_varint(size)) != length:
            raise ValueError("Invalid status length")
        info = json.loads(read(size))
        if not isinstance(info, dict) or not {"version", "description", "players"}.intersection(info):
            raise ValueError("Invalid Minecraft status")
        return info, latency



def public_status(host, port, timeout=1.5):
    """Probe a directory host without connecting to private or special-use addresses."""
    target, target_port = _resolve(host, port)
    for _, _, _, _, address in socket.getaddrinfo(target, target_port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(address[0])
        if ip.is_global and not ip.is_multicast:
            # Use the checked numeric address so a second DNS lookup cannot change it.
            return _query(host, port, timeout, threading.Event(), endpoint=(str(ip), target_port))
    raise ValueError("The directory server has no public address.")


def cancel_test(token):
    with _lock:
        for listeners, event, _ in _pending.values():
            listeners.discard(token)
            if not listeners:
                event.set()
    return {}


def query(host, port, timeout, token):
    key = (host, port)
    with _lock:
        cached = _cache.get(key)
        if cached and time.monotonic() - cached[0] < STATUS_TTL:
            return cached[1]
        # The server browser and the wizard can ask for the same host concurrently.
        pending = _pending.get(key)
        shared = pending is not None and not pending[1].is_set()
        if shared:
            listeners, cancel, future = pending
            listeners.add(token)
        else:
            cancel = threading.Event()
            future = Future()
            _pending[key] = ({token}, cancel, future)
    if shared:
        return future.result(timeout=timeout + 2)
    try:
        result = _query(host, port, timeout, cancel)
        with _lock:
            if len(_cache) >= STATUS_LIMIT:
                _cache.pop(next(iter(_cache)))
            _cache[key] = time.monotonic(), result
        future.set_result(result)
        return result
    except Exception as exc:
        future.set_exception(exc)
        raise
    finally:
        with _lock:
            if key in _pending and _pending[key][2] is future:
                del _pending[key]


def test(payload, directory):
    try:
        host, port = parse_address(payload["address"])
    except (ValueError, UnicodeError):
        return {"status": "Invalid address. Check the host and port.", "valid": False}
    if payload.get("validate_only"):
        return {"valid": True}
    try:
        info, latency = query(host, port, 3, payload["token"])
    except (OSError, ValueError, EOFError):
        return {"valid": True, "status": "Unreachable. You can still save this server."}
    status = f"Server responded in {latency} ms."
    icon = ""
    if info.get("favicon"):
        from PIL import Image
        try:
            icon = thumbnail(info["favicon"], directory, True)
        except (ValueError, OSError, TypeError, AttributeError, Image.DecompressionBombError):
            status += " Icon unavailable."
    return {"valid": True, "status": status, "icon": icon}


def population(payload):
    """Return only the public player total, never player samples."""
    try:
        host, port = parse_address(payload["address"])
        info, _ = query(host, port, 3, None)
    except (OSError, ValueError, EOFError):
        return {"players": "Unavailable"}
    players = info.get("players")
    online = players.get("online") if isinstance(players, dict) else None
    if type(online) is not int or not 0 <= online <= 2147483647:
        return {"players": "Unknown"}
    return {"players": f"{online:,} online"}
