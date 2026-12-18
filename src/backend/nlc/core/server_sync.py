"""Reconcile NLC-owned entries in Minecraft's Java multiplayer list."""
import gzip
import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

import nbtlib
import psutil

from .servers import address_key


_NO_CHECK = object()


def atomic_write(path, data, unchanged=_NO_CHECK):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if unchanged is not _NO_CHECK and read_game_file(path) != unchanged:
            raise OSError("Minecraft changed its multiplayer list during synchronization.")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_game_file(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(16 * 1024 * 1024 + 1)
    except FileNotFoundError:
        return None
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("The multiplayer list is too large to synchronize safely.")
    return data


def active_game_directories():
    directories = set()
    unknown_directory = False
    for proc in psutil.process_iter(["name", "cmdline"]):
        name = (proc.info["name"] or "").lower().removesuffix(".exe")
        if name not in ("java", "javaw", "minecraft"):
            continue
        args = proc.info["cmdline"]
        if not args:
            unknown_directory = True
            continue
        directory = None
        for index, arg in enumerate(args):
            if arg == "--gameDir" and index + 1 < len(args):
                directory = args[index + 1]
                break
            if arg.startswith("--gameDir="):
                directory = arg.split("=", 1)[1]
                break
        if not directory:
            if name == "minecraft" or "net.minecraft.client.main.Main" in args:
                unknown_directory = True
            continue
        try:
            path = Path(directory)
            if not path.is_absolute():
                path = Path(proc.cwd()) / path
            directories.add(path.resolve())
        except (OSError, psutil.Error):
            unknown_directory = True
    return directories, unknown_directory


def _signature(entry):
    serialized = io.BytesIO()
    # Minecraft refreshes the favicon when the multiplayer screen pings a server.
    # It is not an edit to the entry's identity or its user-selected settings.
    fields = nbtlib.Compound({key: value for key, value in entry.items() if key != "icon"})
    fields.write(serialized)
    return hashlib.sha256(serialized.getvalue()).hexdigest()


def _entry_key(entry):
    try:
        return address_key(str(entry.get("ip", "")))
    except ValueError:
        return None


def _sync(path, desired, owned):
    original = read_game_file(path)
    compressed = bool(original and original.startswith(b"\x1f\x8b"))
    if original is None:
        root = nbtlib.File({"servers": nbtlib.List[nbtlib.Compound]()})
    else:
        if compressed:
            with gzip.GzipFile(fileobj=io.BytesIO(original)) as stream:
                data = stream.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024:
                raise ValueError("The multiplayer list is too large to synchronize safely.")
        else:
            data = original
        if not data or data[0] != 10:
            raise ValueError("Invalid Minecraft multiplayer list.")
        source = io.BytesIO(data)
        root = nbtlib.File.parse(source)
        # Require a complete document. The NBT reader tolerates some truncated values.
        check = io.BytesIO()
        root.write(check)
        if source.read(1) or check.getvalue() != data:
            raise ValueError("The multiplayer list could not be read without losing data.")
    entries = root.get("servers")
    if not isinstance(entries, nbtlib.List) or (entries and entries.subtype is not nbtlib.Compound):
        raise ValueError("Invalid Minecraft server entries.")
    if entries.subtype is not nbtlib.Compound:
        entries = root["servers"] = nbtlib.List[nbtlib.Compound]()

    by_address = {}
    for entry in entries:
        by_address.setdefault(_entry_key(entry), []).append(entry)
    next_owned = {}
    removed = set()
    changed = False
    for key, digest in owned.items():
        matches = by_address.get(key, [])
        if len(matches) != 1 or _signature(matches[0]) != digest:
            continue
        entry = matches[0]
        row = desired.get(key)
        if row is None:
            removed.add(id(entry))
            changed = True
            continue
        # Preserve any additional NBT tags and the existing display order.
        for tag, text in (("name", row["name"]), ("ip", row["address"])):
            if entry.get(tag) != text:
                entry[tag] = nbtlib.String(text)
                changed = True
        next_owned[key] = _signature(entry)
    if removed:
        entries[:] = [entry for entry in entries if id(entry) not in removed]
    for key, row in desired.items():
        if key in by_address:
            continue
        entry = nbtlib.Compound({
            "name": nbtlib.String(row["name"]),
            "ip": nbtlib.String(row["address"]),
            "hidden": nbtlib.Byte(0),
        })
        entries.append(entry)
        next_owned[key] = _signature(entry)
        changed = True
    if changed:
        if original is not None:
            first = path.with_name("servers.dat.nlc-original")
            if not first.exists():
                atomic_write(first, original)
            atomic_write(path.with_name("servers.dat.nlc-backup"), original)
        output = io.BytesIO()
        root.write(output)
        atomic_write(path, gzip.compress(output.getvalue()) if compressed else output.getvalue(),
                     unchanged=original)
    return next_owned


def reconcile(journal, rows, directory_for, busy_directories=()):
    try:
        ownership = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(ownership, dict) or any(not isinstance(v, dict) for v in ownership.values()):
            raise ValueError("Invalid NLC multiplayer ownership file.")
    except FileNotFoundError:
        ownership = {}
    desired = {}
    errors = []
    for row in rows:
        try:
            directory = directory_for(row["installation_id"])
            if directory is None:
                continue
            path = str((Path(directory) / "servers.dat").resolve())
            desired.setdefault(path, {}).setdefault(address_key(row["address"]), row)
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    unresolved = bool(errors)
    for path in sorted(desired.keys() | ownership.keys()):
        if Path(path).parent in busy_directories or (unresolved and path not in desired):
            continue
        try:
            next_owned = _sync(Path(path), desired.get(path, {}), ownership.get(path, {}))
            if next_owned != ownership.get(path, {}):
                if next_owned:
                    ownership[path] = next_owned
                else:
                    ownership.pop(path, None)
                atomic_write(journal, json.dumps(ownership, ensure_ascii=False).encode("utf-8"))
        except (OSError, ValueError, TypeError, EOFError, KeyError, OverflowError) as exc:
            errors.append(f"{path}: {exc}")
    return errors
