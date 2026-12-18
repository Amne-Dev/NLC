# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata
from pathlib import Path

_spec_dir = Path(SPECPATH).resolve()
REPO_ROOT = _spec_dir.parent.parent if _spec_dir.name == "backend" else _spec_dir

a = Analysis(
    [str(REPO_ROOT / 'src' / 'backend' / 'agent.py')],
    pathex=[str(REPO_ROOT), str(REPO_ROOT / 'src' / 'backend')],
    binaries=[],
    datas=[
        (str(REPO_ROOT / 'VERSION'), '.'),
    ] + collect_data_files('certifi') + copy_metadata('keyring'),
    hiddenimports=[
        'requests',
        'nlc.net.skin_fetch',
        'nlc.core.compatibility',
        'dns.resolver',
        'websocket',
        'sqlcipher3._sqlite3',
        'vodozemac.vodozemac',
        'minecraft_launcher_lib',
        'PIL',
        'PIL.Image',
        'cryptography',
        'cryptography.hazmat.primitives',
        'cryptography.hazmat.primitives.ciphers.aead',
        'cryptography.hazmat.backends.openssl',
        'certifi',
        'urllib3',
        'charset_normalizer',
        'idna',
        'nlc',
        'nlc.cdc_engine',
        'nlc.core',
        'nlc.core.vault',
        'nlc.core.skins',
        'nlc.core.launch',
        'nlc.core.versions',
        'nlc.core.instances',
        'nlc.core.skin_renderer',
        'nlc.core.discord_rpc',
        'pypresence',
        'nlc.net',
        'nlc.net.ms_auth',
        'nlc.net.capes',
        'nlc.net.elyby_auth',
        'nlc.net.skin_server',
        'nlc.net.mod_icons',
        'nlc.storage',
        'nlc.storage.config',
        'nlc.version',
    ] + (['keyring.backends.Windows'] if sys.platform == 'win32' else
         collect_submodules("keyring.backends") + collect_submodules("secretstorage") + collect_submodules("jeepney")),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    contents_directory='_nlc_runtime',
    name='agent',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=sys.platform != "win32",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

bundle = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False, name="nlc-agent",
)
