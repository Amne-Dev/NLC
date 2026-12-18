import base64
import socket

import pytest
from nlc.core import servers
from nlc.core.launch import safe_get_minecraft_arguments
from nlc.net import server_status
from PIL import Image

import agent


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "get_config_dir", lambda: str(tmp_path))
    monkeypatch.setattr(agent, "_schedule_server_sync", lambda: None)
    return agent.get_config_manager()


def save(installation, **extra):
    return agent.handle_servers(dict({
        "operation": "save", "installation_id": installation, "name": "Local",
        "address": "[::1]:25566",
    }, **extra))


@pytest.mark.parametrize("value, expected", [
    ("127.0.0.1", ("127.0.0.1", None)),
    ("localhost:1", ("localhost", 1)),
    ("::1", ("::1", None)),
    ("[2001:db8::2]:65535", ("2001:db8::2", 65535)),
    ("play.example.org", ("play.example.org", None)),
    ("münchen.example", ("xn--mnchen-3ya.example", None)),
])
def test_address(value, expected):
    assert servers.parse_address(value) == expected
    assert servers.parse_address(servers.quick_play_address(value)) == expected


@pytest.mark.parametrize("value", [
    "", "abc:", "-a", "a..b", "a:65536", "a:0", "a:-1", "[localhost]", "999.2.3.1",
    "a:1:2", "https://example.org", "a b", "[]", "::1%3", "user@example.org",
])
def test_invalid_address(value):
    with pytest.raises(ValueError):
        servers.parse_address(value)


def test_identical_installations_keep_separate_server_links(config):
    details = {"name": "Same", "version": "1.21.1", "loader": "Fabric"}
    first, second = [agent.handle_instance_create(details)["instance"]["id"] for _ in range(2)]
    assert first != second
    selected = save(second)["selected"]
    cfg = config.load()
    target = servers.find(cfg["launch_servers"], selected)
    assert servers.installation(cfg, target["installation_id"])["id"] == second
    cfg["installations"] = [row for row in cfg["installations"] if row["id"] != second]
    with pytest.raises(ValueError, match="Installation missing"):
        servers.installation(cfg, target["installation_id"])


def test_persistence_and_installation_lifecycle(config):
    cfg = config.load()
    vanilla = cfg["installations"][0]["id"]
    cfg.pop("launch_servers")
    cfg.pop("launch_interface")
    cfg["active_installation_id"] = vanilla
    assert config.save(cfg)
    fabric = agent.handle_instance_create({"name": "Fabric", "version": "1.20.1", "loader": "Fabric"})["instance"]["id"]
    first = save(vanilla)["selected"]
    second = save(vanilla)["selected"]
    third = save(fabric)["selected"]
    data = agent.handle_servers({"operation": "up", "id": third})
    assert [row["id"] for row in data["servers"]] == [first, third, second]
    assert [row["order"] for row in data["servers"]] == [0, 1, 2]
    agent.handle_servers({"operation": "started", "id": third})
    duplicate = agent.handle_servers({"operation": "duplicate", "id": third})["selected"]
    assert "last_launched_at" not in servers.find(config.load()["launch_servers"], duplicate)
    save(fabric, id=first, name="Edited")
    agent.handle_servers({"operation": "delete", "id": duplicate})
    agent.handle_config_set({"launch_interface": "Classic Mode"})
    cfg = agent.get_config_manager().load()
    assert cfg["launch_interface"] == "Classic Mode"
    assert cfg["selected_server_id"] == first
    assert cfg["active_installation_id"] == vanilla
    assert len(cfg["installations"]) == 2
    row = servers.find(cfg["launch_servers"], first)
    assert row["name"] == "Edited" and row["installation_id"] == fabric
    assert "version" not in row and "loader" not in row
    servers.installation(cfg, fabric).update(version="1.21", name="Updated")
    assert config.save(cfg)
    assert servers.installation(config.load(), row["installation_id"])["version"] == "1.21"
    cfg["installations"] = [servers.installation(cfg, vanilla)]
    assert config.save(cfg)
    with pytest.raises(ValueError, match="Installation missing"):
        agent.handle_launch_game({"server_id": first, "installation_id": vanilla})
    assert save(vanilla, id=first)["selected"] == first


def test_corrupt_collection_is_preserved(config):
    cfg = config.load()
    cfg["launch_servers"] = [None]
    assert config.save(cfg)
    with pytest.raises(ValueError):
        save(cfg["installations"][0]["id"])
    assert config.load()["launch_servers"] == [None]


def test_arguments():
    rules = [{"action": "allow", "features": {"is_quick_play_multiplayer": True}}]
    args = [{"rules": rules, "value": ["--quickPlayMultiplayer", "${quickPlayMultiplayer}"]}]
    address = "[::1]:25566"
    options = {"nativesDirectory": "", "quickPlayMultiplayer": address}
    modern = safe_get_minecraft_arguments(args, {"id": "1.21", "type": "release"}, "", options, "")
    servers.complete_command(modern, address)
    assert modern == ["--quickPlayMultiplayer", address]
    del options["quickPlayMultiplayer"]
    assert not safe_get_minecraft_arguments(args, {"id": "1.21", "type": "release"}, "", options, "")
    legacy = []
    servers.complete_command(legacy, address)
    assert legacy == ["--server", "::1", "--port", "25566"]
    legacy.clear()
    servers.complete_command(legacy, "play.example.org")
    assert legacy == ["--server", "play.example.org"]


def test_icons(config, tmp_path):
    image = tmp_path / "local.png"
    Image.new("RGB", (300, 150)).save(image)
    key = server_status.thumbnail(image, agent.server_cache())
    save(config.load()["installations"][0]["id"], custom_icon=key)
    persisted = tmp_path / "server-icons" / (key + ".png")
    with Image.open(persisted) as thumb:
        assert thumb.size == (64, 64)
    data = "data:image/png;base64," + base64.b64encode(persisted.read_bytes()).decode()
    assert server_status.thumbnail(data, agent.server_cache(), True) == key
    assert config.load()["launch_servers"][0]["custom_icon"] == key


def test_unreachable_is_valid(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = "127.0.0.1:" + str(sock.getsockname()[1])
        result = server_status.test({"address": address, "token": ""}, tmp_path)
    assert result["valid"] and "Unreachable" in result["status"]



def test_status_protocol_and_cache(tmp_path, monkeypatch):
    import io
    import json

    image = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(image, "PNG")
    status = json.dumps({
        "description": "Local",
        "favicon": "data:image/png;base64," + base64.b64encode(image.getvalue()).decode(),
    }).encode()
    frame = b"\x00" + server_status._varint(len(status)) + status
    client, peer = socket.socketpair()
    with peer, client:
        peer.sendall(server_status._varint(len(frame)) + frame)
        monkeypatch.setattr(socket, "create_connection", lambda endpoint, timeout: client)
        payload = {"address": "127.0.0.1:25575", "token": "local-status"}
        response = server_status.test(payload, tmp_path)
        assert response["valid"] and "responded" in response["status"]
        assert (tmp_path / (response["icon"] + ".png")).exists()
        assert peer.recv(1024).endswith(b"\x01\x00")
        assert server_status.test(payload, tmp_path) == response


def test_status_does_not_accept_non_minecraft_tcp(monkeypatch, tmp_path):
    client, peer = socket.socketpair()
    with peer, client:
        peer.sendall(b"HTTP/1.1")
        monkeypatch.setattr(socket, "create_connection", lambda endpoint, timeout: client)
        result = server_status.test({"address": "127.0.0.1:25576", "token": "local"}, tmp_path)
        assert "Unreachable" in result["status"]


def test_failed_write_keeps_previous_selection(config, monkeypatch):
    inst = config.load()["installations"][0]["id"]
    previous = save(inst)["selected"]
    monkeypatch.setattr(agent, "get_config_manager", lambda: config)
    monkeypatch.setattr(config, "save", lambda data: False)
    with pytest.raises(OSError):
        save(inst)
    assert config.load()["selected_server_id"] == previous


@pytest.mark.parametrize("mode", ["standalone", "legacy", "quick_play", "fabric", "discovery"])
def test_client_command_at_process_boundary(config, tmp_path, monkeypatch, mode):
    """Exercise agent resolution and launcher-lib without starting a game or using user files."""
    import json
    import sys
    import threading
    from types import SimpleNamespace

    import minecraft_launcher_lib

    cfg = config.load()
    cfg["profiles"] = [{"name": "TestPlayer", "type": "offline", "uuid": agent.compute_offline_uuid("TestPlayer")}]
    assert config.save(cfg)
    version = "1.19.4" if mode == "legacy" else "1.21"
    folder = tmp_path / "versions" / version
    folder.mkdir(parents=True)
    game = ["--gameDir", "${game_directory}"]
    if mode != "legacy":
        game.append({"rules": [{"action": "allow", "features": {"is_quick_play_multiplayer": True}}],
                     "value": ["--quickPlayMultiplayer", "${quickPlayMultiplayer}"]})
    manifest = {"id": version, "type": "release", "libraries": [], "mainClass": "net.minecraft.client.main.Main",
                "arguments": {"game": game}}
    (folder / (version + ".json")).write_text(json.dumps(manifest))
    (folder / (version + ".jar")).touch()
    versions = [{"id": version}]
    if mode == "fabric":
        loader = "fabric-loader-0.16.0-" + version
        child = tmp_path / "versions" / loader
        child.mkdir()
        (child / (loader + ".json")).write_text(json.dumps({
            "inheritsFrom": version, "id": loader, "libraries": [], "mainClass": "KnotClient",
        }))
        versions.append({"id": loader})

    monkeypatch.setattr(minecraft_launcher_lib.utils, "get_installed_versions", lambda _: versions)
    monkeypatch.setattr(agent, "get_minecraft_dir", lambda: str(tmp_path))
    monkeypatch.setattr(agent, "_resolve_instance_mods_dir", lambda _: None)
    monkeypatch.setattr(agent, "handle_skin_flush_mojang", lambda _: None)
    monkeypatch.setattr(agent, "_async_sync_discord_avatar", lambda _: None)
    monkeypatch.setattr(minecraft_launcher_lib.install, "install_minecraft_version",
                        lambda *args, **kwargs: pytest.fail("unexpected download"))
    inst = agent.handle_instance_create({
        "name": "Test", "version": version, "loader": "Fabric" if mode == "fabric" else "Vanilla",
        "max_ram_mb": 1536, "jvm_args": "-Dtest.launch=true", "java_path": sys.executable,
    })["instance"]
    if mode == "discovery":
        from nlc.net import server_directory

        def fetch_directory(*args, **kwargs):
            pytest.fail("Discovery should use the fixture cache for this test")

        monkeypatch.setattr(server_directory.requests, "get", fetch_directory)
        assert agent.handle_server_directory({"operation": "refresh"}) == {"consent": ""}
        agent.handle_server_directory({"operation": "enabled"})
        path = agent._directory_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"rows": [{
            "key": "public.example|25565", "address": "public.example", "name": "Public"
        }]}), encoding="utf-8")
        target = "directory:public.example|25565"
    else:
        target = save(inst["id"])["selected"]
    command = []
    events = []
    done = threading.Event()

    def capture(argv, **kwargs):
        command.extend(argv)
        return SimpleNamespace(pid=1, stdout=None, wait=lambda: None, returncode=0)

    def observe(event, payload):
        if event == "launch_state_changed":
            events.append(payload)
            if payload["state"] in ("error", "stopped"):
                done.set()

    monkeypatch.setattr(agent.subprocess, "Popen", capture)
    monkeypatch.setattr(agent, "emit_event", observe)
    request = {"installation_id": inst["id"]} if mode == "standalone" else {
        "server_id": target, "version": "stale", "loader": "stale", "installation_id": "missing",
    }
    if mode == "discovery":
        request["installation_id"] = inst["id"]
    agent.handle_launch_game(request)
    assert done.wait(5), events
    assert events[-1]["state"] == "stopped", events
    assert command[0] == sys.executable
    assert "-Xmx1536M" in command and "-Dtest.launch=true" in command
    if mode == "standalone":
        assert "--server" not in command and "--quickPlayMultiplayer" not in command
        assert "last_launched_at" not in config.load()["launch_servers"][0]
    elif mode == "discovery":
        assert command[-2:] == ["--quickPlayMultiplayer", "public.example"]
        persisted = config.load()
        assert not persisted.get("launch_servers")
        assert persisted["discovery_installations"]["public.example|25565"] == inst["id"]
    else:
        assert all(event["server_id"] == target for event in events)
        assert config.load()["launch_servers"][0]["last_launched_at"]
        if mode == "legacy":
            assert command[-4:] == ["--server", "::1", "--port", "25566"]
        else:
            assert command[-2:] == ["--quickPlayMultiplayer", "[::1]:25566"]
            if mode == "fabric":
                assert "KnotClient" in command


def test_server_view_preference(config):
    cfg = config.load()
    assert cfg["server_view_mode"] == "grid"
    assert cfg["server_grid_columns"] == 0
    cfg["server_grid_columns"] = 4
    cfg["server_view_mode"] = "list"
    assert config.save(cfg)
    assert config.load()["server_view_mode"] == "list"
    assert config.load()["server_grid_columns"] == 4


def test_population_shows_zero_and_omits_sample(monkeypatch):
    players = {"online": 0, "sample": [{"name": "private"}]}
    monkeypatch.setattr(server_status, "query", lambda *_: ({"players": players}, 1))
    payload = {"address": "play.example.org"}
    assert server_status.population(payload) == {"players": "0 online"}
    players["online"] = 3400
    assert server_status.population(payload) == {"players": "3,400 online"}
    players.clear()
    assert server_status.population(payload) == {"players": "Unknown"}
    assert server_status.population({"address": ""}) == {"players": "Unavailable"}


def test_friend_match_uses_normalized_server_address(config):
    from nlc.core.friends import fingerprint

    inst = config.load()["installations"][0]["id"]
    result = save(inst, address="Play.Example.org:25565")
    assert result["servers"][0]["server_key"] == fingerprint("play.example.org")
    assert result["servers"][0]["server_key"] != fingerprint("play.example.org:25566")
    assert "server_key" not in config.load()["launch_servers"][0]


def test_custom_speed_and_unlimited(config, tmp_path, monkeypatch):
    from nlc.net import downloader

    def limit(*args, **kwargs):
        return kwargs["rate_limit_kib"]

    monkeypatch.setattr(downloader, "download_file", limit)
    dest = tmp_path / "mod.jar"
    assert agent._download_file_atomic("unused", dest) == 0
    for value in (731, 0):
        agent.handle_config_set({"updates": {"max_download_speed_kb": value}})
        assert config.load()["limit_download_speed_enabled"] == bool(value)
        assert agent._download_file_atomic("unused", dest) == value
    with pytest.raises(ValueError):
        agent.handle_config_set({"updates": {"max_download_speed_kb": -1}})
