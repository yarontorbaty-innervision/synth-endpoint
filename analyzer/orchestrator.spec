# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for building the standalone orchestrator.

Build with:
    cd analyzer
    source venv/bin/activate
    pip install pyinstaller
    pyinstaller orchestrator.spec

This creates:
    dist/orchestrator - macOS/Linux executable
    dist/orchestrator.exe - Windows executable
"""

import sys
from pathlib import Path

block_cipher = None

# Get the analyzer directory
analyzer_dir = Path(SPECPATH)

a = Analysis(
    [str(analyzer_dir / 'analyzer' / 'playback' / 'orchestrator_bundle.py')],
    pathex=[str(analyzer_dir)],
    binaries=[],
    datas=[],
    hiddenimports=[
        'pyautogui',
        'pynput',
        'pynput.mouse',
        'pynput.keyboard',
        'httpx',
        'PIL',
        'PIL.Image',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='orchestrator',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
