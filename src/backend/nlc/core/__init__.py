"""Keep the public re-exports without initializing game and network clients at startup."""
from importlib import import_module

_EXPORTS = {
    "format_version_display": "nlc.core.versions",
    "normalize_version_text": "nlc.core.versions",
    "fetch_version_manifest": "nlc.core.versions",
    "INSTALL_MARK": "nlc.core.versions",
    "apply_launcher_lib_patches": "nlc.core.launch",
    "safe_extract_zip": "nlc.core.launch",
    "safe_inherit_json": "nlc.core.launch",
    "safe_get_minecraft_arguments": "nlc.core.launch",
    "DiscordRPCManager": "nlc.core.discord_rpc",
    "compute_skin_hash": "nlc.core.skins",
    "find_duplicate_skin": "nlc.core.skins",
    "deduplicate_and_reroute_skin": "nlc.core.skins",
    "cleanup_duplicate_skins": "nlc.core.skins",
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module(_EXPORTS[name]), name)
    globals()[name] = value
    return value
