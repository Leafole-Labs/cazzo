# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['scripts/pyi_entry_server.py'],
    pathex=['server/src'],
    binaries=[],
    datas=[('server/src/cazzo_server/web', 'cazzo_server/web')],
    hiddenimports=[
        'cazzo_server',
        'cazzo_server.main',
        'cazzo_server.app',
        'cazzo_server.config',
        'cazzo_server.database',
        'cazzo_server.users.authentication',
        'cazzo_server.users.manager',
        'cazzo_server.users.permissions',
        'cazzo_server.repositories.manager',
        'cazzo_server.repositories.storage',
        'argon2',
        'argon2.low_level',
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
    a.datas,
    [],
    name='cazzo-server',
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
