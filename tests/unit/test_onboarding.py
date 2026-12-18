import pytest
from nlc.storage.config import ConfigManager

import agent


@pytest.fixture
def setup_config(tmp_path, monkeypatch):
    manager = ConfigManager(tmp_path / "launcher_config.json")
    monkeypatch.setattr(agent, "get_config_manager", lambda: manager)
    monkeypatch.setattr(agent, "_fetch_mojang_skin_silent", lambda _: ("", "classic"))
    monkeypatch.setattr(agent, "_async_sync_discord_avatar", lambda _: None)
    monkeypatch.setattr(agent, "emit_event", lambda *_: None)
    monkeypatch.setattr(agent._discord_rpc_manager, "set_player", lambda *_: None)
    return manager


def finish(mode="Server Mode"):
    return agent.handle_config_set({"updates": {
        "first_run_completed": True,
        "launch_interface": mode,
        "theme_id": "Nord Frost",
        "custom_accent": "#88C0D0",
        "animations_enabled": False,
    }})


def test_setup_requires_deliberate_account(setup_config):
    initial = setup_config.load()
    assert initial["profiles"] == []
    assert initial["launch_interface"] == "Server Mode"
    with pytest.raises(ValueError, match="account"):
        finish()
    assert not setup_config.load()["first_run_completed"]


@pytest.mark.parametrize("preset", ["quality", "performance"])
def test_setup_keeps_preset_and_motion_override(setup_config, preset):
    agent.handle_accounts_auth_offline({"username": "Alex"})
    settings = {"first_run_completed": True, "performance_preset": preset,
                "animations_enabled": preset == "performance", "enable_walking_mobs": preset == "quality"}
    agent.handle_config_set({"updates": settings})
    saved = setup_config.load()
    assert all(saved[k] == v for k, v in settings.items())


def test_interrupted_setup_and_replay_preserve_player_data(setup_config):
    cfg = setup_config.load()
    cfg.update(ram=2560, rpc_enabled=False, streamer_mode=True, minimize_to_tray=False)
    assert setup_config.save(cfg)
    agent.handle_accounts_auth_offline({"username": "Steve"})
    previous = setup_config.load()
    assert not previous["first_run_completed"]
    assert len(previous["profiles"]) == 1
    for mode in ("Classic Mode", "Server Mode"):
        assert finish(mode)["success"]
        saved = ConfigManager(setup_config.config_path).load()
        assert saved["first_run_completed"]
        assert saved["launch_interface"] == mode
        assert saved["theme_id"] == "Nord Frost"
        assert not saved["animations_enabled"]
        for key in ("profiles", "installations", "active_installation_id", "ram",
                    "minimize_to_tray", "rpc_enabled", "streamer_mode"):
            assert saved[key] == previous[key]


def test_failed_setup_can_retry(setup_config, monkeypatch):
    setup_config.load()
    with monkeypatch.context() as patch:
        patch.setattr(setup_config, "save", lambda _: False)
        with pytest.raises(OSError, match="save"):
            agent.handle_accounts_auth_offline({"username": "Alex"})
    assert not setup_config.load()["profiles"]
    agent.handle_accounts_auth_offline({"username": "Alex"})
    with monkeypatch.context() as patch:
        patch.setattr(setup_config, "save", lambda _: False)
        assert not finish()["success"]
    assert not setup_config.load()["first_run_completed"]
    assert finish()["success"]
    assert len(setup_config.load()["profiles"]) == 1


@pytest.mark.parametrize("preset, motion", [("performance", False), ("quality", True)])
def test_preset_and_independent_motion_override(setup_config, preset, motion):
    assert setup_config.load()["performance_preset"] == "quality"
    response = agent.handle_config_set({"updates": {"performance_preset": preset}})
    assert response["success"]
    cfg = setup_config.load()
    assert cfg["animations_enabled"] is motion
    assert cfg["enable_walking_mobs"] is motion
    agent.handle_config_set({"updates": {"smooth_animations": not motion}})
    cfg = setup_config.load()
    assert cfg["performance_preset"] == preset
    assert cfg["animations_enabled"] is not motion
    assert cfg["enable_walking_mobs"] is motion


def test_invalid_preset_does_not_mutate_config(setup_config):
    setup_config.load()
    before = setup_config.config_path.read_bytes()
    with pytest.raises(ValueError):
        agent.handle_config_set({"updates": {"performance_preset": "other"}})
    assert setup_config.config_path.read_bytes() == before


def test_restart_guard(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(agent, "_running_processes", {})
    monkeypatch.setattr(agent, "_foreground_transfers", set())
    updater = SimpleNamespace(phase="idle", installing=False)
    monkeypatch.setattr(agent, "_background_update", updater)
    assert agent.handle_restart_available()["available"]
    agent._running_processes["game"] = {}
    assert not agent.handle_restart_available()["available"]
    agent._running_processes.clear()
    agent._foreground_transfers.add(1)
    assert not agent.handle_restart_available()["available"]
    agent._foreground_transfers.clear()
    for phase in ("downloading", "verifying", "installing"):
        updater.phase = phase
        assert not agent.handle_restart_available()["available"]


@pytest.mark.parametrize("mode", ["Classic Mode", "Server Mode"])
def test_upgrade_play_choice_persists_without_replaying_setup(setup_config, mode):
    cfg = setup_config.load()
    cfg.update(first_run_completed=True, theme_id="Nord Frost",
               performance_preset="performance", animations_enabled=False)
    assert setup_config.save(cfg)
    before = agent.handle_config_get()["data"]
    assert not before.get("play_style_chosen")
    result = agent.handle_config_set({"updates": {
        "launch_interface": mode, "play_style_chosen": True,
    }})
    assert result["success"]
    saved = agent.handle_config_get()["data"]
    assert saved["play_style_chosen"] is True
    assert saved["launch_interface"] == mode
    for field in ("first_run_completed", "profiles", "theme_id", "performance_preset", "animations_enabled"):
        assert saved[field] == before[field]
