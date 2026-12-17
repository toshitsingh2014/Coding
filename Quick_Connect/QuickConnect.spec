# PyInstaller spec for Windows builds of Quick Connect.
# From this folder: python -m PyInstaller --noconfirm QuickConnect.spec

a = Analysis(
    ["quick_connect/__main__.py"],
    pathex=["."],
    binaries=[],
    datas=[],
    hiddenimports=["websockets", "websockets.asyncio", "websockets.asyncio.server"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Quick Connect",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
)
