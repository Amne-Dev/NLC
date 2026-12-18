import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

from PIL import Image


def test_agent_import_without_optional_features():
    backend = Path(__file__).resolve().parents[2] / "src" / "backend"
    code = """
import sys
import agent
agent.handle_loaders_list()
import nlc.core.social, nlc.background_update
assert not ({"PIL.Image", "minecraft_launcher_lib", "requests", "nlc.core.skin_renderer"} & sys.modules.keys())
"""
    subprocess.run([sys.executable, "-c", code], cwd=backend, check=True, timeout=30)


def test_repair_only_legacy_icons(tmp_path):
    from nlc.core.pack_icons import repair_once

    icon = tmp_path / "pack" / "icon.png"
    icon.parent.mkdir()
    Image.new("RGB", (32, 32)).save(icon, "JPEG")
    repair_once(tmp_path)
    with Image.open(icon) as image:
        assert image.format == "PNG"
    before = icon.stat().st_mtime_ns
    repair_once(tmp_path)
    assert icon.stat().st_mtime_ns == before


def test_discord_initializes_once_on_status(monkeypatch):
    import agent

    start = Mock()
    monkeypatch.setattr(agent, "_discord_initialized", False)
    monkeypatch.setattr(agent, "init_discord_rpc", start)
    agent.discord_status({})
    agent.discord_status({})
    start.assert_called_once()
