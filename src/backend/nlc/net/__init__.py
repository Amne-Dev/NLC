"""Keep the public re-exports without initializing game and network clients at startup."""
from importlib import import_module

_EXPORTS = {
    "get_http_session": "nlc.net.http",
    "DEFAULT_TIMEOUT": "nlc.net.http",
    "download_file": "nlc.net.downloader",
    "LocalSkinServer": "nlc.net.skin_server",
    "ElyByAuth": "nlc.net.elyby_auth",
    "MicrosoftDeviceAuth": "nlc.net.ms_auth",
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module(_EXPORTS[name]), name)
    globals()[name] = value
    return value
