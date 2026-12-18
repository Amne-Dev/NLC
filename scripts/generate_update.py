"""Sign and validate the complete release before publishing any files."""

import argparse
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/backend"))
from nlc.background_update import WINDOWS, validate
from nlc.cdc_engine import build_cdc_index, sign_cdc_index, verify_cdc_signature


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--platform", choices=["windows", "linux"], required=True)
    args = parser.parse_args()
    version = (ROOT / "VERSION").read_text().strip()
    if (
        os.getenv("GITHUB_REF_TYPE") == "tag"
        and os.environ["GITHUB_REF_NAME"] != "v" + version
    ):
        raise SystemExit("Tag does not match VERSION")
    names = (
        WINDOWS
        if args.platform == "windows"
        else {f"NewLauncher-{version}-x86_64.AppImage"}
    )
    for name in names:
        path = args.dir / name
        if not path.is_file() or not path.stat().st_size:
            raise SystemExit(f"Missing or empty update file: {name}")
    if args.platform == "windows":
        with zipfile.ZipFile(args.dir / "assets.zip") as archive:
            if not any(Path(n).match("_nlc_runtime/python*.dll") for n in archive.namelist()):
                raise SystemExit("Missing Python runtime in assets.zip")
            if archive.testzip():
                raise SystemExit("Corrupt assets.zip")
        for name in ("agent.exe", "NyLuna.exe"):
            index = json.loads((args.dir / f"{name}.cdc.json").read_bytes())
            verify_cdc_signature(index)
    files = [
        build_cdc_index(args.dir / name, version)
        for name in sorted(names)
    ]
    manifest = {
        "format": 1,
        "platform": args.platform,
        "version": version,
        "files": files,
    }
    sign_cdc_index(manifest, os.environ["NLC_UPDATE_SIGNING_PRIVATE_KEY_B64"])
    validate(manifest, args.platform, "0.0.0")
    (args.dir / f"nlc-{args.platform}.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
