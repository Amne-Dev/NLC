"""Installation-linked multiplayer targets in launcher_config.json."""
import ipaddress
import re
import time
import uuid


def parse_address(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or "%" in value:
        raise ValueError("Enter a valid server address.")
    address = value.strip()
    port = None
    if address.startswith("["):
        match = re.fullmatch(r"\[([^\]]+)\](?::([0-9]+))?", address)
        if not match:
            raise ValueError("Use [IPv6]:port.")
        host, port = match.groups()
        host = str(ipaddress.IPv6Address(host))
    elif address.count(":") > 1:
        host = str(ipaddress.IPv6Address(address))
    else:
        host = address
        if ":" in address:
            host, port = address.split(":")
        host = host.encode("idna").decode("ascii")
        if re.fullmatch(r"[0-9.]+", host):
            host = str(ipaddress.IPv4Address(host))
        elif len(host) > 253 or not all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in host.removesuffix(".").split(".")
        ):
            raise ValueError("Enter an IP address or domain name.")
    if port is not None:
        if not re.fullmatch("[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        port = int(port)
    return host, port


def address_key(address):
    host, port = parse_address(address)
    return f"{host.rstrip('.').lower()}|{port or 25565}"


def quick_play_address(address):
    host, port = parse_address(address)
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{port}" if port else host


def complete_command(command, address):
    # The library expands Quick Play only if the inherited game manifest declares
    # the feature. This also handles snapshots and loader-specific version IDs.
    if "--quickPlayMultiplayer" not in command:
        host, port = parse_address(address)
        command.extend(["--server", host])
        if port:
            command.extend(["--port", str(port)])


def collection(cfg):
    rows = cfg.get("launch_servers", [])
    seen = set()
    if not isinstance(rows, list):
        raise TypeError("Invalid launch_servers in launcher_config.json")
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) and row[k].strip()
            for k in ("id", "name", "address", "installation_id")
        ) or row["id"] in seen:
            raise ValueError("Damaged server entry in launcher_config.json. Check the backup.")
        seen.add(row["id"])
        for key in ("custom_icon", "server_icon"):
            if key in row and (not isinstance(row[key], str) or not re.fullmatch("[a-f0-9]{64}|", row[key])):
                raise ValueError("Invalid server icon reference.")
    return rows


def find(rows, server_id):
    for row in rows:
        if row["id"] == server_id:
            return row
    raise ValueError("Server no longer exists.")


def installation(cfg, key):
    for item in cfg["installations"]:
        if item["id"] == key:
            return item
    raise ValueError("Installation missing. Choose another installation in server settings.")


def update(cfg, payload):
    rows = collection(cfg)
    action = payload["operation"]
    key = payload.get("id")
    selected = cfg.get("selected_server_id")
    now = time.time()
    if action == "save":
        name = payload["name"].strip()
        if not name or len(name) > 128:
            raise ValueError("Use a server name of 1 to 128 characters.")
        address = payload["address"].strip()
        parse_address(address)
        inst = installation(cfg, payload["installation_id"])
        if key:
            row = find(rows, key)
        else:
            row = {"id": str(uuid.uuid4()), "created_at": now}
            rows.append(row)
        row.update(name=name, address=address, installation_id=inst["id"],
                   custom_icon=payload.get("custom_icon", ""), server_icon=payload.get("server_icon", ""),
                   modified_at=now)
        selected = row["id"]
    elif action != "list":
        row = find(rows, key)
        index = rows.index(row)
        if action == "delete":
            rows.remove(row)
        elif action == "duplicate":
            copy = dict(row, id=str(uuid.uuid4()), name=row["name"][:121] + " (copy)",
                        created_at=now, modified_at=now)
            copy.pop("last_launched_at", None)
            rows.insert(index + 1, copy)
            selected = copy["id"]
        elif action in ("up", "down"):
            target = index + (1 if action == "down" else -1)
            if 0 <= target < len(rows):
                rows[index], rows[target] = rows[target], rows[index]
        elif action == "select":
            selected = key
        elif action == "started":
            row["last_launched_at"] = now
        else:
            raise ValueError("Unknown server operation.")
    if not any(r["id"] == selected for r in rows):
        selected = rows[0]["id"] if rows else ""
    for index, row in enumerate(rows):
        if row.get("order") != index:
            row.update(order=index, modified_at=now)
    cfg.update(launch_servers=rows, selected_server_id=selected)
    collection(cfg)
    result = []
    for row in rows:
        try:
            from .friends import fingerprint
            result.append(dict(row, server_key=fingerprint(row["address"]),
                               directory_key=address_key(row["address"])))
        except ValueError:
            result.append(dict(row, invalid=True))
    return {"servers": result, "selected": selected}

