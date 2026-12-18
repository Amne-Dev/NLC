"""Version catalogue IPC adapters. Import network clients on demand."""
from __future__ import annotations

from typing import Any, Dict, Optional


def handle_versions_list(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from nlc.core.versions import get_versions_for_loader
    payload = payload or {}
    loader = payload.get("loader") or "Vanilla"
    include_snapshots = bool(payload.get("include_snapshots", False))
    data = get_versions_for_loader(loader=loader, include_snapshots=include_snapshots)
    return {
        "status": "success",
        "loader": data["loader"],
        "releases": data["releases"],
        "snapshots": data["snapshots"],
        "latest_release": data.get("latest_release", ""),
        "latest_snapshot": data.get("latest_snapshot", ""),
        "versions": data["all"] if include_snapshots else data["releases"],
        "data": data,
    }


def handle_loaders_list(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from nlc.core.versions import get_available_loaders, get_modpack_loaders
    data = {"loaders": get_available_loaders(), "modpack_loaders": get_modpack_loaders()}
    return {"status": "success", **data, "data": data}
