#!/bin/sh
# Build obhod-vps_<ver>_amd64.deb. Run on Debian (WSL is fine) from the project root:
#   SITE_PACKAGES=<dir with customtkinter and darkdetect> sh packaging/linux/build_deb.sh <out_dir>
set -eu
ROOT=$(pwd)
OUT=${1:-$ROOT/dist}
VER=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' obhod_core.py | tr -d '\r')
SITE=${SITE_PACKAGES:-}
STAGE=$(mktemp -d)
PKG=$STAGE/obhod-vps_${VER}_amd64
mkdir -p "$PKG/DEBIAN" "$PKG/opt/obhod-vps/lib" "$PKG/opt/obhod-vps/ui" "$PKG/usr/bin" \
         "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/256x256/apps"

install -m 644 obhod_app.py obhod_core.py obhod_linux.py obhod_gui.py obhod_webview.py \
    obhod_updater.py obhod_provision.py obhod_icons.py obhod_profiles.py obhod_shell.py \
    obhod_awg.py obhod_openvpn.py obhod_net.py obhod_log.py obhod_failover.py obhod_ipc.py \
    obhod-theme.json obhod-icon.png obhod.ico \
    "$PKG/opt/obhod-vps/"
install -m 644 ui/index.html ui/obhod-icon.png "$PKG/opt/obhod-vps/ui/"
if [ -f server.json ]; then
    install -m 644 server.json "$PKG/opt/obhod-vps/server.json"
fi
install -m 755 vendor/linux/sing-box "$PKG/opt/obhod-vps/sing-box"
if [ -n "$SITE" ] && [ -d "$SITE/customtkinter" ]; then
    cp -r "$SITE/customtkinter" "$PKG/opt/obhod-vps/lib/"
fi
if [ -n "$SITE" ] && [ -d "$SITE/darkdetect" ]; then
    cp -r "$SITE/darkdetect" "$PKG/opt/obhod-vps/lib/"
fi
find "$PKG/opt/obhod-vps" -name __pycache__ -prune -exec rm -rf {} +
install -m 644 packaging/linux/obhod-vps.png "$PKG/usr/share/icons/hicolor/256x256/apps/obhod-vps.png"

cat > "$PKG/usr/bin/obhod-vps" <<'SH'
#!/bin/sh
export PYTHONPATH=/opt/obhod-vps/lib${PYTHONPATH:+:$PYTHONPATH}
exec /usr/bin/python3 /opt/obhod-vps/obhod_app.py "$@"
SH
chmod 755 "$PKG/usr/bin/obhod-vps"

cat > "$PKG/usr/share/applications/obhod-vps.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=OBHOD
Comment=Кроссплатформенный VPN-клиент OBHOD
Exec=obhod-vps %u
Icon=obhod-vps
Terminal=false
Categories=Network;
MimeType=x-scheme-handler/obhod;
DESK

SIZE=$(du -sk "$PKG" | cut -f1)
cat > "$PKG/DEBIAN/control" <<CTRL
Package: obhod-vps
Version: $VER
Architecture: amd64
Maintainer: krammy <noreply@obhod.local>
Installed-Size: $SIZE
Depends: python3 (>= 3.11), python3-webview | python3-tk, python3-paramiko, python3-cryptography, python3-pil, python3-qrcode, libcap2-bin, iproute2
Section: net
Priority: optional
Description: OBHOD v3 desktop VPN client (multi-VPN, sing-box TUN)
 Cross-platform monochrome VPN client supporting VLESS, Hysteria2, Trojan,
 Shadowsocks, VMess, TUIC, WireGuard, AmneziaWG, OpenVPN and obhod:// links,
 with multi-VPN priority routing, per-app rules, failover and VPS deployment.
CTRL

cat > "$PKG/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
# TUN and routing without running the GUI as root.
setcap cap_net_admin,cap_net_raw,cap_net_bind_service+ep /opt/obhod-vps/sing-box
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q /usr/share/icons/hicolor || true
exit 0
POST
cat > "$PKG/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
pkill -TERM -f '^/opt/obhod-vps/sing-box run' 2>/dev/null || true
exit 0
PRERM
chmod 755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/prerm"

mkdir -p "$OUT"
dpkg-deb --root-owner-group --build "$PKG" "$OUT/obhod-vps_${VER}_amd64.deb"
rm -rf "$STAGE"
