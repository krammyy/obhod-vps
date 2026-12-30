# -*- coding: utf-8 -*-
"""
Linux (Debian) layer.

The .deb installs sing-box to /opt/obhod-vps/sing-box with
cap_net_admin,cap_net_raw,cap_net_bind_service, so the GUI and the tunnel run
as the desktop user — no root, no pkexec. Browser policies are not touched on
Linux; Privacy mode still enforces strict routing, DoH and an IPv6 block.
"""
from __future__ import annotations

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import obhod_core as core

FONT = "DejaVu Sans"
FONT_MONO = "DejaVu Sans Mono"
PRIVACY_EXTRA = ""
SYSTEM_SINGBOX = Path("/opt/obhod-vps/sing-box")
_LOCK_HANDLE = None


def app_dir() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "obhod-vps"
    base.mkdir(parents=True, exist_ok=True)
    try:
        base.chmod(0o700)
    except OSError:
        pass
    return base


def protect_file(path: Path) -> None:
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _candidates() -> list[Path]:
    here = Path(__file__).resolve().parent
    return [SYSTEM_SINGBOX, here / "sing-box", here / "vendor" / "linux" / "sing-box",
            core.resource_dir() / "sing-box"]


def ensure_singbox() -> Path:
    for path in _candidates():
        if path.is_file() and os.access(path, os.X_OK):
            return path
    found = shutil.which("sing-box")
    if found:
        return Path(found)
    raise FileNotFoundError("sing-box не найден: переустановите пакет obhod-vps")


def has_net_admin(path: Path) -> bool:
    if os.geteuid() == 0:
        return True
    getcap = shutil.which("getcap") or "/usr/sbin/getcap"
    try:
        out = subprocess.run([getcap, str(path)], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return False
    return "cap_net_admin" in out


def pid_path() -> Path:
    return app_dir() / "obhod.pid"


def log_path() -> Path:
    return app_dir() / "obhod.log"


def core_log_tail() -> str:
    if not log_path().is_file():
        return ""
    return re.sub(r"\x1b\[[0-9;]*m", "", log_path().read_text(encoding="utf-8", errors="replace")[-800:])


def prepare_privileges() -> bool:
    return True


def acquire_single_instance() -> bool:
    global _LOCK_HANDLE
    _LOCK_HANDLE = open(app_dir() / "gui.lock", "w")
    try:
        fcntl.flock(_LOCK_HANDLE, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def fatal_box(text: str) -> None:
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror(core.APP_NAME, text[:800])
        root.destroy()
    except Exception:
        print(text, file=sys.stderr)


def run_hidden(args: list[str], timeout: float | None = 30) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _cmdline_of(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def is_our_process(pid: int) -> bool:
    # /proc/<pid>/exe is unreadable here: a binary started with file capabilities
    # is non-dumpable, so its /proc entry belongs to root. cmdline stays readable.
    args = _cmdline_of(pid)
    if len(args) < 4 or args[1] != "run":
        return False
    try:
        return Path(args[0]).resolve() == ensure_singbox().resolve() and Path(args[3]) == core.config_file()
    except Exception:
        return False


def find_running_pid() -> int | None:
    p = pid_path()
    if p.is_file():
        raw = p.read_text(encoding="ascii", errors="ignore").strip()
        if raw.isdigit() and is_our_process(int(raw)):
            return int(raw)
    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass
    return None


def tun_up() -> bool:
    ip = shutil.which("ip") or "/usr/sbin/ip"
    try:
        out = run_hidden([ip, "-o", "-4", "addr", "show"], timeout=5).stdout
    except Exception:
        return False
    return core.TUN_ADDR in out


def stop_singbox() -> None:
    pid = find_running_pid()
    if pid:
        core.emit_log(f"Остановка sing-box · PID {pid}", "CMD")
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and is_our_process(pid):
            time.sleep(0.2)
        if is_our_process(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    try:
        pid_path().unlink(missing_ok=True)
    except Exception:
        pass


def clear_leftovers() -> None:
    # sing-box removes its own nftables/ip rules on SIGTERM.
    pass


def launch_singbox(cfg: Path) -> bool:
    sb = ensure_singbox()
    if not has_net_admin(sb):
        core.emit_log(f"У {sb} нет cap_net_admin · выполните: sudo setcap "
                      f"cap_net_admin,cap_net_raw,cap_net_bind_service+ep {sb}", "ERROR")
    err = open(log_path(), "w", encoding="utf-8", errors="replace")
    try:
        proc = subprocess.Popen([str(sb), "run", "-c", str(cfg)], stdout=subprocess.DEVNULL, stderr=err,
                                start_new_session=True)
    finally:
        err.close()
    pid_path().write_text(str(proc.pid), encoding="ascii")
    core.emit_log(f"sing-box запущен · PID {proc.pid}", "INFO")
    for _ in range(50):
        time.sleep(0.5)
        if proc.poll() is not None:
            return False
        if tun_up():
            core.emit_log(f"TUN готов · {core.TUN_ADDR}", "OK")
            return True
    return proc.poll() is None and tun_up()


_FF_PRIVACY_BEGIN = "// BEGIN OBHOD PRIVACY"
_FF_PRIVACY_END = "// END OBHOD PRIVACY"
_FF_PRIVACY_BLOCK = (
    f"{_FF_PRIVACY_BEGIN}\n"
    'user_pref("media.peerconnection.ice.default_address_only", true);\n'
    'user_pref("geo.enabled", false);\n'
    'user_pref("network.trr.mode", 5);\n'
    f"{_FF_PRIVACY_END}\n"
)


def _firefox_profile_dirs() -> list[Path]:
    home = Path.home()
    roots = [
        home / ".mozilla" / "firefox",
        home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
        home / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
    ]
    profiles: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for prefs in root.glob("*/prefs.js"):
            if prefs.is_file() and prefs.parent not in profiles:
                profiles.append(prefs.parent)
    return profiles


def _strip_ff_privacy_block(text: str) -> str:
    pattern = re.compile(
        rf"(?:^|\n){re.escape(_FF_PRIVACY_BEGIN)}.*?{re.escape(_FF_PRIVACY_END)}\n?",
        re.DOTALL,
    )
    cleaned = pattern.sub("\n", text)
    return cleaned.lstrip("\n") if not text.startswith("\n") else cleaned


def apply_privacy_policies() -> None:
    for prof in _firefox_profile_dirs():
        user_js = prof / "user.js"
        existing = ""
        if user_js.is_file():
            try:
                existing = user_js.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        cleaned = _strip_ff_privacy_block(existing)
        if cleaned and not cleaned.endswith("\n"):
            cleaned += "\n"
        try:
            user_js.write_text(cleaned + _FF_PRIVACY_BLOCK, encoding="utf-8")
        except OSError:
            pass


def restore_privacy_policies() -> None:
    for prof in _firefox_profile_dirs():
        user_js = prof / "user.js"
        if not user_js.is_file():
            continue
        try:
            existing = user_js.read_text(encoding="utf-8", errors="replace")
            if _FF_PRIVACY_BEGIN not in existing:
                continue
            cleaned = _strip_ff_privacy_block(existing)
            user_js.write_text(cleaned, encoding="utf-8")
        except OSError:
            pass


def privacy_policies_ok() -> bool:
    return True


def legacy_config_present() -> bool:
    return False


def set_window_icon(root) -> None:
    for path in (Path("/usr/share/icons/hicolor/256x256/apps/obhod-vps.png"),
                 Path(__file__).resolve().parent / "obhod-icon.png"):
        if path.is_file():
            try:
                import tkinter
                img = tkinter.PhotoImage(file=str(path))
                root.iconphoto(True, img)
                root._obhod_icon = img
            except Exception:
                pass
            return


def ssh_key_dir() -> Path:
    path = app_dir() / "keys"
    path.mkdir(exist_ok=True)
    path.chmod(0o700)
    return path


def setup_app_icon() -> Path | None:
    for path in (Path("/usr/share/icons/hicolor/256x256/apps/obhod-vps.png"),
                 Path(__file__).resolve().parent / "obhod-icon.png"):
        if path.is_file():
            return path
    return None


def set_app_user_model_id() -> None:
    pass


def _autostart_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart"
    return base / "obhod.desktop"


def get_autostart() -> bool:
    return _autostart_file().is_file()


def set_autostart(enabled: bool) -> None:
    desktop = _autostart_file()
    if not enabled:
        desktop.unlink(missing_ok=True)
        return
    desktop.parent.mkdir(parents=True, exist_ok=True)
    app_py = Path(__file__).resolve().with_name("obhod_app.py")
    exec_cmd = shutil.which("obhod-vps") or f"{sys.executable} {app_py}"
    icon = setup_app_icon()
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={core.APP_NAME}\n"
        f"Exec={exec_cmd}\n"
        f"Icon={icon or 'obhod-vps'}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n",
        encoding="utf-8",
    )


_NFT_TABLE = "obhod_ks"


def _nft_cmd(args: list[str]) -> subprocess.CompletedProcess | None:
    nft = shutil.which("nft") or "/usr/sbin/nft"
    if not Path(nft).is_file():
        return None
    cmd = [nft, *args]
    if os.geteuid() != 0:
        pkexec = shutil.which("pkexec")
        if pkexec:
            cmd = [pkexec, *cmd]
    try:
        return run_hidden(cmd, timeout=10)
    except Exception:
        return None


def enable_kill_switch(vpn_server_ip: str | list[str] = "") -> None:
    """Block non-VPN egress on Linux using a dedicated nftables table."""
    import ipaddress
    disable_kill_switch()
    raw_ips: list[str] = []
    if isinstance(vpn_server_ip, str):
        if vpn_server_ip.strip():
            raw_ips.append(vpn_server_ip.strip())
    elif vpn_server_ip:
        raw_ips = [str(item).strip() for item in vpn_server_ip if str(item).strip()]
    allow_v4: list[str] = []
    allow_v6: list[str] = []
    for raw in raw_ips:
        try:
            parsed_ip = ipaddress.ip_address(raw)
            if isinstance(parsed_ip, ipaddress.IPv4Address) and str(parsed_ip) not in allow_v4:
                allow_v4.append(str(parsed_ip))
            elif isinstance(parsed_ip, ipaddress.IPv6Address) and str(parsed_ip) not in allow_v6:
                allow_v6.append(str(parsed_ip))
        except ValueError:
            pass
    ruleset = (
        f"add table inet {_NFT_TABLE}\n"
        f"add chain inet {_NFT_TABLE} output {{ type filter hook output priority 0; policy drop; }}\n"
        f"add rule inet {_NFT_TABLE} output oifname \"lo\" accept\n"
        f"add rule inet {_NFT_TABLE} output oifname \"vnic*\" accept\n"
        f"add rule inet {_NFT_TABLE} output oifname \"obh*\" accept\n"
        f"add rule inet {_NFT_TABLE} output oifname \"tun*\" accept\n"
        f"add rule inet {_NFT_TABLE} output ct state established,related accept\n"
        f"add rule inet {_NFT_TABLE} output ip daddr {{ 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8 }} accept\n"
        f"add rule inet {_NFT_TABLE} output ip6 daddr {{ ::1, fc00::/7, fe80::/10 }} accept\n"
    )
    for ip4 in allow_v4:
        ruleset += f"add rule inet {_NFT_TABLE} output ip daddr {ip4} accept;\n"
    for ip6 in allow_v6:
        ruleset += f"add rule inet {_NFT_TABLE} output ip6 daddr {ip6} accept;\n"
    nft = shutil.which("nft") or "/usr/sbin/nft"
    if not Path(nft).is_file():
        raise RuntimeError("nftables (nft) не найден для Kill Switch")
    cmd = [nft, "-f", "-"]
    if os.geteuid() != 0:
        pkexec = shutil.which("pkexec")
        if pkexec:
            cmd = [pkexec, *cmd]
    res = subprocess.run(cmd, input=ruleset, text=True, capture_output=True, timeout=10)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or "Не удалось применить правила nftables").strip()[:200])


def disable_kill_switch() -> None:
    _nft_cmd(["delete", "table", "inet", _NFT_TABLE])


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    opener = shutil.which("xdg-open")
    if opener:
        subprocess.Popen([opener, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
