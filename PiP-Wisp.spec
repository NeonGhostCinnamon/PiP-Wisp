# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['pip_window.py'],
    pathex=[],
    binaries=[],
    datas=[('Nunito-Black.ttf', '.'), ('icon-64.png', '.'), ('icon-256.png', '.'), ('site-icon.png', '.'), ('tray-icon.png', '.'), ('PiP-Wisp.ico', '.')],
    hiddenimports=['pystray._win32'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='PiP-Wisp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['PiP-Wisp.ico'],
)


