import gzip
import json
import socket

import pytest
import nbtlib

from nlc.core import server_sync
from nlc.net import server_directory


def test_directory_filters_java_and_caches_for_a_day(tmp_path, monkeypatch):
    requests = []
    now = [200_000]

    class Response:
        def __init__(self, page):
            self.page = page

        def raise_for_status(self):
            pass

        def json(self):
            return {"pages": 2, "servers": [
                {"name": "Bedrock Only", "bedrockAddress": "bedrock.example"},
                {"name": "Hypixel", "javaAddress": "mc.hypixel.net", "players": 20},
                {"name": "Other", "javaAddress": "other.example"} if self.page == 2
                else {"name": "Invalid", "javaAddress": "https://example.org"},
            ]}

    def get(url, **kwargs):
        page = kwargs["params"]["page"]
        requests.append(page)
        return Response(page)

    monkeypatch.setattr(server_directory.time, "time", lambda: now[0])
    monkeypatch.setattr(server_directory.requests, "get", get)
    path = tmp_path / "directory.json"
    assert server_directory.browse(path, refresh=False) == []
    assert requests == []
    result = server_directory.browse(path)
    assert [r["name"] for r in result] == ["Hypixel", "Other"]
    assert server_directory.lookup(path, "mc.hypixel.net|25565")["version"] == ""
    now[0] += 86399
    assert server_directory.browse(path) == result
    assert requests == [1, 2]
    now[0] += 1
    assert server_directory.browse(path) == result
    assert requests == [1, 2, 1, 2]


def test_directory_keeps_last_cache_on_failed_refresh(tmp_path, monkeypatch):
    path = tmp_path / "stale.json"
    path.write_text('{"time": 100, "rows": [{"name": "Cached"}]}', encoding="utf-8")
    attempts = []
    monkeypatch.setattr(server_directory.time, "time", lambda: 200_000)

    def fail(*args, **kwargs):
        attempts.append(1)
        raise server_directory.requests.ConnectionError("offline")

    monkeypatch.setattr(server_directory.requests, "get", fail)
    assert server_directory.browse(path) == [{"name": "Cached"}]
    assert server_directory.browse(path) == [{"name": "Cached"}]
    assert attempts == [1]



def test_visible_directory_icons_cache_success_and_missing_icons(tmp_path, monkeypatch):
    catalog = tmp_path / "directory.json"
    icons = tmp_path / "icons"
    icons.mkdir()
    cache_key = "a" * 64
    (icons / f"{cache_key}.png").touch()
    names = ["first.example", "second.example", "offscreen.example"]
    catalog.write_text(json.dumps({"rows": [
        {"key": f"{name}|25565", "address": name} for name in names
    ]}), encoding="utf-8")
    calls = []

    def probe(address, _):
        calls.append(address)
        return cache_key if address == names[0] else ""

    monkeypatch.setattr(server_directory, "_fetch_icon", probe)
    visible = [f"{name}|25565" for name in names[:2]]
    assert server_directory.visible_icons(catalog, visible + ["unknown", visible[0]], icons) == {
        visible[0]: cache_key, visible[1]: "",
    }
    assert sorted(calls) == names[:2]
    assert server_directory.visible_icons(catalog, visible, icons) == {
        visible[0]: cache_key, visible[1]: "",
    }
    assert sorted(calls) == names[:2]


def test_public_status_skips_private_dns_answers(monkeypatch):
    from nlc.net import server_status

    local = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 25565))
    public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 25565))
    calls = []

    def query(host, port, timeout, cancel, endpoint):
        calls.append(endpoint)
        return {"players":{}}, 1

    monkeypatch.setattr(server_status, "_query", query)
    monkeypatch.setattr(server_status.socket, "getaddrinfo", lambda *args, **kwargs: [local, public])
    server_status.public_status("directory.example", 25565)
    assert calls == [("8.8.8.8", 25565)]
    monkeypatch.setattr(server_status.socket, "getaddrinfo", lambda *args, **kwargs: [local])
    with pytest.raises(ValueError, match="no public address"):
        server_status.public_status("directory.example", 25565)


def entry(name, address):
    return nbtlib.Compound({"name": nbtlib.String(name), "ip": nbtlib.String(address)})


def test_sync_preserves_manual_entries_and_removes_only_owned_entries(tmp_path):
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    path = source / "servers.dat"
    nbtlib.File({
        "servers": nbtlib.List[nbtlib.Compound]([entry("Manual", "manual.example")]),
        "unknown": nbtlib.String("Keep"),
    }, gzipped=True).save(path)
    original = path.read_bytes()
    journal = tmp_path / "owned.json"
    manual = dict(name="NLC copy", address="MANUAL.example:25565", installation_id="a")
    managed = dict(name="Managed", address="managed.example", installation_id="a")
    dirs = {"a": source, "b": destination, "c": source}
    run = lambda rows: server_sync.reconcile(journal, rows, dirs.__getitem__)
    assert run([manual, managed, dict(managed, installation_id="c")]) == []
    assert path.with_name("servers.dat.nlc-original").read_bytes() == original
    assert gzip.decompress(path.read_bytes()).startswith(b"\x0a")
    assert [str(e["name"]) for e in nbtlib.load(path)["servers"]] == ["Manual", "Managed"]
    pinged = nbtlib.load(path)
    pinged["servers"][1]["icon"] = nbtlib.String("favicon supplied by a server status ping")
    pinged.save(path)
    assert run([dict(managed, installation_id="b")]) == []
    assert nbtlib.load(path)["unknown"] == "Keep"
    assert [str(e["name"]) for e in nbtlib.load(path)["servers"]] == ["Manual"]
    target = destination / "servers.dat"
    edited = nbtlib.load(target)
    edited["servers"][0]["name"] = nbtlib.String("Edited in Minecraft")
    edited.save(target)
    assert run([]) == []
    assert nbtlib.load(target)["servers"][0]["name"] == "Edited in Minecraft"


def test_sync_preserves_unreadable_and_concurrently_changed_files(tmp_path, monkeypatch):
    path = tmp_path / "servers.dat"
    path.write_bytes(b"broken")
    journal = tmp_path / "ownership.json"
    rows = [dict(name="New", address="mc.example", installation_id="a")]
    assert server_sync.reconcile(journal, rows, lambda _: tmp_path)
    assert path.read_bytes() == b"broken"
    assert not journal.exists()
    try:
        server_sync.atomic_write(path, b"overwrite", unchanged=b"before")
    except OSError:
        pass
    else:
        raise AssertionError("Concurrent change should prevent replacement")
    assert path.read_bytes() == b"broken"


def test_sync_defers_only_busy_directories(tmp_path):
    busy = tmp_path / "busy"
    free = tmp_path / "free"
    dirs = {"a": busy, "b": free}
    rows = [
        dict(name=key, address="mc.example", installation_id=key)
        for key in dirs
    ]
    journal = tmp_path / "ownership.json"
    assert server_sync.reconcile(journal, rows, dirs.__getitem__, {busy}) == []
    assert not (busy / "servers.dat").exists()
    assert (free / "servers.dat").exists()
    assert server_sync.reconcile(journal, rows, dirs.__getitem__) == []
    assert (busy / "servers.dat").exists()
