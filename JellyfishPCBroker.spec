# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['broker_server.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['pywintypes', 'pythoncom', 'win32timezone', 'win32security', 'win32api', 'win32con', 'broker_core', 'secret_store', 'appwrite_direct', 'appwrite_client', 'appwrite_http', 'appwrite_realtime', 'appwrite_schema', 'windows_accounts', 'accounts_store'],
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
    name='JellyfishPCBroker',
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
