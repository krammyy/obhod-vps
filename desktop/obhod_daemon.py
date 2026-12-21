# -*- coding: utf-8 -*-
"""
Headless OBHOD background daemon.

Serves the local Unix-socket IPC ($XDG_RUNTIME_DIR/obhod.sock) so the
iRiS/Quickshell widget and OBHOD GUI share one state even when the GUI
window is closed.

By default, starting the daemon does NOT stop or alter any live tunnels.
When the user explicitly toggles a profile via IPC/widget, the daemon updates
OBHOD's servers.json and applies the tunnel switch safely (delegating to the
active system units during the zero-downtime transition window).
"""
from __future__ import annotations

import signal
import subprocess
import sys
import threading

import obhod_core as core
import obhod_ipc as ipc
import obhod_linux as platform_layer

core.set_platform(platform_layer)

_SYSTEMCTL = "/run/current-system/sw/bin/systemctl"
_PKEXEC = "/run/wrappers/bin/pkexec"
_AWG_CTL = "/usr/local/libexec/hostkey-vpn-control"


def _run_systemctl(action: str, unit: str) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            [_SYSTEMCTL, "--no-ask-password", action, unit],
            capture_output=True, text=True, timeout=15,
        )
        if res.returncode == 0:
            return True, ""
        return False, (res.stderr or res.stdout or f"systemctl {action} {unit} failed").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _apply_profile_toggle(profile_id: str, enabled: bool) -> tuple[bool, str]:
    """Toggle a profile in OBHOD state and apply it on Linux safely."""
    data = core.load_servers()
    target = next((s for s in data.get("servers") or [] if s.get("id") == profile_id), None)
    if not target:
        return False, f"Профиль не найден: {profile_id}"

    name_l = str(target.get("name") or "").lower()
    proto = core.native_protocol(target)

    # Identify matching transitional unit on this machine.
    if proto == "OpenVPN" or "офис" in name_l:
        ok, err = _run_systemctl("start" if enabled else "stop", "hostkey-office.service")
        if not ok:
            return False, err
    elif "резерв" in name_l or target.get("host") == "185.184.120.250":
        ok, err = _run_systemctl("start" if enabled else "stop", "hostkey-reserve-tun.service")
        if not ok:
            return False, err
    elif proto == "AmneziaWG" or "hostkey" in name_l:
        action = "up" if enabled else "down"
        try:
            res = subprocess.run(
                [_PKEXEC, _AWG_CTL, action],
                capture_output=True, text=True, timeout=25,
            )
            if res.returncode != 0:
                return False, (res.stderr or res.stdout or f"awg {action} failed").strip()
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    # Persist state in OBHOD as the single source of truth.
    is_office = (proto == "OpenVPN" or "офис" in name_l)
    for s in data.get("servers") or []:
        if s.get("id") == profile_id:
            s["enabled"] = enabled
        elif enabled and not is_office:
            s_proto = core.native_protocol(s)
            s_office = (s_proto == "OpenVPN" or "офис" in str(s.get("name") or "").lower())
            if not s_office:
                s["enabled"] = False
    if enabled and not is_office:
        data["active"] = profile_id
    core.save_servers(data)
    return True, ""


def _sync_exceptions_to_hostkey(reason: str, args: dict | None = None) -> None:
    """Keep legacy exceptions.json mirrored while hostkey-* split routing runs."""
    if not reason.startswith("exceptions."):
        return
    try:
        exc_tool = "/home/qvoste/.local/share/hostkey-vpn/exceptions.py"
        py = "/run/current-system/sw/bin/python3"
        if reason == "exceptions.set_paused" and args is not None:
            subprocess.run(
                [py, exc_tool, "pause", "on" if args.get("paused") else "off"],
                capture_output=True, timeout=5,
            )
        elif reason == "exceptions.toggle" and args:
            subprocess.run(
                [py, exc_tool, "toggle", str(args.get("kind", "")), str(args.get("value", ""))],
                capture_output=True, timeout=5,
            )
        elif reason == "exceptions.add" and args:
            subprocess.run(
                [py, exc_tool, "add", str(args.get("kind", "")),
                 str(args.get("name") or args.get("value") or ""),
                 str(args.get("value", "")),
                 "true" if args.get("subdomains", True) else "false"],
                capture_output=True, timeout=5,
            )
        elif reason == "exceptions.remove" and args:
            subprocess.run(
                [py, exc_tool, "remove", str(args.get("kind", "")), str(args.get("value", ""))],
                capture_output=True, timeout=5,
            )
    except Exception:
        pass


def _is_profile_live(target: dict) -> bool:
    name_l = str(target.get("name") or "").lower()
    proto = core.native_protocol(target)
    if proto == "OpenVPN" or "офис" in name_l:
        return ipc._live_systemd_active("hostkey-office.service")
    if "резерв" in name_l or target.get("host") == "185.184.120.250":
        return ipc._live_systemd_active("hostkey-reserve-tun.service")
    if proto == "AmneziaWG" or "hostkey" in name_l:
        return ipc._live_systemd_active("hostkey-awg.service")
    return False


def _auto_connect_enabled(server: ipc.ObhodIpcServer) -> None:
    """On daemon start, ensure any profiles marked enabled in OBHOD are running.
    Never restarts a tunnel that is already active (zero downtime)."""
    try:
        data = core.load_servers()
        changed = False
        for s in data.get("servers") or []:
            if s.get("enabled") and not _is_profile_live(s):
                ok, err = _apply_profile_toggle(str(s.get("id") or ""), True)
                if ok:
                    changed = True
                else:
                    print(f"auto-connect failed for {s.get('name')}: {err}", file=sys.stderr, flush=True)
        if changed:
            server.broadcast("autoconnect")
    except Exception as exc:
        print(f"auto-connect error: {exc}", file=sys.stderr, flush=True)


def main() -> int:
    stop_evt = threading.Event()

    def _on_signal(signum, frame) -> None:
        stop_evt.set()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    server = ipc.ObhodIpcServer(
        on_profile_toggle=_apply_profile_toggle,
        on_change=_sync_exceptions_to_hostkey,
    )
    try:
        server.start()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"OBHOD daemon listening on {server.path}", flush=True)
    threading.Thread(target=_auto_connect_enabled, args=(server,), daemon=True).start()
    stop_evt.wait()
    server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
