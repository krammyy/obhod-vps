# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import hashlib
from PyInstaller.utils.hooks import collect_all
root = Path(SPECPATH)
msi = root / 'vendor' / 'amneziawg-amd64-3.1.0.msi'
assert hashlib.sha256(msi.read_bytes()).hexdigest() == 'a1b48ea8699cd347832a3691d832004574ef8ad65bcf887611ac8acb99b7de8b'
sb = root / 'vendor' / 'sing-box.exe'
assert hashlib.sha256(sb.read_bytes()).hexdigest().upper() == 'C2885B15698DE614373C0A9E5BEF1C8DB5190125E339F462950134A082A6D98C'
ctk_datas, ctk_bins, ctk_imports = collect_all('customtkinter')
wv_datas, wv_bins, wv_imports = collect_all('webview')
a = Analysis(
    ['obhod_app.py'], pathex=[str(root)],
    binaries=ctk_bins + wv_bins + [(str(root / 'vendor' / 'sing-box.exe'), '.')],
    datas=ctk_datas + wv_datas
          + [(str(root / asset), '.') for asset in ('obhod.ico', 'obhod-icon.png', 'obhod-theme.json')]
          + [(str(root / 'ui'), 'ui')]
          + [(str(msi), '.')],
    hiddenimports=ctk_imports + wv_imports + [
        'PIL.ImageTk', 'pystray', 'pystray._win32', 'obhod_profiles', 'obhod_awg', 'obhod_openvpn',
        'obhod_net', 'obhod_log', 'obhod_shell', 'obhod_failover',
        'obhod_updater', 'obhod_webview', 'obhod_provision',
    ], excludes=['obhod_linux'],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='OBHOD',
          console=False, upx=False, icon=str(root / 'obhod.ico'))
