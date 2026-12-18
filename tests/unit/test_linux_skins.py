import base64
import io
import json
import os
import socket
import time
from pathlib import Path

import pytest
from PIL import Image

import agent
from nlc.net import skin_fetch as sf
from nlc.storage import paths


def png(size=(64, 64)):
    out = io.BytesIO()
    Image.new("RGBA", size, (55, 100, 80, 255)).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize(
    "value",
    [
        "../name",
        "https://name:password@example.org/x",
        "http://example.org/x",
        "file:///etc/passwd",
        "a/b",
        "user?query",
        "https://example.org:8000/a",
        "https://a\\b/a",
        "",
    ],
)
def test_invalid_input(value):
    with pytest.raises(sf.SkinError):
        sf.parse_input(value)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "192.168.0.3",
        "::1",
        "169.254.169.254",
        "::ffff:127.0.0.1",
        "224.0.0.1",
    ],
)
def test_mixed_private_dns(monkeypatch, address):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_k: [
            (0, 0, 0, "", ("8.8.8.8", 443)),
            (0, 0, 0, "", (address, 443)),
        ],
    )
    with pytest.raises(sf.SkinError):
        sf.public_ips("example.org")


def test_redirect_revalidated(monkeypatch):
    from unittest.mock import Mock

    pool = Mock()
    response = pool.urlopen.return_value
    response.status = 302
    response.headers = {"Location": "https://localhost/x"}
    monkeypatch.setattr(sf.urllib3, "HTTPSConnectionPool", lambda *_a, **_k: pool)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **k: [
            (0, 0, 0, "", ("127.0.0.1" if host == "localhost" else "8.8.8.8", 443))
        ],
    )
    with pytest.raises(sf.SkinError):
        sf.fetch("https://example.org/x", time.monotonic() + 10)
    assert pool.urlopen.call_count == 1


@pytest.mark.parametrize(
    "value",
    [
        "Clara",
        "12345678123456781234567812345678",
        "12345678-1234-5678-1234-567812345678",
    ],
)
def test_texture_url_and_model(value, monkeypatch):
    calls = []

    def fetch(url, *_):
        calls.append(url)
        if "api.mojang" in url:
            return b'{"id":"12345678123456781234567812345678"}'
        if "sessionserver" in url:
            prop = {
                "textures": {
                    "SKIN": {
                        "url": "http://textures.minecraft.net/texture/abc",
                        "metadata": {"model": "slim"},
                    }
                }
            }
            return json.dumps(
                {
                    "name": "Clara",
                    "properties": [
                        {
                            "name": "textures",
                            "value": base64.b64encode(
                                json.dumps(prop).encode()
                            ).decode(),
                        }
                    ],
                }
            )
        assert url == "https://textures.minecraft.net/texture/abc"
        return png()

    monkeypatch.setattr(sf, "fetch", fetch)
    name, _, model = sf.retrieve(value)
    assert (name, model) == ("Clara", "slim")
    assert len(calls) == (3 if value == "Clara" else 2)


def test_fallback_and_legacy(monkeypatch):
    def fetch(url, *_):
        if "minotar.net" in url:
            return png((64, 32))
        raise sf.SkinError("Player not found")

    monkeypatch.setattr(sf, "fetch", fetch)
    _, raw, model = sf.retrieve("Clara")
    with Image.open(io.BytesIO(raw)) as img:
        assert img.size == (64, 64)
        assert img.getpixel((20, 55))[3] == 255
    assert model == "classic"


@pytest.mark.parametrize("data", [b"<html>", png((32, 32)), png()[:50]])
def test_bad_skin(data):
    with pytest.raises(sf.SkinError):
        sf.normalize(data)


def test_preview_apply_without_network(tmp_path, monkeypatch):
    root = tmp_path / "Un chemin é"
    monkeypatch.setattr(agent, "get_config_dir", lambda: str(root))
    monkeypatch.setattr(agent, "_async_sync_discord_avatar", lambda *_: None)
    monkeypatch.setattr(agent, "emit_event", lambda *_: None)
    manager = agent.get_config_manager()
    cfg = manager.load()
    cfg.update(
        profiles=[{"name": "Clara", "type": "offline", "uuid": "abc"}],
        active_profile_index=0,
    )
    assert manager.save(cfg)
    monkeypatch.setattr(sf, "fetch", lambda *_: png())
    p = agent.handle_skin_steal_preview(
        {"username": "https://example.org/s.png?value=123"}
    )
    assert p["preview_base64"]
    monkeypatch.setattr(sf, "fetch", lambda *_: pytest.fail("redownload"))
    installed = agent.handle_skin_steal({"preview_id": p["preview_id"]})
    assert Path(installed["skin_path"]).parent == root / "skins"
    assert manager.load()["profiles"][0]["skin_path"] == installed["skin_path"]
    with pytest.raises(ValueError, match="expired"):
        agent.handle_skin_steal({"preview_id": p["preview_id"]})


def test_compatibility_does_not_copy_paths(tmp_path, monkeypatch):
    from nlc.core import compatibility

    monkeypatch.setattr(
        compatibility,
        "detect_installed_javas",
        lambda: [{"path": str(tmp_path), "label": "Java 21 (21.0.2)"}],
    )
    report = json.dumps(compatibility.report(tmp_path))
    assert "Java: 21" in report and tmp_path.name not in report


@pytest.mark.skipif(os.name == "nt", reason="Linux directory conventions")
def test_legacy_and_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for category in ("CONFIG", "DATA", "CACHE"):
        monkeypatch.setenv(f"XDG_{category}_HOME", str(tmp_path / category))
    assert paths.get_config_path() == tmp_path / "CONFIG/nlc/launcher_config.json"
    assert paths.get_cache_dir() == tmp_path / "CACHE/nlc"
    assert paths.get_launcher_data_dir() == tmp_path / "DATA/nlc"
    (tmp_path / ".nlc").mkdir()
    assert paths.get_config_path() == tmp_path / ".nlc/launcher_config.json"
    assert paths.get_cache_dir() == tmp_path / ".nlc/cache"


@pytest.mark.parametrize("case,expected", [
    ("size", "size limit"),
    ("tls", "certificates"),
    ("timeout", "timed out"),
])
def test_transport_failures(monkeypatch, case, expected):
    from unittest.mock import Mock

    pool = Mock()
    monkeypatch.setattr(sf, "public_ips", lambda host: ["8.8.8.8"])
    monkeypatch.setattr(sf.urllib3, "HTTPSConnectionPool", lambda *a, **k: pool)
    if case == "tls":
        pool.urlopen.side_effect = sf.ssl.SSLError("test")
    elif case == "timeout":
        pool.urlopen.side_effect = TimeoutError
    else:
        response = pool.urlopen.return_value
        response.status = 200
        response.stream.return_value = [b"123", b"45"]
    with pytest.raises(sf.SkinError, match=expected):
        sf.fetch("https://example.org/x", time.monotonic() + 10, limit=4)
    pool.close.assert_called_once()


@pytest.mark.parametrize("desktop,signature,display,expected", [
    ("Hyprland", "", "wayland-1", "Hyprland (Wayland)"),
    ("", "private", "wayland-2", "Hyprland (Wayland)"),
    ("KDE", "", "wayland-0", "Wayland"),
    ("Hyprland", "stale", "", "X11"),
])
def test_linux_session(monkeypatch, desktop, signature, display, expected):
    from nlc.core.compatibility import linux_session

    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", signature)
    monkeypatch.setenv("WAYLAND_DISPLAY", display)
    assert linux_session() == expected


def test_hyprland_portal_detects_alternative_provider(tmp_path, monkeypatch):
    from nlc.core.compatibility import has_file_chooser

    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path))
    folder = tmp_path / "xdg-desktop-portal" / "portals"
    folder.mkdir(parents=True)
    (folder / "hyprland.portal").write_text("Interfaces=org.freedesktop.impl.portal.ScreenCast;")
    assert not has_file_chooser()
    (folder / "other.portal").write_text("Interfaces=org.freedesktop.impl.portal.FileChooser;")
    assert has_file_chooser()
