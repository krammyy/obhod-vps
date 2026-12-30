# -*- coding: utf-8 -*-
"""
OBHOD-VPS core: servers, lists, sing-box config and tunnel orchestration.

Nothing here knows about Tk or about a particular OS; the OS layer is
``obhod_win`` or ``obhod_linux`` and is bound through ``set_platform``.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import TypeGuard

APP_NAME = "OBHOD"
APP_VERSION = "3.1.5"
DEVELOPER = "krammy"
BUNDLED_SERVER_FILE = "server.json"
TUN_NAME = "vnic"
TUN_ADDR = "198.18.0.1"
TUN_IPV6_ADDR = "fdfe:dcba:9876::1/126"
NEUTRAL_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
LINK_SCHEME = "obhod://add?d="
SYNC_VIP = "198.18.0.254"
SYNC_PORT = 19444

VALID_MODES = ("vpn", "vpn_minus", "vpn_plus")
_LEGACY_MODE_MAP = {"home": "vpn", "privacy": "vpn", "work": "vpn_minus"}
MODE_NAMES = {"vpn": "VPN", "vpn_minus": "VPN-", "vpn_plus": "VPN+"}
MODE_HINTS = {
    "vpn": "Весь трафик идёт через VPN · локальная сеть остаётся доступной",
    "vpn_minus": "Весь трафик через VPN, кроме приложений и адресов из списка «VPN-»",
    "vpn_plus": "Интернет напрямую · через VPN идут только приложения и адреса из списка «VPN+»",
}
TRANSPORTS = {
    "auto": "Авто (Hysteria2 + Shadowsocks)",
    "hy2": "Только Hysteria2 (UDP)",
    "ss": "Только Shadowsocks (TCP)",
}
PROFILE_PROTOCOL_LABELS = {
    "vless": "VLESS",
    "trojan": "Trojan",
    "hysteria2": "Hysteria2",
    "shadowsocks": "Shadowsocks",
    "vmess": "VMess",
    "tuic": "TUIC",
    "wireguard": "WireGuard",
}
_PROFILE_TAG = "profile"
_PROFILE_PROTOCOL_FIELDS = {
    "vless": {"uuid", "flow", "encryption", "tls", "transport"},
    "trojan": {"password", "tls", "transport"},
    "hysteria2": {"password", "tls", "obfs"},
    "shadowsocks": {"password", "method"},
    "vmess": {"uuid", "security", "alter_id", "tls", "transport"},
    "tuic": {"uuid", "password", "congestion_control", "udp_relay_mode", "tls"},
    "wireguard": {"private_key", "peer_public_key", "pre_shared_key", "local_address", "reserved", "mtu"},
}
_VMESS_SECURITIES = {"auto", "none", "zero", "aes-128-gcm", "chacha20-poly1305"}
_TUIC_CONGESTION = {"cubic", "new_reno", "bbr"}
_SS_METHODS = {
    "aes-128-gcm", "aes-192-gcm", "aes-256-gcm", "chacha20-ietf-poly1305", "xchacha20-ietf-poly1305",
    "2022-blake3-aes-128-gcm", "2022-blake3-aes-256-gcm", "2022-blake3-chacha20-poly1305",
}

# VK blocks accounts that come from datacenter exit IPs, so its traffic has to
# stay on the local connection in every mode, Privacy included.
DEFAULT_LISTS: dict[str, list[str]] = {
    # Every mode · resolved by the local DNS so the nearest CDN nodes are used.
    "always_direct_domains": [
        "vk.com", "vk.ru", "vkontakte.ru", "vk.me", "vk.cc", "vk.link",
        "userapi.com", "vk-cdn.net", "vkuseraudio.net", "vkuservideo.net",
        "vkuserlive.net", "vkvideo.ru", "vkmessenger.com", "vk-apps.com",
        "vkforms.ru", "mvk.com",
    ],
    # VK/OK and Mail.ru ranges (safety net when SNI is not available in time).
    "always_direct_cidr": [
        "87.240.128.0/18", "95.213.0.0/18", "93.186.224.0/20", "90.156.232.0/21",
    ],
    # Work mode only.
    "work_direct_domains": [
        "discord.com", "discord.gg", "discord.media", "discordapp.com",
        "discordapp.net", "discordcdn.com", "discord.gift", "telegram.org",
        "t.me", "telegram.me", "cdn-telegram.org",
    ],
    # Always through the VPS/VPN (used in VPN+ mode).
    "proxy_domains": [],
    # IP/CIDR subnets that go through VPN in VPN+ mode (e.g. office 192.168.2.0/24).
    "proxy_cidr": [],
    # Applications (process names) that go through VPN in VPN+ mode.
    "proxy_apps": [],
    # Applications that always go through the provider, e.g. a bank client.
    "direct_apps": [],
    # Never captured by the TUN at all (LAN, Radmin VPN, …).
    "route_exclude": ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "26.0.0.0/8"],
}

LIST_TITLES = {
    "always_direct_domains": "Адреса в обход VPN (VPN-)",
    "work_direct_domains": "Напрямую в «Работе»",
    "proxy_domains": "Адреса через VPN (VPN+)",
    "proxy_cidr": "Подсети через VPN (VPN+)",
    "proxy_apps": "Приложения через VPN (VPN+)",
    "direct_apps": "Приложения в обход VPN (VPN-)",
    "always_direct_cidr": "Подсети в обход VPN (VPN-)",
    "route_exclude": "Мимо туннеля",
}
LIST_TABS = {
    "always_direct_domains": "Напрямую",
    "work_direct_domains": "Работа",
    "proxy_domains": "Через VPS",
    "proxy_cidr": "Подсети VPN+",
    "proxy_apps": "Приложения",
    "direct_apps": "Прил. мимо",
    "always_direct_cidr": "Подсети",
    "route_exclude": "Мимо TUN",
}
LIST_HINTS = {
    "always_direct_domains": "Домены, IP или подсети (по одному в строке), которые в режиме «VPN-» идут напрямую в обход VPN.",
    "work_direct_domains": "Домены, которые идут напрямую только в режиме «Работа».",
    "proxy_domains": "Домены, IP или подсети (например corp.example.com, 10.20.0.0/16), которые в режиме «VPN+» идут через VPN.",
    "proxy_cidr": "IP или подсети (CIDR), которые в режиме «VPN+» идут через VPN.",
    "proxy_apps": "Приложения (например mstsc.exe, chrome.exe), которые в режиме «VPN+» идут через VPN.",
    "direct_apps": "Приложения (например telegram.exe, банковский клиент), которые в режиме «VPN-» идут напрямую в обход VPN.",
    "always_direct_cidr": "IP-подсети (CIDR), которые в режиме «VPN-» идут напрямую.",
    "route_exclude": "Подсети, которые туннель вообще не перехватывает: локальная сеть, корпоративный VPN, Radmin.",
}
DOMAIN_LISTS = ("always_direct_domains", "work_direct_domains", "proxy_domains")
CIDR_LISTS = ("always_direct_cidr", "proxy_cidr", "route_exclude")
APP_LISTS = ("proxy_apps", "direct_apps")

SERVER_SELECTION_MODES = {
    "manual": "Ручной выбор",
    "auto_fastest": "Авто (лучший пинг)",
    "failover": "Резерв (по приоритету)",
}

DEFAULT_OPTIONS = {
    "transport": "auto",
    "doh_server": "1.1.1.1",
    "mtu": 1400,
    "kill_switch": False,
    "autostart": False,
    "log_enabled": True,
    "log_level": "standard",
    "log_dir": "",
    "server_selection": "manual",
    "failover_threshold": 3,
    "failover_cooldown_sec": 60,
    "auto_return": True,
    "auto_update": True,
    "browser_privacy": True,
    "theme": "dark",
}
LOG_LEVELS = {
    "minimal": "Базовый (ошибки и подключения)",
    "standard": "Стандартный (события + диагностика)",
    "diagnostic": "Диагностика (подробный + debug ядра)",
}

_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)*[a-z0-9-]{1,63}$")
_PROCESS_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{1,256}$")

_LOG_SINK = None
plat = None  # bound OS layer module


def set_platform(module) -> None:
    global plat
    plat = module


def set_log_sink(sink) -> None:
    global _LOG_SINK
    _LOG_SINK = sink


def emit_log(message: object, level: str = "INFO") -> None:
    """Send a status line to the GUI and optional diagnostic file logger."""
    lvl = str(level).upper()
    clean = str(message).replace("\r", " ").strip()
    if plat is not None and clean:
        try:
            import obhod_log
            opts = get_options()
            if opts.get("log_enabled", True):
                log_dir = obhod_log.resolve_log_dir(opts.get("log_dir", ""), plat.app_dir())
                obhod_log.write_entry(log_dir, lvl, clean, mode=opts.get("log_level", "standard"), enabled=True)
        except Exception:
            pass
    sink = _LOG_SINK
    if sink is None:
        return
    try:
        sink(lvl, clean)
    except Exception:
        pass


def resource_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


# ─── settings ─────────────────────────────────────────────────


def _read_json(path: Path, default):
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    plat.protect_file(path)


def settings_path() -> Path:
    return plat.app_dir() / "settings.json"


def normalize_mode(mode: str | None) -> str:
    m = _LEGACY_MODE_MAP.get(str(mode or ""), str(mode or ""))
    return m if m in VALID_MODES else "vpn_minus"


def load_settings() -> dict:
    data = _read_json(settings_path(), {})
    if not isinstance(data, dict):
        data = {}
    data["mode"] = normalize_mode(data.get("mode"))
    return data


def save_settings(data: dict) -> None:
    _write_json(settings_path(), data)


def get_mode() -> str:
    return normalize_mode(load_settings().get("mode"))


def set_mode(mode: str) -> None:
    data = load_settings()
    data["mode"] = normalize_mode(mode)
    save_settings(data)


def get_lists() -> dict[str, list[str]]:
    stored = load_settings().get("lists") or {}
    result = {}
    for key, default in DEFAULT_LISTS.items():
        value = stored.get(key)
        result[key] = list(value) if isinstance(value, list) else list(default)
    return result


def get_options() -> dict:
    stored = load_settings().get("options") or {}
    result = dict(DEFAULT_OPTIONS)
    for key in DEFAULT_OPTIONS:
        if key in stored:
            result[key] = stored[key]
    if result["transport"] not in TRANSPORTS:
        result["transport"] = "auto"
    if result["log_level"] not in LOG_LEVELS:
        result["log_level"] = "standard"
    if result["server_selection"] not in SERVER_SELECTION_MODES:
        result["server_selection"] = "manual"
    result["kill_switch"] = bool(result["kill_switch"])
    result["autostart"] = bool(result["autostart"])
    result["log_enabled"] = bool(result["log_enabled"])
    result["log_dir"] = str(result["log_dir"] or "").strip()
    result["auto_return"] = bool(result.get("auto_return", True))
    result["auto_update"] = bool(result.get("auto_update", True))
    result["browser_privacy"] = bool(result.get("browser_privacy", True))
    if result.get("theme") == "graphite":
        result["theme"] = "classic"
    if result.get("theme") not in ("dark", "light", "classic"):
        result["theme"] = "dark"
    try:
        result["failover_threshold"] = max(1, min(10, int(result["failover_threshold"])))
    except (TypeError, ValueError):
        result["failover_threshold"] = 3
    try:
        result["failover_cooldown_sec"] = max(10, min(600, int(result["failover_cooldown_sec"])))
    except (TypeError, ValueError):
        result["failover_cooldown_sec"] = 60
    return result


def _idna(value: str) -> str:
    """Convert non-ASCII (e.g. Cyrillic) domains to punycode for SNI and DNS."""
    if not value or value.isascii():
        return value
    try:
        return value.encode("idna").decode("ascii")
    except UnicodeError:
        return value


def normalize_domain(raw: str) -> str:
    value = raw.strip().lower()
    value = re.sub(r"^[a-z]+://", "", value)
    value = value.split("/", 1)[0].split(":", 1)[0]
    value = value.lstrip("*.").lstrip(".").rstrip(".")
    return _idna(value)


def normalize_process(raw: str) -> str:
    """Application name for a sing-box process_name rule: last path part, no spaces."""
    value = raw.strip().strip('"').strip("'")
    value = value.replace("\\", "/").rsplit("/", 1)[-1]
    return value.strip()


def _extract_exe_from_win_value(val: str) -> str:
    """Extract foo.exe from DisplayIcon / UninstallString / App Paths value."""
    s = (val or "").strip().strip('"').strip("'")
    if not s:
        return ""
    m = re.search(r'([^\\/"\'<>|*?]+\.exe)', s, re.IGNORECASE)
    if not m:
        return ""
    exe = m.group(1).strip()
    low = exe.lower()
    if low in {"msiexec.exe", "unins000.exe", "uninstall.exe", "uninst.exe", "setup.exe", "update.exe", "updater.exe"}:
        return ""
    return exe


def list_system_apps() -> list[dict]:
    """Return installed desktop apps and currently running processes for the app picker UI."""
    found: dict[str, dict] = {}

    def _add(proc: str, name: str = "", *, running: bool = False, kind: str = "app") -> None:
        p = normalize_process(proc)
        if not p or len(p) > 120:
            return
        key = p.lower()
        existing = found.get(key)
        clean_name = (name or "").strip()[:60]
        if existing is None:
            found[key] = {
                "process": p,
                "name": clean_name or p,
                "running": running,
                "kind": kind,
            }
        else:
            if running:
                existing["running"] = True
            if kind == "app":
                existing["kind"] = "app"
            if clean_name and (existing["name"].lower() == key or existing["name"] == existing["process"]):
                existing["name"] = clean_name

    if sys.platform == "win32":
        try:
            import winreg
            reg_paths = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            ]
            for root, sub in reg_paths:
                try:
                    with winreg.OpenKey(root, sub) as hkey:
                        count = winreg.QueryInfoKey(hkey)[0]
                        for i in range(count):
                            try:
                                sk_name = winreg.EnumKey(hkey, i)
                                with winreg.OpenKey(hkey, sk_name) as sk:
                                    try:
                                        disp = str(winreg.QueryValueEx(sk, "DisplayName")[0]).strip()
                                    except OSError:
                                        continue
                                    if not disp:
                                        continue
                                    exe = ""
                                    for field in ("DisplayIcon", "InstallLocation"):
                                        try:
                                            raw_v = str(winreg.QueryValueEx(sk, field)[0]).strip()
                                        except OSError:
                                            continue
                                        if field == "DisplayIcon":
                                            exe = _extract_exe_from_win_value(raw_v)
                                        elif not exe and raw_v and Path(raw_v).is_dir():
                                            for cand in list(Path(raw_v).glob("*.exe"))[:8]:
                                                exe = _extract_exe_from_win_value(cand.name)
                                                if exe:
                                                    break
                                        if exe:
                                            break
                                    if exe:
                                        _add(exe, disp, kind="app")
                            except OSError:
                                continue
                except OSError:
                    continue

            # App Paths registry keys (chrome.exe, msedge.exe, telegram.exe, etc.)
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as ap:
                        count = winreg.QueryInfoKey(ap)[0]
                        for i in range(count):
                            try:
                                exe_name = winreg.EnumKey(ap, i)
                                if exe_name.lower().endswith(".exe"):
                                    _add(exe_name, Path(exe_name).stem, kind="app")
                            except OSError:
                                continue
                except OSError:
                    continue
        except Exception:
            pass

        # Currently running Windows processes
        try:
            import csv
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            out = subprocess.check_output(
                ["tasklist", "/FO", "CSV", "/NH"],
                startupinfo=si,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=4,
            ).decode("utf-8", errors="ignore")
            for row in csv.reader(out.splitlines()):
                if row and row[0].lower().endswith(".exe"):
                    _add(row[0], Path(row[0]).stem, running=True, kind="process")
        except Exception:
            pass
    else:
        # Linux: installed .desktop entries
        app_dirs = [
            Path("/usr/share/applications"),
            Path("/run/current-system/sw/share/applications"),
            Path.home() / ".local/share/applications",
        ]
        for d in app_dirs:
            if not d.is_dir():
                continue
            for f in d.glob("*.desktop"):
                try:
                    name = ""
                    exe = ""
                    hidden = False
                    for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                        if line.startswith("NoDisplay=true") or line.startswith("Hidden=true"):
                            hidden = True
                        elif line.startswith("Name=") and not name:
                            name = line.split("=", 1)[1].strip()
                        elif line.startswith("Exec=") and not exe:
                            tokens = line.split("=", 1)[1].strip().split()
                            for tok in tokens:
                                if tok in ("env",) or "=" in tok or tok.startswith("%"):
                                    continue
                                tok_norm = normalize_process(tok)
                                if tok_norm in ("sh", "bash", "python", "python3", "flatpak", "steam-run"):
                                    continue
                                exe = tok_norm
                                break
                    if not hidden and exe:
                        _add(exe, name or exe, kind="app")
                except OSError:
                    continue

        # Linux: running processes from /proc/*/comm
        proc_root = Path("/proc")
        if proc_root.is_dir():
            for p in proc_root.iterdir():
                if not p.name.isdigit():
                    continue
                try:
                    comm = (p / "comm").read_text(encoding="utf-8", errors="ignore").strip()
                    if comm and not comm.startswith(("kworker", "kthread", "(", ".")):
                        _add(comm, comm, running=True, kind="process")
                except OSError:
                    continue

    return sorted(
        found.values(),
        key=lambda item: (not item["running"], item["kind"] != "app", item["name"].lower()),
    )


def parse_list(key: str, text: str) -> list[str]:
    """Parse a textbox (one item per line, # comments allowed); raises ValueError."""
    items: list[str] = []
    errors: list[str] = []
    for raw in re.split(r"[\n,;]+", text):
        raw = raw.split("#", 1)[0].strip()
        if not raw:
            continue
        if key in CIDR_LISTS:
            try:
                value = str(ipaddress.ip_network(raw, strict=False))
            except ValueError:
                errors.append(raw)
                continue
        elif key in APP_LISTS:
            value = normalize_process(raw)
            if not _PROCESS_RE.match(value):
                errors.append(raw)
                continue
        else:
            value = normalize_domain(raw)
            if not _DOMAIN_RE.match(value):
                errors.append(raw)
                continue
        if value not in items:
            items.append(value)
    if errors:
        raise ValueError(f"{LIST_TITLES[key]}: не распознано — " + ", ".join(errors[:6]))
    return items


def get_app_paths() -> dict[str, str]:
    """Process name -> exe path, remembered for icons. Config uses names only."""
    stored = load_settings().get("app_paths") or {}
    if not isinstance(stored, dict):
        return {}
    return {str(k): str(v) for k, v in stored.items() if isinstance(k, str) and isinstance(v, str)}


def save_lists_and_options(lists: dict[str, list[str]], options: dict,
                           app_paths: dict[str, str] | None = None) -> None:
    data = load_settings()
    data["lists"] = {key: list(lists.get(key, DEFAULT_LISTS[key])) for key in DEFAULT_LISTS}
    if app_paths is not None:
        allowed = set()
        for key in APP_LISTS:
            allowed.update(lists.get(key) or [])
        data["app_paths"] = {name: path for name, path in app_paths.items()
                             if name in allowed and path}
    merged = dict(DEFAULT_OPTIONS)
    merged.update({k: v for k, v in options.items() if k in DEFAULT_OPTIONS})
    data["options"] = merged
    save_settings(data)


def validate_options(transport: str, doh: str, mtu: str, *,
                     kill_switch: bool | None = None,
                     autostart: bool | None = None,
                     log_enabled: bool | None = None,
                     log_level: str | None = None,
                     log_dir: str | None = None,
                     server_selection: str | None = None,
                     browser_privacy: bool | None = None) -> dict:
    if transport not in TRANSPORTS:
        raise ValueError("Неизвестный транспорт")
    doh = doh.strip()
    try:
        ipaddress.ip_address(doh)
    except ValueError:
        if not _DOMAIN_RE.match(doh.lower()):
            raise ValueError("DNS-сервер: нужен IP или домен DoH, например 1.1.1.1")
    try:
        mtu_value = int(mtu)
    except ValueError:
        raise ValueError("MTU должен быть числом")
    if not 1200 <= mtu_value <= 1500:
        raise ValueError("MTU должен быть в диапазоне 1200–1500")
    current = get_options() if plat is not None else dict(DEFAULT_OPTIONS)
    lvl = current["log_level"] if log_level is None else log_level
    if lvl not in LOG_LEVELS:
        raise ValueError("Неизвестный уровень логирования")
    sel = current.get("server_selection", "manual") if server_selection is None else server_selection
    if sel not in SERVER_SELECTION_MODES:
        raise ValueError("Неизвестный режим выбора сервера")
    ldir = current["log_dir"] if log_dir is None else str(log_dir).strip()
    if ldir and any(ord(ch) < 32 for ch in ldir):
        raise ValueError("Некорректный путь для логов")
    return {
        "transport": transport,
        "doh_server": doh,
        "mtu": mtu_value,
        "kill_switch": current["kill_switch"] if kill_switch is None else bool(kill_switch),
        "autostart": current["autostart"] if autostart is None else bool(autostart),
        "log_enabled": current["log_enabled"] if log_enabled is None else bool(log_enabled),
        "log_level": lvl,
        "log_dir": ldir,
        "server_selection": sel,
        "failover_threshold": current.get("failover_threshold", 3),
        "failover_cooldown_sec": current.get("failover_cooldown_sec", 60),
        "browser_privacy": current.get("browser_privacy", True) if browser_privacy is None else bool(browser_privacy),
    }


# ─── servers ──────────────────────────────────────────────────


def servers_path() -> Path:
    return plat.app_dir() / ("obhod-profiles.json" if sys.platform == "win32" else "servers.json")


def awg_path(server: dict) -> Path:
    identifier = server.get("awg_id", "")
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Некорректный ID AmneziaWG-профиля")
    return servers_path().parent / "obhod-amnezia" / f"{identifier}.conf"


def native_protocol(server: dict | None) -> str:
    server = server or {}
    return "AmneziaWG" if "awg_id" in server else "OpenVPN" if "ovpn_id" in server else ""


def native_path(server: dict) -> Path:
    if "awg_id" in server:
        return awg_path(server)
    identifier = server.get("ovpn_id")
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Некорректный ID OpenVPN-профиля")
    return servers_path().parent / "obhod-openvpn" / f"{identifier}.ovpn"


def save_native_config(server: dict, text: str) -> None:
    if "awg_id" in server:
        from obhod_awg import validate_config
        validate_config(text)
    else:
        from obhod_openvpn import validate_config
        text = validate_config(text)
    path = native_path(server)
    path.parent.mkdir(exist_ok=True)
    from tempfile import NamedTemporaryFile
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(text)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def import_ovpn(path: Path, *, make_active: bool = False) -> dict:
    from obhod_openvpn import MAX_CONFIG_BYTES
    with path.open("rb") as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError("Файл OpenVPN слишком большой")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("Нужен текстовый файл .ovpn") from None
    record = {"name": path.stem, "host": "OpenVPN", "ovpn_id": secrets.token_hex(16),
              "added": time.strftime("%Y-%m-%d")}
    save_native_config(record, text)
    try:
        return add_server(record, make_active=make_active)
    except Exception:
        native_path(record).unlink(missing_ok=True)
        raise


def import_awg(path: Path, *, make_active: bool = False) -> dict:
    import obhod_awg

    try:
        with path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Файл AmneziaWG слишком большой")
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("Нужен текстовый файл AmneziaWG .conf") from None
    obhod_awg.validate_config(text)
    record = {"name": path.stem, "host": "AmneziaWG", "awg_id": secrets.token_hex(16),
              "added": time.strftime("%Y-%m-%d")}
    destination = awg_path(record)
    destination.parent.mkdir(exist_ok=True)
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    try:
        return add_server(record, make_active=make_active)
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def new_server_id() -> str:
    return "s" + secrets.token_hex(4)


def server_from_outbounds(outbounds: list[dict], name: str) -> dict:
    """Convert a sing-box outbound set (legacy server.json) into a server record."""
    hy2 = next((o for o in outbounds if o.get("type") == "hysteria2"), None)
    ss = next((o for o in outbounds if o.get("type") == "shadowsocks"), None)
    if not hy2 and not ss:
        raise ValueError("В конфигурации нет ни Hysteria2, ни Shadowsocks")
    host = str((hy2 or ss).get("server") or "")
    server = {"id": new_server_id(), "name": name, "host": host, "added": time.strftime("%Y-%m-%d")}
    if hy2:
        tls = hy2.get("tls") or {}
        server["hy2"] = {
            "port": int(hy2.get("server_port") or 2080),
            "password": str(hy2.get("password") or ""),
            "obfs": str((hy2.get("obfs") or {}).get("password") or ""),
            "sni": str(tls.get("server_name") or "obhod.fast"),
            "cert": str(tls.get("certificate") or ""),
        }
    if ss:
        server["ss"] = {
            "port": int(ss.get("server_port") or 8388),
            "method": str(ss.get("method") or "aes-256-gcm"),
            "password": str(ss.get("password") or ""),
        }
    return validate_server(server)


def _profile_string(value: object, max_length: int) -> TypeGuard[str]:
    return (isinstance(value, str) and bool(value) and len(value) <= max_length
            and all(ord(ch) >= 32 and ord(ch) != 127 for ch in value))


def _profile_fields(block: object, fields: set[str], label: str) -> dict:
    if not isinstance(block, dict) or block.keys() - fields:
        raise ValueError(f"VPN: неподдерживаемые параметры {label}")
    return block


def _validate_profile_tls(block: object, kind: str) -> None:
    tls = _profile_fields(block, {"enabled", "server_name", "alpn", "utls", "reality"}, "TLS")
    name = tls.get("server_name")
    if (tls.get("enabled") is not True or not _profile_string(name, 253)
            or not (_is_ip(name) or _DOMAIN_RE.fullmatch(name.lower()))):
        raise ValueError("VPN: некорректный TLS или SNI")
    if "alpn" in tls:
        alpn = tls["alpn"]
        if not isinstance(alpn, list) or not alpn or any(
            not _profile_string(item, 255) or not item.isascii() or any(ch.isspace() for ch in item) for item in alpn
        ):
            raise ValueError("VPN: некорректный ALPN")
    if "utls" in tls:
        utls = _profile_fields(tls["utls"], {"enabled", "fingerprint"}, "uTLS")
        if (kind == "hysteria2" or utls.get("enabled") is not True or utls.get("fingerprint") not in (
            "chrome", "firefox", "edge", "safari", "360", "qq", "ios", "android", "random", "randomized"
        )):
            raise ValueError("VPN: неподдерживаемый uTLS fingerprint")
    if "reality" in tls:
        reality = _profile_fields(tls["reality"], {"enabled", "public_key", "short_id", "key_share"}, "Reality")
        key, short_id = reality.get("public_key"), reality.get("short_id")
        if ("utls" not in tls or reality.get("enabled") is not True or not isinstance(key, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key) or not isinstance(short_id, str)
                or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){0,8}", short_id)):
            raise ValueError("VPN: некорректные параметры Reality")
        if "key_share" in reality and reality["key_share"] not in ("", "classical", "hybrid"):
            raise ValueError("VPN: некорректный key_share Reality")


def _validate_profile_outbound(block: object, host: str) -> dict:
    kind = block.get("type") if isinstance(block, dict) else None
    if not isinstance(kind, str) or kind not in _PROFILE_PROTOCOL_FIELDS:
        raise ValueError("VPN: неподдерживаемый протокол")
    outbound = _profile_fields(block, {"type", "server", "server_port"} | _PROFILE_PROTOCOL_FIELDS[kind], kind)
    port = outbound.get("server_port")
    if outbound.get("server") != host or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("VPN: некорректный адрес или порт")
    if "tls" in outbound or kind in ("trojan", "hysteria2", "tuic"):
        _validate_profile_tls(outbound.get("tls"), kind)
    if "transport" in outbound:
        tr = outbound["transport"]
        tr_type = tr.get("type") if isinstance(tr, dict) else None
        if tr_type == "ws":
            ws = _profile_fields(tr, {"type", "path", "headers"}, "WebSocket")
            path = ws.get("path")
            if not _profile_string(path, 4096) or not path.startswith("/"):
                raise ValueError("VPN: некорректный путь WebSocket")
            if "headers" in ws:
                headers = _profile_fields(ws["headers"], {"Host"}, "заголовков WebSocket")
                value = headers.get("Host")
                if not _profile_string(value, 512) or not value.isascii() or any(ch.isspace() for ch in value):
                    raise ValueError("VPN: некорректный заголовок Host")
        elif tr_type == "grpc":
            grpc = _profile_fields(tr, {"type", "service_name"}, "gRPC")
            if not _profile_string(grpc.get("service_name"), 512):
                raise ValueError("VPN: некорректный service_name gRPC")
        elif tr_type == "httpupgrade":
            hu = _profile_fields(tr, {"type", "host", "path", "headers"}, "HTTPUpgrade")
            path = hu.get("path", "/")
            if not _profile_string(path, 4096) or not path.startswith("/"):
                raise ValueError("VPN: некорректный путь HTTPUpgrade")
            if "host" in hu and (not _profile_string(hu["host"], 512) or not hu["host"].isascii()):
                raise ValueError("VPN: некорректный host HTTPUpgrade")
        elif tr_type == "xhttp":
            xh = _profile_fields(
                tr,
                {
                    "type", "mode", "host", "path", "headers",
                    "x_padding_bytes", "no_grpc_header",
                    "sc_max_each_post_bytes", "sc_min_posts_interval_ms", "xmux",
                },
                "XHTTP",
            )
            mode = xh.get("mode", "auto")
            if mode not in ("auto", "packet-up", "stream-up", "stream-one"):
                raise ValueError("VPN: некорректный режим XHTTP")
            path = xh.get("path", "/")
            if path and (not _profile_string(path, 4096) or not path.startswith("/")):
                raise ValueError("VPN: некорректный путь XHTTP")
            if "host" in xh and xh["host"] and (not _profile_string(xh["host"], 512) or not xh["host"].isascii()):
                raise ValueError("VPN: некорректный host XHTTP")
        else:
            raise ValueError("VPN: неподдерживаемый транспорт")
    if kind in ("vless", "vmess", "tuic"):
        identity = outbound.get("uuid")
        if not isinstance(identity, str) or not re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", identity
        ):
            raise ValueError(f"VPN: некорректный UUID {kind.upper()}")
        if kind == "vless":
            flow = outbound.get("flow", "")
            if flow not in ("", "xtls-rprx-vision") or (flow and ("transport" in outbound or "tls" not in outbound)):
                raise ValueError("VPN: Vision требует TCP с TLS или Reality")
        elif kind == "vmess":
            sec = outbound.get("security", "auto")
            if sec not in _VMESS_SECURITIES:
                raise ValueError("VPN: неподдерживаемый шифр VMess")
            aid = outbound.get("alter_id", 0)
            if type(aid) is not int or not 0 <= aid <= 65535:
                raise ValueError("VPN: некорректный alter_id VMess")
        elif kind == "tuic":
            if "password" in outbound and not _profile_string(outbound.get("password"), 4096):
                raise ValueError("VPN: некорректный пароль TUIC")
            cc = outbound.get("congestion_control", "cubic")
            if cc not in _TUIC_CONGESTION:
                raise ValueError("VPN: неподдерживаемый congestion_control TUIC")
            urm = outbound.get("udp_relay_mode", "native")
            if urm not in ("native", "quic"):
                raise ValueError("VPN: неподдерживаемый udp_relay_mode TUIC")
    elif kind == "wireguard":
        for key_field in ("private_key", "peer_public_key"):
            val = outbound.get(key_field)
            if not isinstance(val, str) or not re.fullmatch(r"[A-Za-z0-9+/]{42,43}=?", val):
                raise ValueError(f"VPN: некорректный ключ WireGuard ({key_field})")
        if "pre_shared_key" in outbound:
            psk = outbound["pre_shared_key"]
            if not isinstance(psk, str) or not re.fullmatch(r"[A-Za-z0-9+/]{42,43}=?", psk):
                raise ValueError("VPN: некорректный pre_shared_key WireGuard")
        addrs = outbound.get("local_address")
        if not isinstance(addrs, list) or not addrs:
            raise ValueError("VPN: WireGuard требует local_address")
        for addr in addrs:
            try:
                ipaddress.ip_interface(str(addr))
            except ValueError:
                raise ValueError("VPN: некорректный local_address WireGuard") from None
        if "mtu" in outbound:
            mtu = outbound["mtu"]
            if type(mtu) is not int or not 576 <= mtu <= 9000:
                raise ValueError("VPN: некорректный MTU WireGuard")
        if "reserved" in outbound:
            res = outbound["reserved"]
            if not isinstance(res, list) or len(res) != 3 or any(type(x) is not int or not 0 <= x <= 255 for x in res):
                raise ValueError("VPN: некорректный reserved WireGuard")
    elif not _profile_string(outbound.get("password"), 4096):
        raise ValueError("VPN: пустой или некорректный пароль")
    if "obfs" in outbound:
        obfs = _profile_fields(outbound["obfs"], {"type", "password"}, "обфускации Hysteria2")
        if obfs.get("type") != "salamander" or not _profile_string(obfs.get("password"), 4096):
            raise ValueError("VPN: поддерживается только обфускация salamander с паролем")
    if kind == "shadowsocks":
        method = outbound.get("method")
        if not isinstance(method, str) or method not in _SS_METHODS:
            raise ValueError("VPN: неподдерживаемый шифр Shadowsocks")
        if method.startswith("2022-"):
            key_size = 16 if method == "2022-blake3-aes-128-gcm" else 32
            try:
                valid_keys = all(len(base64.b64decode(key, validate=True)) == key_size
                                 for key in outbound["password"].split(":"))
            except ValueError:
                valid_keys = False
            if not valid_keys:
                raise ValueError("VPN: некорректный ключ Shadowsocks 2022")
    return outbound


def is_auto_select(server: dict) -> bool:
    return bool(server.get("auto_select_group"))


def validate_server(server: dict) -> dict:
    if is_auto_select(server):
        server["host"] = "auto"
        server["name"] = (str(server.get("name") or "Авто выбор").strip() or "Авто выбор")[:40]
        return server
    if protocol := native_protocol(server):
        native_path(server)
        if any(key in server for key in ("outbound", "hy2", "ss")) or {"awg_id", "ovpn_id"} <= server.keys():
            raise ValueError("VPN-профиль нельзя объединять с другими транспортами")
        server["host"] = protocol
        server["name"] = (str(server.get("name") or protocol).strip() or protocol)[:40]
        return server
    host = str(server.get("host") or "").strip()
    if not host or not (_is_ip(host) or _DOMAIN_RE.match(host.lower())):
        raise ValueError(f"Некорректный адрес сервера: {host!r}")
    if "outbound" in server:
        if server.get("hy2") or server.get("ss"):
            raise ValueError("VPN-профиль нельзя объединять с транспортами OBHOD")
        _validate_profile_outbound(server["outbound"], host)
        if server.get("name") and not _profile_string(server["name"], 4096):
            raise ValueError("VPN: некорректное имя профиля")
    elif not server.get("hy2") and not server.get("ss"):
        raise ValueError("У сервера нет ни одного транспорта")
    for key in ("hy2", "ss"):
        block = server.get(key)
        if not block:
            continue
        port = int(block.get("port") or 0)
        if not 1 <= port <= 65535:
            raise ValueError(f"{key}: некорректный порт")
        for field in ("password", "obfs", "sni", "method"):
            value = block.get(field)
            if value and not _TOKEN_RE.match(str(value)):
                raise ValueError(f"{key}.{field}: недопустимые символы")
        if not block.get("password"):
            raise ValueError(f"{key}: пустой пароль")
    server["name"] = (str(server.get("name") or host).strip() or host)[:40]
    server["host"] = host
    return server


def _bundled_server() -> dict | None:
    path = resource_dir() / BUNDLED_SERVER_FILE
    if not path.is_file():
        return None
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
        return server_from_outbounds(profile.get("outbounds") or [], "FastVPS")
    except Exception as exc:
        emit_log(f"Встроенный профиль не прочитан: {exc}", "WARN")
        return None


def load_servers() -> dict:
    path = servers_path()
    data = _read_json(path, None)
    if sys.platform == "win32" and not path.exists():
        legacy = _read_json(path.with_name("servers.json"), None)
        if isinstance(legacy, dict) and isinstance(legacy.get("servers"), list):
            data = legacy
            _write_json(path, data)
    if not isinstance(data, dict) or not isinstance(data.get("servers"), list):
        data = {"active": "", "servers": []}
        bundled = _bundled_server()
        if bundled:
            bundled["id"] = "bundled"
            data["servers"].append(bundled)
            data["active"] = bundled["id"]
        _write_json(servers_path(), data)
    ids = [s.get("id") for s in data["servers"]]
    if data.get("active") not in ids:
        data["active"] = ids[0] if ids else ""
    return data


def save_servers(data: dict) -> None:
    _write_json(servers_path(), data)


def list_servers() -> list[dict]:
    return load_servers()["servers"]


def update_profile_options(server_id: str, **updates) -> dict:
    """Update per-profile overrides (name, group, doh_server, mtu, sni, priority)."""
    data = load_servers()
    target = next((s for s in data["servers"] if s.get("id") == server_id), None)
    if target is None:
        raise KeyError(server_id)
    if "name" in updates and updates["name"]:
        target["name"] = str(updates["name"]).strip()[:40]
    opts = dict(target.get("profile_options") or {})
    for key in ("doh_server", "mtu", "sni", "group", "subscription_url", "priority"):
        if key not in updates:
            continue
        val = updates[key]
        if val is None or val == "":
            opts.pop(key, None)
        elif key == "mtu":
            mtu = int(val)
            if not 576 <= mtu <= 9000:
                raise ValueError("MTU должен быть в диапазоне 576..9000")
            opts[key] = mtu
        elif key == "priority":
            opts[key] = int(val)
        else:
            opts[key] = str(val).strip()
    if opts:
        target["profile_options"] = opts
    else:
        target.pop("profile_options", None)
    save_servers(data)
    return target


def get_subscriptions() -> list[dict]:
    stored = load_settings().get("subscriptions")
    return list(stored) if isinstance(stored, list) else []


def save_subscription(url: str, *, name: str = "", meta: dict | None = None,
                      auto_update_hours: int | None = None) -> dict:
    settings = load_settings()
    subs = list(settings.get("subscriptions") or [])
    now = int(time.time())
    entry = next((s for s in subs if s.get("url") == url), None)
    default_hours = int((meta or {}).get("update_interval") or auto_update_hours or 24)
    if entry is None:
        entry = {"url": url, "name": name or url, "auto_update_hours": default_hours}
        subs.append(entry)
    else:
        if name:
            entry["name"] = name
        if auto_update_hours is not None:
            entry["auto_update_hours"] = int(auto_update_hours)
        elif meta and meta.get("update_interval"):
            entry["auto_update_hours"] = int(meta["update_interval"])
    entry["updated_at"] = now
    if meta:
        for k in ("upload", "download", "total", "expire", "title", "support_url", "announce_url", "web_url", "update_interval_minutes", "fallback_urls"):
            if k in meta and meta[k] is not None:
                entry[k] = meta[k]
        if meta.get("title") and not name:
            entry["name"] = str(meta["title"])
    settings["subscriptions"] = subs
    save_settings(settings)
    return entry


def remove_subscription(url: str, *, delete_servers: bool = False) -> None:
    settings = load_settings()
    subs = [s for s in (settings.get("subscriptions") or []) if s.get("url") != url]
    settings["subscriptions"] = subs
    save_settings(settings)
    if delete_servers:
        data = load_servers()
        removed_servers = [
            s for s in data["servers"]
            if (s.get("profile_options") or {}).get("subscription_url") == url
            or s.get("auto_select_group") == url
        ]
        removed_ids = {s.get("id") for s in removed_servers}
        data["servers"] = [
            s for s in data["servers"]
            if s.get("id") not in removed_ids
        ]
        for s in removed_servers:
            if native_protocol(s):
                try:
                    native_path(s).unlink(missing_ok=True)
                except Exception:
                    pass
        for s in data["servers"]:
            if s.get("backup_id") in removed_ids:
                s["backup_id"] = ""
        if data.get("active") in removed_ids:
            data["active"] = data["servers"][0]["id"] if data["servers"] else ""
        save_servers(data)


def get_custom_groups() -> list[dict]:
    stored = load_settings().get("custom_groups")
    return list(stored) if isinstance(stored, list) else []


def save_custom_group(
    group_id: str | None,
    name: str,
    *,
    auto_select: bool = True,
    member_ids: list[str] | None = None,
) -> dict:
    """Create or update a user-defined VPN group with optional Auto-Select (urltest) node."""
    clean_name = str(name or "").strip()[:48]
    if not clean_name:
        raise ValueError("Укажи название группы")
    gid = str(group_id or "").strip()
    if not gid or not gid.startswith("group:"):
        gid = f"group:{uuid.uuid4().hex[:10]}"
    members_set = {str(m).strip() for m in (member_ids or []) if str(m).strip()}

    settings = load_settings()
    groups = [g for g in (settings.get("custom_groups") or []) if isinstance(g, dict)]
    existing = next((g for g in groups if g.get("id") == gid), None)
    entry = {
        "id": gid,
        "name": clean_name,
        "auto_select": bool(auto_select),
        "updated_at": int(time.time()),
    }
    if existing is not None:
        existing.update(entry)
    else:
        groups.append(entry)
    settings["custom_groups"] = groups
    save_settings(settings)

    data = load_servers()
    prev_auto = next((s for s in data["servers"] if s.get("auto_select_group") == gid), None)
    actual_members: list[dict] = []
    for s in data["servers"]:
        if is_auto_select(s):
            continue
        sid = str(s.get("id") or "")
        opts = dict(s.get("profile_options") or {})
        cur_sub = str(opts.get("subscription_url") or "")
        if sid in members_set and not cur_sub.startswith("https://"):
            opts["subscription_url"] = gid
            opts["group"] = clean_name
            s["profile_options"] = opts
            actual_members.append(s)
        elif cur_sub == gid and sid not in members_set:
            opts.pop("subscription_url", None)
            opts.pop("group", None)
            if opts:
                s["profile_options"] = opts
            else:
                s.pop("profile_options", None)

    # Maintain Auto-Select (urltest) node if enabled and >=2 sing-box members
    sb_members = [m for m in actual_members if not native_protocol(m)]
    data["servers"] = [s for s in data["servers"] if s.get("auto_select_group") != gid]
    if auto_select and len(actual_members) >= 2:
        auto_node: dict = {
            "id": prev_auto["id"] if prev_auto and prev_auto.get("id") else new_server_id(),
            "name": "Авто выбор",
            "host": "auto",
            "auto_select_group": gid,
            "enabled": bool(prev_auto.get("enabled", False)) if prev_auto else False,
            "vpn_mode": str(prev_auto.get("vpn_mode") or "all") if prev_auto else "all",
            "vpn_rules": list(prev_auto.get("vpn_rules") or []) if prev_auto else [],
            "kill_switch": bool(prev_auto.get("kill_switch", False)) if prev_auto else False,
            "kill_switch_scope": _normalize_ks_scope(prev_auto.get("kill_switch_scope") if prev_auto else "vpn_rules"),
            "kill_switch_rules": list(prev_auto.get("kill_switch_rules") or []) if prev_auto else [],
            "kill_switch_strict_when_off": bool(prev_auto.get("kill_switch_strict_when_off", False)) if prev_auto else False,
            "profile_options": {"subscription_url": gid, "group": clean_name},
        }
        data["servers"].append(auto_node)

    save_servers(data)
    return entry


def delete_custom_group(group_id: str, *, delete_members: bool = False) -> None:
    """Remove a custom group; either keep member VPNs standalone or delete them too."""
    gid = str(group_id or "").strip()
    settings = load_settings()
    settings["custom_groups"] = [
        g for g in (settings.get("custom_groups") or [])
        if isinstance(g, dict) and g.get("id") != gid
    ]
    save_settings(settings)

    data = load_servers()
    removed_ids: set[str] = set()
    kept: list[dict] = []
    for s in data["servers"]:
        sid = str(s.get("id") or "")
        if s.get("auto_select_group") == gid:
            removed_ids.add(sid)
            continue
        opts = dict(s.get("profile_options") or {})
        if opts.get("subscription_url") == gid:
            if delete_members:
                removed_ids.add(sid)
                continue
            opts.pop("subscription_url", None)
            opts.pop("group", None)
            if opts:
                s["profile_options"] = opts
            else:
                s.pop("profile_options", None)
        kept.append(s)

    if removed_ids:
        for s in kept:
            if s.get("backup_id") in removed_ids:
                s["backup_id"] = ""
    data["servers"] = kept
    if data.get("active") in removed_ids:
        data["active"] = kept[0]["id"] if kept else ""
    save_servers(data)


KILL_SWITCH_SCOPES = ("all", "vpn_rules", "only")


def _normalize_ks_scope(value: str | None) -> str:
    s = str(value or "").strip().lower()
    return s if s in KILL_SWITCH_SCOPES else "vpn_rules"


def _carry_vpn_user_fields(dst: dict, prev: dict | None) -> None:
    if not prev:
        return
    for k in (
        "id", "enabled", "backup_id", "vpn_mode", "vpn_rules",
        "kill_switch", "kill_switch_scope", "kill_switch_rules", "kill_switch_strict_when_off",
    ):
        if k in prev:
            dst[k] = prev[k]


def refresh_subscription(
    url: str,
    *,
    default_mode: str = "all",
    default_rules: list[str] | None = None,
    default_ks: bool = False,
    default_ks_scope: str = "vpn_rules",
    default_ks_rules: list[str] | None = None,
    default_ks_strict: bool = False,
    enable_auto_if_none: bool = False,
) -> tuple[int, dict]:
    """Re-fetch a subscription URL, keep user routing/KS settings, persist native configs, and maintain Auto-Select node."""
    import obhod_profiles as profiles
    existing_sub = next((s for s in get_subscriptions() if s.get("url") == url), None)
    saved_fallbacks = existing_sub.get("fallback_urls") if isinstance(existing_sub, dict) else None
    if isinstance(saved_fallbacks, list) and saved_fallbacks:
        fetched, meta = profiles.fetch_subscription(url, fallback_urls=saved_fallbacks)
    else:
        fetched, meta = profiles.fetch_subscription(url)
    bundle_defaults = meta.get("defaults") if isinstance(meta.get("defaults"), dict) else {}
    eff_default_mode = str(bundle_defaults.get("vpn_mode") or default_mode)
    eff_default_rules = list(bundle_defaults.get("vpn_rules")) if "vpn_rules" in bundle_defaults else list(default_rules or [])
    allow_auto_select = bool(bundle_defaults.get("auto_select", True))

    sub_name = str(meta.get("title") or "").strip()
    entry = save_subscription(url, name=sub_name, meta=meta)
    group_label = str(entry.get("name") or sub_name or url)
    data = load_servers()
    prev_group = [
        s for s in data["servers"]
        if (s.get("profile_options") or {}).get("subscription_url") == url
        or s.get("auto_select_group") == url
    ]
    prev_auto = next((s for s in prev_group if is_auto_select(s)), None)
    prev_by_bundle_key: dict[str, dict] = {}
    prev_by_key: dict[tuple[str, str], dict] = {}
    prev_by_name: dict[str, dict] = {}
    for s in prev_group:
        if is_auto_select(s):
            continue
        bk = str((s.get("profile_options") or {}).get("bundle_key") or "").strip()
        if bk:
            prev_by_bundle_key[bk] = s
        prev_by_key[(str(s.get("name") or ""), str(s.get("host") or ""))] = s
        prev_by_name[str(s.get("name") or "")] = s

    kept = [
        s for s in data["servers"]
        if (s.get("profile_options") or {}).get("subscription_url") != url
        and s.get("auto_select_group") != url
    ]
    any_enabled_before = any(s.get("enabled") for s in data["servers"])

    new_group: list[dict] = []
    if allow_auto_select and len(fetched) >= 2:
        auto_rec: dict = {
            "id": new_server_id(),
            "name": "Авто выбор",
            "host": "auto",
            "added": time.strftime("%Y-%m-%d"),
            "auto_select_group": url,
            "profile_options": {"subscription_url": url, "group": group_label},
            "vpn_mode": eff_default_mode,
            "vpn_rules": list(eff_default_rules),
            "kill_switch": bool(default_ks),
            "kill_switch_scope": _normalize_ks_scope(default_ks_scope),
            "kill_switch_rules": list(default_ks_rules or []),
            "kill_switch_strict_when_off": bool(default_ks_strict),
        }
        _carry_vpn_user_fields(auto_rec, prev_auto)
        if enable_auto_if_none and not any_enabled_before and not prev_auto:
            auto_rec["enabled"] = True
        new_group.append(auto_rec)

    kept_native_paths: set[Path] = set()
    for idx, srv in enumerate(fetched):
        opts = dict(srv.get("profile_options") or {})
        opts["subscription_url"] = url
        opts["group"] = group_label
        srv["profile_options"] = opts
        bk = str(opts.get("bundle_key") or "").strip()
        prev = (
            (prev_by_bundle_key.get(bk) if bk else None)
            or prev_by_key.get((str(srv.get("name") or ""), str(srv.get("host") or "")))
            or prev_by_name.get(str(srv.get("name") or ""))
        )

        native_proto = srv.pop("_native_protocol", None)
        native_cfg = srv.pop("_native_config", None)
        if native_proto == "amneziawg" and isinstance(native_cfg, str):
            srv["awg_id"] = (prev.get("awg_id") if prev and prev.get("awg_id") else None) or secrets.token_hex(16)
            save_native_config(srv, native_cfg)
            kept_native_paths.add(native_path(srv))
        elif native_proto == "openvpn" and isinstance(native_cfg, str):
            srv["ovpn_id"] = (prev.get("ovpn_id") if prev and prev.get("ovpn_id") else None) or secrets.token_hex(16)
            save_native_config(srv, native_cfg)
            kept_native_paths.add(native_path(srv))

        if prev:
            _carry_vpn_user_fields(srv, prev)
        else:
            srv["vpn_mode"] = eff_default_mode
            srv["vpn_rules"] = list(eff_default_rules)
            srv["kill_switch"] = bool(default_ks)
            srv["kill_switch_scope"] = _normalize_ks_scope(default_ks_scope)
            srv["kill_switch_rules"] = list(default_ks_rules or [])
            srv["kill_switch_strict_when_off"] = bool(default_ks_strict)
            if enable_auto_if_none and len(fetched) == 1 and idx == 0 and not any_enabled_before:
                srv["enabled"] = True
        new_group.append(srv)

    # Smart hot-reload: if a previously enabled server in this subscription was removed,
    # automatically enable the group's Auto-Select node (or highest-priority remaining server).
    prev_group_was_enabled = any(s.get("enabled") for s in prev_group)
    new_group_has_enabled = any(s.get("enabled") for s in new_group)
    if prev_group_was_enabled and not new_group_has_enabled and new_group:
        new_group[0]["enabled"] = True

    for old_srv in prev_group:
        if native_protocol(old_srv):
            try:
                old_p = native_path(old_srv)
                if old_p not in kept_native_paths:
                    old_p.unlink(missing_ok=True)
            except Exception:
                pass

    kept.extend(new_group)
    data["servers"] = kept
    if data.get("active") not in {s.get("id") for s in kept} and kept:
        data["active"] = kept[0]["id"]
    save_servers(data)
    return len(fetched), entry


def apply_bootstrap_if_present() -> dict | None:
    """Apply optional one-time office bootstrap.json (theme + subscription_url) on first run."""
    settings = load_settings()
    if settings.get("bootstrap_applied"):
        return None
    candidates = [plat.app_dir() / "bootstrap.json"]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(sys.executable).resolve().parent / "bootstrap.json")
    src = next((p for p in candidates if p.is_file()), None)
    if src is None:
        return None
    try:
        doc = json.loads(src.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    if not isinstance(doc, dict):
        return None

    applied: dict = {}
    theme = str(doc.get("theme") or "").strip().lower()
    if theme == "graphite":
        theme = "classic"
    if theme in ("dark", "light", "classic"):
        opts = get_options()
        opts["theme"] = theme
        save_lists_and_options(get_lists(), opts)
        applied["theme"] = theme

    sub_url = str(doc.get("subscription_url") or "").strip()
    if sub_url.startswith("https://"):
        try:
            count, _ = refresh_subscription(sub_url, enable_auto_if_none=True)
            applied["subscription_url"] = sub_url
            applied["servers"] = count
        except Exception:
            # Save the subscription URL even if offline on first launch so auto-refresh picks it up later.
            save_subscription(sub_url, name=str(doc.get("subscription_name") or "").strip())
            applied["subscription_url"] = sub_url
            applied["deferred"] = True

    settings = load_settings()
    settings["bootstrap_applied"] = True
    save_settings(settings)
    return applied


def parse_deep_link(uri: str) -> dict | None:
    """Parse obhod://subscribe?url=https://...&theme=classic&connect=1 deep-links."""
    from urllib.parse import parse_qs, urlsplit
    raw = str(uri or "").strip()
    if not raw.lower().startswith("obhod://"):
        return None
    parts = urlsplit(raw)
    action = (parts.netloc or parts.path.lstrip("/")).lower()
    if action not in ("subscribe", "sub", "add", "import"):
        return None
    qs = parse_qs(parts.query, keep_blank_values=False)
    url = str((qs.get("url") or [""])[0]).strip()
    if not url.startswith("https://"):
        return None
    theme = str((qs.get("theme") or [""])[0]).strip().lower()
    if theme == "graphite":
        theme = "classic"
    if theme not in ("dark", "light", "classic"):
        theme = ""
    connect = str((qs.get("connect") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
    name = str((qs.get("name") or [""])[0]).strip()[:64]
    return {"action": "subscribe", "url": url, "theme": theme, "connect": connect, "name": name}


def _pending_deeplink_path() -> Path:
    return plat.app_dir() / "pending_deeplink.json"


def queue_deep_link(uri: str) -> bool:
    """Validate and queue an obhod:// deep-link for the running (or starting) OBHOD instance."""
    parsed = parse_deep_link(uri)
    if not parsed:
        return False
    p = _pending_deeplink_path()
    try:
        existing = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
        if not isinstance(existing, list):
            existing = []
    except Exception:
        existing = []
    existing.append(parsed)
    _write_json(p, existing[-10:])
    return True


def consume_pending_deep_links() -> list[dict]:
    """Read and clear queued obhod:// deep-links."""
    p = _pending_deeplink_path()
    if not p.is_file():
        return []
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        p.unlink(missing_ok=True)
        return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    except Exception:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
        return []


def active_server() -> dict:
    data = load_servers()
    for server in data["servers"]:
        if server.get("id") == data.get("active"):
            return server
    raise RuntimeError("Нет ни одного сервера. Добавьте VM в окне «Серверы».")


def active_server_or_none() -> dict | None:
    try:
        return active_server()
    except Exception:
        return None


def set_active_server(server_id: str) -> None:
    data = load_servers()
    if not any(s.get("id") == server_id for s in data["servers"]):
        raise KeyError(server_id)
    data["active"] = server_id
    save_servers(data)


def add_server(server: dict, make_active: bool = False) -> dict:
    server = validate_server(dict(server))
    data = load_servers()
    server.setdefault("id", new_server_id())
    if any(s.get("id") == server["id"] for s in data["servers"]):
        server["id"] = new_server_id()
    names = {s.get("name") for s in data["servers"]}
    base, n = server["name"], 2
    while server["name"] in names:
        server["name"] = f"{base} ({n})"
        n += 1
    data["servers"].append(server)
    if make_active or not data.get("active"):
        data["active"] = server["id"]
    save_servers(data)
    return server


def update_server(server_id: str, **fields) -> None:
    data = load_servers()
    for server in data["servers"]:
        if server.get("id") == server_id:
            server.update(fields)
            validate_server(server)
    save_servers(data)


def remove_server(server_id: str) -> None:
    data = load_servers()
    removed = next((s for s in data["servers"] if s.get("id") == server_id), None)
    data["servers"] = [s for s in data["servers"] if s.get("id") != server_id]
    if data.get("active") == server_id:
        data["active"] = data["servers"][0]["id"] if data["servers"] else ""
    save_servers(data)
    if removed and native_protocol(removed):
        native_path(removed).unlink(missing_ok=True)


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


_DNS_CACHE: dict[str, tuple[str, float]] = {}
_DNS_CACHE_TTL = 600.0
_DNS_CACHE_LOCK = threading.Lock()


def server_ip(server: dict) -> str:
    host = str(server.get("host") or "").strip()
    if _is_ip(host):
        return host
    now = time.monotonic()
    with _DNS_CACHE_LOCK:
        cached = _DNS_CACHE.get(host)
        if cached and now - cached[1] < _DNS_CACHE_TTL:
            return cached[0]
    ip = socket.gethostbyname(host)
    with _DNS_CACHE_LOCK:
        _DNS_CACHE[host] = (ip, now)
    return ip


def _resolve_servers_ips(servers: list[dict]) -> dict[str, str]:
    """Resolve hostnames for a batch of servers in parallel (using TTL DNS cache)."""
    result: dict[str, str] = {}
    to_resolve: list[str] = []
    now = time.monotonic()
    for srv in servers:
        host = str(srv.get("host") or "").strip()
        if not host or host == "auto":
            continue
        if _is_ip(host):
            result[host] = host
            continue
        with _DNS_CACHE_LOCK:
            cached = _DNS_CACHE.get(host)
            if cached and now - cached[1] < _DNS_CACHE_TTL:
                result[host] = cached[0]
                continue
        if host not in to_resolve:
            to_resolve.append(host)
    if not to_resolve:
        return result

    from concurrent.futures import ThreadPoolExecutor

    def _lookup(h: str) -> tuple[str, str | None]:
        try:
            ip = socket.gethostbyname(h)
            with _DNS_CACHE_LOCK:
                _DNS_CACHE[h] = (ip, time.monotonic())
            return h, ip
        except Exception:
            return h, None

    with ThreadPoolExecutor(max_workers=min(12, len(to_resolve))) as pool:
        for h, ip in pool.map(_lookup, to_resolve):
            if ip:
                result[h] = ip
    return result


def is_obhod_vps(server: dict | None) -> bool:
    """True for native OBHOD VPS profiles (Hysteria2 / Shadowsocks)."""
    if not isinstance(server, dict):
        return False
    if native_protocol(server) or is_auto_select(server) or "outbound" in server:
        return False
    return bool(server.get("hy2") or server.get("ss"))


def server_hosts(server: dict) -> list[str]:
    """Return deduplicated list of all hosts/IPs configured for a server."""
    result: list[str] = []
    primary = str(server.get("host") or "").strip()
    if primary:
        result.append(primary)
    raw_hosts = server.get("hosts")
    if isinstance(raw_hosts, list):
        for item in raw_hosts:
            h = str(item or "").strip()
            if h and h not in result and (_is_ip(h) or _DOMAIN_RE.match(_idna(h.lower()))):
                result.append(h)
    return result


def server_sync_token(server: dict) -> str:
    """Derive the shared auth token for the VPS obhod-ipsync API from server credentials."""
    ss = server.get("ss") or {}
    hy2 = server.get("hy2") or {}
    secret = str(ss.get("password") or hy2.get("password") or "")
    return hashlib.sha256(f"obhod-sync:{secret}".encode("utf-8")).hexdigest()[:32]


def merge_server_hosts(server_id: str, new_ips: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Merge discovered IPs into server['hosts']. Returns (hosts, added, removed)."""
    cleaned: list[str] = []
    for raw in new_ips:
        h = str(raw or "").strip()
        if h and _is_ip(h) and h not in cleaned:
            cleaned.append(h)
    if not cleaned:
        return [], [], []
    data = load_servers()
    target = next((s for s in data["servers"] if s.get("id") == server_id), None)
    if target is None:
        return cleaned, [], []
    old_hosts = server_hosts(target)
    old_set = set(old_hosts)
    new_set = set(cleaned)
    added = [ip for ip in cleaned if ip not in old_set]
    removed = [ip for ip in old_hosts if ip not in new_set]
    primary = str(target.get("host") or "").strip()
    ordered = [primary] + [ip for ip in cleaned if ip != primary] if primary in new_set else list(cleaned)
    if ordered != old_hosts or target.get("hosts") != ordered or target.get("host") != ordered[0]:
        target["host"] = ordered[0]
        target["hosts"] = ordered
        save_servers(data)
    return ordered, added, removed


def sync_server_ips(server: dict, timeout: float = 3.5) -> tuple[bool, list[str], list[str], list[str]]:
    """Query the VPS internal IP-sync API through the active tunnel and merge any new IPs."""
    if not is_obhod_vps(server):
        return False, [], [], []
    token = server_sync_token(server)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        f"http://{SYNC_VIP}:{SYNC_PORT}/api/ips",
        headers={"X-Obhod-Token": token, "User-Agent": NEUTRAL_USER_AGENT},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False, [], [], []
            payload = json.loads(resp.read(16384).decode("utf-8", "replace"))
    except Exception:
        return False, [], [], []
    if not isinstance(payload, dict) or not payload.get("ok"):
        return False, [], [], []
    raw_ips = payload.get("ips")
    if not isinstance(raw_ips, list) or not raw_ips:
        return False, [], [], []
    hosts, added, removed = merge_server_hosts(str(server.get("id") or ""), raw_ips)
    return True, hosts, added, removed


def probe_server_hosts(server: dict, timeout: float = 1.8) -> list[tuple[str, int | None]]:
    """Concurrently TCP-probe all hosts of an OBHOD VPS server; fastest reachable first."""
    hosts = server_hosts(server)
    if not hosts:
        return []
    import obhod_net as net
    from concurrent.futures import ThreadPoolExecutor

    ss = server.get("ss") or {}
    hy2 = server.get("hy2") or {}
    port = int(ss.get("port") or hy2.get("port") or 8388)
    timeout_ms = max(250, int(round(timeout * 1000)))

    def _probe(h: str) -> tuple[str, int | None]:
        return h, net.tcp_ping(h, port, timeout_ms=timeout_ms, bypass_tun=True)

    with ThreadPoolExecutor(max_workers=min(8, len(hosts))) as pool:
        results = list(pool.map(_probe, hosts))
    results.sort(key=lambda item: (item[1] is None, item[1] if item[1] is not None else 999999))
    return results


def switch_server_host(
    server_id: str,
    *,
    exclude_host: str = "",
    timeout: float = 1.8,
) -> tuple[str | None, int | None]:
    """Probe all IPs of server_id and switch server['host'] to the fastest live alternative."""
    data = load_servers()
    target = next((s for s in data["servers"] if s.get("id") == server_id), None)
    if target is None or not is_obhod_vps(target):
        return None, None
    hosts = server_hosts(target)
    if len(hosts) < 2:
        return None, None
    probed = probe_server_hosts(target, timeout=timeout)
    chosen: tuple[str, int] | None = None
    for h, rtt in probed:
        if rtt is not None and h != exclude_host:
            chosen = (h, rtt)
            break
    if chosen is None:
        for h, rtt in probed:
            if rtt is not None:
                chosen = (h, rtt)
                break
    if chosen is None:
        return None, None
    new_host, new_rtt = chosen
    ordered = [new_host] + [h for h in hosts if h != new_host]
    target["host"] = new_host
    target["hosts"] = ordered
    save_servers(data)
    return new_host, new_rtt


def server_label(server: dict | None) -> str:
    if protocol := native_protocol(server):
        return f"{protocol} · настройки из файла"
    if not server:
        return "нет сервера"
    if server.get("outbound"):
        protocol = PROFILE_PROTOCOL_LABELS.get(server["outbound"].get("type"), "VPN")
        return f"{server['name']}  ·  {protocol}  ·  {server['host']}"
    return f"{server['name']}  ·  {server['host']}"


def probe_server(server: dict, timeout: float = 5) -> tuple[bool, str]:
    """TCP probe of the Shadowsocks port (the one transport a plain socket can test)."""
    ss = server.get("ss")
    if not ss:
        return True, "SS не настроен · проверка TCP пропущена"
    started = time.monotonic()
    try:
        with socket.create_connection((server["host"], int(ss["port"])), timeout=timeout):
            pass
    except Exception as exc:
        return False, f"TCP {ss['port']} недоступен: {exc}"
    return True, f"TCP {ss['port']} отвечает · {int((time.monotonic() - started) * 1000)} мс"


# ─── share links ──────────────────────────────────────────────


def export_link(server: dict) -> str:
    """Compact obhod:// link (fits a small QR); the certificate is left out."""
    payload = {"v": 1, "n": server["name"], "h": server["host"]}
    hosts = server_hosts(server)
    if len(hosts) > 1:
        payload["hl"] = hosts
    hy2 = server.get("hy2")
    if hy2:
        payload.update(hp=hy2["port"], hw=hy2["password"], ho=hy2.get("obfs", ""), hs=hy2.get("sni", "obhod.fast"))
    ss = server.get("ss")
    if ss:
        payload.update(sp=ss["port"], sw=ss["password"], sm=ss.get("method", "aes-256-gcm"))
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return LINK_SCHEME + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def import_link(text: str) -> dict:
    text = text.strip()
    if not text.startswith(LINK_SCHEME):
        raise ValueError("Ожидается ссылка вида obhod://add?d=…")
    blob = text[len(LINK_SCHEME):].split("&", 1)[0]
    blob += "=" * (-len(blob) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(blob.encode("ascii")).decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Ссылка повреждена: {exc}")
    if payload.get("v") != 1:
        raise ValueError("Неподдерживаемая версия ссылки")
    server = {"id": new_server_id(), "name": payload.get("n") or payload.get("h"), "host": payload.get("h"),
              "added": time.strftime("%Y-%m-%d")}
    if isinstance(payload.get("hl"), list):
        hosts = [str(x).strip() for x in payload["hl"] if str(x).strip()]
        if len(hosts) > 1:
            server["hosts"] = hosts
    if payload.get("hw"):
        server["hy2"] = {"port": int(payload.get("hp") or 2080), "password": payload["hw"],
                         "obfs": payload.get("ho") or "", "sni": payload.get("hs") or "obhod.fast", "cert": ""}
    if payload.get("sw"):
        server["ss"] = {"port": int(payload.get("sp") or 8388), "password": payload["sw"],
                        "method": payload.get("sm") or "aes-256-gcm"}
    return validate_server(server)


def import_file(path: Path) -> dict:
    """Accept either an OBHOD link in a text file or a sing-box client config."""
    text = Path(path).read_text(encoding="utf-8").strip()
    if text.startswith(LINK_SCHEME):
        return import_link(text)
    data = json.loads(text)
    if isinstance(data, dict) and "host" in data and ("hy2" in data or "ss" in data):
        return validate_server(dict(data, id=new_server_id()))
    return server_from_outbounds(data.get("outbounds") or [], Path(path).stem)


# ─── sing-box config ──────────────────────────────────────────


def build_outbounds(server: dict, transport: str) -> tuple[list[dict], str]:
    """Return (outbounds, final tag)."""
    if "outbound" in server:
        outbound = copy.deepcopy(_validate_profile_outbound(server["outbound"], server["host"]))
        outbound["tag"] = _PROFILE_TAG
        # Classic TCP Reality nodes use single-segment classical key_share so DPI/TSPU
        # does not drop 2-segment post-quantum ClientHello; XHTTP keeps default hybrid.
        tls_cfg = outbound.get("tls")
        if (
            isinstance(tls_cfg, dict)
            and isinstance(tls_cfg.get("reality"), dict)
            and tls_cfg["reality"].get("enabled") is True
            and not outbound.get("transport")
            and not tls_cfg["reality"].get("key_share")
        ):
            tls_cfg["reality"]["key_share"] = "classical"
        if not _is_ip(outbound["server"]):
            # Bootstrap the proxy endpoint without going through its own DoH detour.
            outbound["domain_resolver"] = "dns-local"
        return [outbound, {"type": "direct", "tag": "direct"}], _PROFILE_TAG
    outbounds: list[dict] = []
    hy2 = server.get("hy2")
    ss = server.get("ss")
    if transport == "hy2" and not hy2:
        transport = "ss"
    if transport == "ss" and not ss:
        transport = "hy2"
    hosts = server_hosts(server) or [server["host"]]
    # On multi-IP OBHOD VPS servers, keep Hysteria2 (QUIC/UDP + Salamander obfs)
    # in the auto urltest pool so TSPU-throttled Shadowsocks TCP cannot hijack traffic.
    include_ss = bool(ss) and (transport == "ss" or (transport == "auto" and (not hy2 or len(hosts) == 1)))
    for h_idx, host in enumerate(hosts):
        suffix = "" if h_idx == 0 else f"-{h_idx}"
        if hy2 and transport in ("auto", "hy2"):
            tls: dict = {"enabled": True, "server_name": hy2.get("sni") or "obhod.fast", "alpn": ["h3"]}
            cert_pem = str(hy2.get("cert") or "").strip()
            if cert_pem:
                tls["certificate"] = cert_pem
                tls["insecure"] = False
            else:
                tls["insecure"] = True
            item = {
                "type": "hysteria2", "tag": f"hy2{suffix}", "server": host, "server_port": int(hy2["port"]),
                "password": hy2["password"], "up_mbps": 500, "down_mbps": 500, "tls": tls,
            }
            if hy2.get("obfs"):
                item["obfs"] = {"type": "salamander", "password": hy2["obfs"]}
            outbounds.append(item)
        if include_ss:
            outbounds.append({
                "type": "shadowsocks", "tag": f"ss{suffix}", "server": host, "server_port": int(ss["port"]),
                "method": ss.get("method") or "aes-256-gcm", "password": ss["password"],
                "udp_over_tcp": {"enabled": True},
            })
    tags = [o["tag"] for o in outbounds]
    if len(tags) > 1:
        outbounds.append({
            "type": "urltest", "tag": "auto", "outbounds": tags,
            "url": "https://1.1.1.1/cdn-cgi/trace",
            "interval": "2m" if len(hosts) > 1 else "3m",
            "tolerance": 50 if len(hosts) > 1 else 80,
            "idle_timeout": "5m", "interrupt_exist_connections": False,
        })
        final = "auto"
    else:
        final = tags[0]
    outbounds.append({"type": "direct", "tag": "direct"})
    return outbounds, final


def parse_mixed_addresses(text: str, label: str = "Адреса") -> tuple[list[str], list[str]]:
    """Parse a textbox containing domains, IPs, or CIDRs into (domains, cidrs)."""
    domains: list[str] = []
    cidrs: list[str] = []
    errors: list[str] = []
    for raw in re.split(r"[\n,;]+", text):
        raw = raw.split("#", 1)[0].strip()
        if not raw:
            continue
        try:
            net = str(ipaddress.ip_network(raw, strict=False))
            if net not in cidrs:
                cidrs.append(net)
            continue
        except ValueError:
            pass
        dom = normalize_domain(raw)
        if _DOMAIN_RE.match(dom):
            if dom not in domains:
                domains.append(dom)
        else:
            errors.append(raw)
    if errors:
        raise ValueError(f"{label}: не распознано — " + ", ".join(errors[:6]))
    return domains, cidrs


def _subtract_cidrs(excludes: list[str], includes: list[str]) -> list[str]:
    """Remove any IPv4/IPv6 CIDR from route_exclude that overlaps a VPN+ included subnet."""
    if not includes:
        return list(excludes)
    inc_nets = []
    for item in includes:
        try:
            inc_nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            pass
    if not inc_nets:
        return list(excludes)
    result: list[str] = []
    for item in excludes:
        try:
            net = ipaddress.ip_network(item, strict=False)
        except ValueError:
            result.append(item)
            continue
        parts = [net]
        for inc in inc_nets:
            if inc.version != net.version:
                continue
            next_parts = []
            for p in parts:
                if p.overlaps(inc):
                    if inc.subnet_of(p):
                        next_parts.extend(p.address_exclude(inc))
                else:
                    next_parts.append(p)
            parts = next_parts
        for p in ipaddress.collapse_addresses(parts):
            result.append(str(p))
    return result


def _split_wireguard_endpoints(outbounds: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separate sing-box 1.13+ WireGuard endpoints from outbounds."""
    remaining: list[dict] = []
    endpoints: list[dict] = []
    for ob in outbounds:
        if ob.get("type") != "wireguard":
            remaining.append(ob)
            continue
        local_addrs = list(ob["local_address"])
        has_ipv6 = any(":" in str(a) for a in local_addrs)
        peer: dict = {
            "address": ob["server"],
            "port": int(ob["server_port"]),
            "public_key": ob["peer_public_key"],
            "allowed_ips": ["0.0.0.0/0", "::/0"] if has_ipv6 else ["0.0.0.0/0"],
        }
        if "pre_shared_key" in ob:
            peer["pre_shared_key"] = ob["pre_shared_key"]
        if "reserved" in ob:
            peer["reserved"] = list(ob["reserved"])
        ep: dict = {
            "type": "wireguard",
            "tag": ob["tag"],
            "address": local_addrs,
            "private_key": ob["private_key"],
            "peers": [peer],
        }
        if "mtu" in ob:
            ep["mtu"] = int(ob["mtu"])
        if "domain_resolver" in ob:
            ep["domain_resolver"] = ob["domain_resolver"]
        endpoints.append(ep)
    return remaining, endpoints


def build_config(mode: str = "vpn_minus", server: dict | None = None, target: str = "desktop") -> dict:
    """target: 'desktop' (Windows/Linux) or 'android'. Modes: vpn, vpn_minus, vpn_plus."""
    raw_mode = str(mode or "")
    privacy = raw_mode == "privacy"
    mode = normalize_mode(raw_mode)
    server = server or active_server()
    if native_protocol(server):
        raise ValueError("Этот профиль запускается отдельно от sing-box")
    lists = get_lists()
    options = get_options()
    prof_opts = server.get("profile_options") or {}
    if prof_opts.get("doh_server"):
        options["doh_server"] = str(prof_opts["doh_server"])
    if prof_opts.get("mtu"):
        try:
            options["mtu"] = int(prof_opts["mtu"])
        except (TypeError, ValueError):
            pass
    standard = "outbound" in server
    if standard:
        validate_server(server)
    host_ip = server_ip(server)
    host_cidr = f"{host_ip}/{128 if standard and ipaddress.ip_address(host_ip).version == 6 else 32}"
    android = target == "android"
    outbounds, final = build_outbounds(server, options["transport"])
    if prof_opts.get("sni"):
        custom_sni = _idna(str(prof_opts["sni"]).strip())
        for ob in outbounds:
            if isinstance(ob.get("tls"), dict):
                ob["tls"]["server_name"] = custom_sni

    # Multi-server auto-switching inside sing-box (urltest / failover) when enabled.
    selection = options.get("server_selection", "manual")
    extra_direct_cidrs: list[str] = [host_cidr]
    for extra_h in server_hosts(server):
        if _is_ip(extra_h):
            extra_c = f"{extra_h}/{128 if ipaddress.ip_address(extra_h).version == 6 else 32}"
            if extra_c not in extra_direct_cidrs:
                extra_direct_cidrs.append(extra_c)
    if selection in ("auto_fastest", "failover") and not android:
        all_sb = [s for s in list_servers() if not native_protocol(s)]
        if len(all_sb) > 1:
            if selection == "failover":
                all_sb.sort(key=lambda s: int((s.get("profile_options") or {}).get("priority", 100)))
            group_outbounds: list[dict] = []
            group_tags: list[str] = []
            for idx, candidate in enumerate(all_sb):
                try:
                    c_obs, c_final = build_outbounds(candidate, options["transport"])
                except Exception:
                    continue
                prefix = f"srv{idx}-"
                tag_map = {}
                for ob in c_obs:
                    if ob.get("tag") == "direct":
                        continue
                    old_tag = ob["tag"]
                    new_tag = prefix + old_tag
                    tag_map[old_tag] = new_tag
                    ob_copy = copy.deepcopy(ob)
                    ob_copy["tag"] = new_tag
                    if "outbounds" in ob_copy:
                        ob_copy["outbounds"] = [tag_map.get(t, t) for t in ob_copy["outbounds"]]
                    group_outbounds.append(ob_copy)
                if c_final in tag_map:
                    group_tags.append(tag_map[c_final])
                try:
                    c_ip = server_ip(candidate)
                    c_cidr = f"{c_ip}/{128 if ipaddress.ip_address(c_ip).version == 6 else 32}"
                    if c_cidr not in extra_direct_cidrs:
                        extra_direct_cidrs.append(c_cidr)
                except Exception:
                    pass
            if len(group_tags) > 1:
                group_outbounds.append({
                    "type": "urltest",
                    "tag": "obhod-auto",
                    "outbounds": group_tags,
                    "url": "https://1.1.1.1/cdn-cgi/trace",
                    "interval": "2m" if selection == "auto_fastest" else "1m",
                    "tolerance": 50 if selection == "auto_fastest" else 500,
                    "idle_timeout": "5m",
                    "interrupt_exist_connections": False,
                })
                group_outbounds.append({"type": "direct", "tag": "direct"})
                outbounds = group_outbounds
                final = "obhod-auto"

    tags = {o["tag"] for o in outbounds}
    dns_detour = final if (standard or final == "obhod-auto") else ("auto" if "auto" in tags else ("hy2" if "hy2" in tags else "ss"))
    doh = {"type": "https", "tag": "doh", "server": options["doh_server"], "path": "/dns-query",
           "detour": dns_detour}
    if (standard or final == "obhod-auto") and not _is_ip(options["doh_server"]):
        doh["domain_resolver"] = "dns-local"

    proxy_domains = [_idna(d) for d in (lists.get("proxy_domains") or [])]
    direct_domains = [_idna(d) for d in (lists.get("always_direct_domains") or [])]

    route_rules: list[dict] = [
        {"port": 53, "action": "hijack-dns"},
        {"action": "sniff", "timeout": "300ms"},
        {"protocol": "dns", "action": "hijack-dns"},
        {"ip_cidr": extra_direct_cidrs, "outbound": "direct"},
    ]
    if is_obhod_vps(server) and not android:
        route_rules.append({"ip_cidr": [f"{SYNC_VIP}/32"], "outbound": final})
    dns_rules: list[dict] = []
    route_exclude = list(lists["route_exclude"])

    if mode == "vpn_plus":
        # VPN+ : everything goes direct EXCEPT chosen apps, domains, and IP/subnets.
        proxy_cidr = lists.get("proxy_cidr") or []
        if proxy_cidr:
            # Evaluated BEFORE ip_is_private so office subnets (192.168.x.x) go into VPN.
            route_rules.append({"ip_cidr": proxy_cidr, "outbound": final})
            route_exclude = _subtract_cidrs(route_exclude, proxy_cidr)
        route_rules.append({"ip_is_private": True, "outbound": "direct"})
        if not android and lists.get("proxy_apps"):
            route_rules.append({"process_name": lists["proxy_apps"], "outbound": final})
            dns_rules.append({"process_name": lists["proxy_apps"], "server": "doh"})
        if proxy_domains:
            route_rules.append({"domain_suffix": proxy_domains, "outbound": final})
            dns_rules.append({"domain_suffix": proxy_domains, "server": "doh"})
        route_final = "direct"
        dns_final = "dns-local"
    elif mode == "vpn":
        # VPN : all internet traffic through VPN; LAN stays local.
        route_rules.append({"ip_is_private": True, "outbound": "direct"})
        route_final = final
        dns_final = "doh"
    else:
        # VPN- : all internet traffic through VPN EXCEPT chosen direct apps/domains/subnets.
        route_rules.append({"ip_is_private": True, "outbound": "direct"})
        if not android and lists.get("direct_apps"):
            route_rules.append({"process_name": lists["direct_apps"], "outbound": "direct"})
            dns_rules.append({"process_name": lists["direct_apps"], "server": "dns-local"})
        if direct_domains:
            route_rules.append({"domain_suffix": direct_domains, "outbound": "direct"})
            dns_rules.append({"domain_suffix": direct_domains, "server": "dns-local"})
        if lists.get("always_direct_cidr"):
            route_rules.append({"ip_cidr": lists["always_direct_cidr"], "outbound": "direct"})
        route_final = final
        dns_final = "doh"

    if route_final != "direct":
        route_rules.append({"ip_version": 6, "action": "reject"})

    kill_switch = bool(options.get("kill_switch"))
    sb_log_level = {"minimal": "error", "standard": "info", "diagnostic": "debug"}.get(
        options.get("log_level", "standard"), "info"
    )
    tun = {
        "type": "tun",
        "tag": "tun-in",
        "interface_name": f"vnic{int(time.time()) % 1000000}",
        "address": [f"{TUN_ADDR}/30", TUN_IPV6_ADDR],
        "mtu": 1280 if android else int(options["mtu"]),
        "auto_route": True,
        "strict_route": privacy or kill_switch,
        "stack": "system" if android else "mixed",
        "route_exclude_address": route_exclude + [host_cidr],
    }
    outbounds, endpoints = _split_wireguard_endpoints(outbounds)
    cfg = {
        "log": {"level": sb_log_level, "timestamp": True},
        "dns": {
            "servers": [
                doh,
                {"type": "local", "tag": "dns-local"},
            ],
            "rules": dns_rules,
            "final": dns_final,
            "strategy": "ipv4_only",
            "independent_cache": True,
        },
        "inbounds": [tun],
        "outbounds": outbounds,
        "route": {
            "auto_detect_interface": not android,
            "default_domain_resolver": dns_final,
            "rules": route_rules,
            "final": route_final,
        },
    }
    if endpoints:
        cfg["endpoints"] = endpoints
    return cfg


def config_file() -> Path:
    return plat.app_dir() / "obhod-singbox.json"


def _profile_runtime_config() -> Path:
    return config_file().with_name("obhod-profile-runtime.json")


_PROBE_TAG = "obhod-readiness"
_PROBE_HOST = "api.ipify.org"


def _enable_profile_probe(config: dict) -> None:
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config["inbounds"].append({
        "type": "http", "tag": _PROBE_TAG, "listen": "127.0.0.1", "listen_port": port,
        "users": [{"username": "readiness", "password": secrets.token_urlsafe(24)}],
    })
    config["route"]["rules"][:0] = [
        {"inbound": [_PROBE_TAG], "domain": [_PROBE_HOST], "port": [443],
         "action": "route", "outbound": config["route"]["final"]},
        {"inbound": [_PROBE_TAG], "action": "reject"},
    ]


def write_config(mode: str | None = None, *, for_launch: bool = False) -> Path:
    path = config_file()
    server = active_server()
    config = build_config(mode or get_mode(), server)
    if for_launch and "outbound" in server:
        path = _profile_runtime_config()
        _enable_profile_probe(config)
    _write_json(path, config)
    return path


def check_config(path: Path) -> tuple[bool, str]:
    sb = plat.ensure_singbox()
    result = plat.run_hidden([str(sb), "check", "-c", str(path)], timeout=20)
    if result.returncode != 0:
        return False, re.sub(r"\x1b\[[0-9;]*m", "", (result.stderr or result.stdout or "Некорректный конфиг"))[-800:]
    return True, ""


# ─── tunnel ───────────────────────────────────────────────────


def is_obhod_on() -> bool:
    from obhod_openvpn import is_running as ovpn_running
    if ovpn_running():
        return True
    if plat.find_running_pid() is not None and plat.tun_up():
        return True
    import obhod_awg
    return obhod_awg.is_running()


def stop_obhod() -> None:
    emit_log("Отключение туннеля…", "CMD")
    if hasattr(plat, "disable_kill_switch"):
        try:
            plat.disable_kill_switch()
        except Exception as exc:
            emit_log(f"Ошибка снятия Kill Switch: {exc}", "WARN")
    import obhod_openvpn
    if obhod_openvpn.is_running():
        obhod_openvpn.stop()
        emit_log("OpenVPN выключен", "OK")
        return
    import obhod_awg
    if obhod_awg.is_running():
        obhod_awg.stop()
        emit_log("Туннель AmneziaWG выключен", "OK")
        return
    was_running = plat.find_running_pid() is not None
    plat.stop_singbox()
    if was_running:
        time.sleep(0.15)
    plat.clear_leftovers()
    plat.restore_privacy_policies()
    emit_log("Туннель выключен · маршруты и политики восстановлены", "OK")


def start_obhod() -> tuple[bool, str]:
    assert plat is not None
    server = active_server()
    if "ovpn_id" in server:
        import obhod_openvpn
        if plat.find_running_pid() is not None:
            return False, "Сначала отключи текущий туннель sing-box."
        import obhod_awg
        if obhod_awg.is_running():
            return False, "Сначала отключи туннель AmneziaWG."
        plat.restore_privacy_policies()
        mode = get_mode()
        lists = get_lists()
        emit_log(f"Запуск OpenVPN · {server['name']} · режим {MODE_NAMES.get(mode, mode)}", "CMD")
        return obhod_openvpn.start(native_path(server), mode=mode, lists=lists)
    if "awg_id" in server:
        import obhod_awg
        if plat.find_running_pid() is not None:
            return False, "Сначала отключи туннель sing-box"
        import obhod_openvpn
        if obhod_openvpn.is_running():
            return False, "Сначала отключи туннель OpenVPN"
        plat.restore_privacy_policies()
        mode = get_mode()
        lists = get_lists()
        ks = bool(get_options().get("kill_switch"))
        emit_log(f"Запуск AmneziaWG · {server['name']} · режим {MODE_NAMES.get(mode, mode)}", "CMD")
        return obhod_awg.start(awg_path(server), mode=mode, lists=lists, kill_switch=ks)
    mode = get_mode()
    imported = "outbound" in server
    expected_ip = None if imported else server_ip(server)
    emit_log(f"Запуск туннеля · {server['name']} ({server['host']}) · режим {mode}", "CMD")
    if is_obhod_on():
        if mode == "privacy":
            try:
                plat.apply_privacy_policies()
            except Exception as exc:
                emit_log(f"Ошибка политик браузеров: {exc}", "ERROR")
                return False, str(exc)
        emit_log("Туннель уже работает", "OK")
        return True, "Уже включено"
    try:
        cfg = write_config(mode, for_launch=True)
        ok, detail = check_config(cfg)
        if not ok:
            emit_log("Конфигурация sing-box не прошла проверку", "ERROR")
            return False, detail
        emit_log("Конфигурация sing-box проверена", "OK")
    except Exception as exc:
        emit_log(f"Подготовка не удалась: {exc}", "ERROR")
        return False, str(exc)

    plat.stop_singbox()
    plat.clear_leftovers()
    time.sleep(1)

    ok = plat.launch_singbox(cfg)
    if not ok:
        emit_log("Первая попытка запуска не удалась · повтор", "WARN")
        plat.stop_singbox()
        plat.clear_leftovers()
        time.sleep(2)
        ok = plat.launch_singbox(cfg)
    if not ok:
        tail = plat.core_log_tail()
        plat.clear_leftovers()
        emit_log("sing-box не запустился", "ERROR")
        return False, f"Не запустился.\n{tail}"

    public_ip, ok_ip = "", False
    expected_ips = set(h for h in server_hosts(server) if _is_ip(h))
    if expected_ip:
        expected_ips.add(expected_ip)
    for _ in range(3):
        ok_ip, public_ip = profile_tunnel_ip() if imported else tunnel_ip()
        if ok_ip and (imported or public_ip in expected_ips):
            break
        time.sleep(2)
    if not ok_ip or (not imported and public_ip not in expected_ips):
        stop_obhod()
        detail = public_ip or "нет ответа"
        emit_log(f"Проверка IP не пройдена · {detail}", "ERROR")
        return False, f"Туннель не прошёл проверку внешнего IP: {detail}"
    emit_log(f"Внешний IP подтверждён · {public_ip}", "OK")
    if mode == "privacy":
        try:
            plat.apply_privacy_policies()
        except Exception as exc:
            stop_obhod()
            emit_log(f"Защита браузеров не включена: {exc}", "ERROR")
            return False, f"Не удалось включить защиту браузеров: {exc}"
        emit_log("DNS · IPv6 · WebRTC · геолокация защищены", "OK")
    else:
        plat.restore_privacy_policies()
    try:
        ks_enabled = bool(get_options().get("kill_switch"))
    except Exception:
        ks_enabled = False
    if ks_enabled and hasattr(plat, "enable_kill_switch"):
        try:
            plat.enable_kill_switch(server_ip(server))
            emit_log("Kill Switch активен · прямой выход в интернет заблокирован", "OK")
        except Exception as exc:
            emit_log(f"Kill Switch не удалось включить: {exc}", "WARN")
    return True, f"Включено · {server['name']} · IP {public_ip}"


def restart_if_running() -> tuple[bool, str] | None:
    """Apply new settings/server to a live tunnel. Returns None if the tunnel was off."""
    if not is_obhod_on():
        if not native_protocol(active_server()):
            write_config()
        return None
    stop_obhod()
    time.sleep(1)
    return start_obhod()


def tunnel_ip() -> tuple[bool, str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last_error = ""
    for url, timeout in (("https://1.1.1.1/cdn-cgi/trace", 5), ("https://api.ipify.org", 4)):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": NEUTRAL_USER_AGENT})
            with opener.open(request, timeout=timeout) as response:
                value = response.read(256).decode("ascii", "replace").strip()
            if value.startswith("{"):
                parsed = json.loads(value)
                if isinstance(parsed, dict) and parsed.get("ip"):
                    value = str(parsed["ip"]).strip()
            elif "ip=" in value:
                value = next(line.split("=", 1)[1] for line in value.splitlines() if line.startswith("ip="))
            socket.inet_aton(value)
            return True, value
        except Exception as exc:
            last_error = str(exc)
    emit_log(f"Сервис проверки IP недоступен: {last_error}", "WARN")
    return False, last_error


def profile_tunnel_ip() -> tuple[bool, str]:
    """Use a scoped, authenticated loopback CONNECT; never fall back to direct."""
    connection = None
    try:
        config = _read_json(_profile_runtime_config(), {})
        probe = next(i for i in config["inbounds"] if i.get("tag") == _PROBE_TAG)
        user = probe["users"][0]
        auth = base64.b64encode(f"{user['username']}:{user['password']}".encode("ascii")).decode("ascii")
        connection = http.client.HTTPSConnection(
            "127.0.0.1", port=int(probe["listen_port"]), timeout=6, context=ssl.create_default_context(),
        )
        connection.set_tunnel(_PROBE_HOST, 443, headers={"Proxy-Authorization": f"Basic {auth}"})
        connection.request("GET", "/")
        with connection.getresponse() as response:
            if response.status != 200:
                return False, "Сервис проверки IP не ответил"
            return True, str(ipaddress.IPv4Address(response.read(64).decode("ascii").strip()))
    except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration, http.client.HTTPException):
        return False, "Нет ответа через выбранный VPN-профиль"
    finally:
        if connection is not None:
            connection.close()


def privacy_status() -> tuple[bool, str]:
    server = active_server()
    assert plat is not None
    if "outbound" in server:
        # Show egress through this profile separately from the legacy system-wide check.
        ok, value = profile_tunnel_ip()
        if not ok:
            return False, value
        if not plat.privacy_policies_ok():
            return False, "Политики браузеров не применены"
        return True, f"IP профиля: {value}; полный тест утечек не выполнен"
    ok_ip, public_ip = tunnel_ip()
    if not ok_ip or public_ip != server_ip(server):
        return False, f"IP не защищён: {public_ip or 'нет ответа'}"
    if not plat.privacy_policies_ok():
        return False, "Политики браузеров не применены"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request("https://api6.ipify.org", headers={"User-Agent": NEUTRAL_USER_AGENT})
        with opener.open(request, timeout=4) as response:
            value = response.read(128).decode("ascii", "replace").strip()
        socket.inet_pton(socket.AF_INET6, value)
        return False, f"Обнаружен публичный IPv6: {value}"
    except Exception:
        return True, f"{public_ip} · DNS защищён · IPv6 закрыт" + plat.PRIVACY_EXTRA


def export_android_profile(server: dict) -> dict:
    """A full sing-box profile for the Android app with the user's current lists."""
    cfg = build_config("work", server, target="android")
    return copy.deepcopy(cfg)


# ─── v3 multi-VPN model & priority route compiler ─────────────

VPN_ROUTING_MODES = ("all", "except", "only")


def classify_rule_entry(raw: str) -> tuple[str, str]:
    """Classify a single rule item into ('cidr' | 'app' | 'domain', normalized)."""
    item = raw.split("#", 1)[0].strip()
    if not item:
        return "", ""
    try:
        return "cidr", str(ipaddress.ip_network(item, strict=False))
    except ValueError:
        pass
    low = item.lower()
    if (
        low.endswith((".exe", ".app", ".bin"))
        or ("/" in item or "\\" in item)
        or ("." not in item and _PROCESS_RE.match(item))
    ):
        proc = normalize_process(item)
        if _PROCESS_RE.match(proc):
            return "app", proc
    dom = normalize_domain(item)
    if _DOMAIN_RE.match(dom):
        return "domain", dom
    raise ValueError(f"Не распознано правило: {raw!r}")


def parse_vpn_rules(items: list[str] | str) -> dict[str, list[str]]:
    """Split mixed domains, IP/CIDRs and process names into structured lists."""
    raw_list = re.split(r"[\n,;]+", items) if isinstance(items, str) else list(items or [])
    result: dict[str, list[str]] = {"domains": [], "cidrs": [], "apps": []}
    for raw in raw_list:
        kind, val = classify_rule_entry(str(raw))
        if not kind:
            continue
        bucket = {"cidr": "cidrs", "app": "apps", "domain": "domains"}[kind]
        if val not in result[bucket]:
            result[bucket].append(val)
    return result


def vpn_protocol_label(server: dict) -> str:
    if is_auto_select(server):
        return "Авто выбор"
    if native := native_protocol(server):
        if native == "AmneziaWG":
            try:
                import obhod_awg
                cfg_path = native_path(server)
                if cfg_path.is_file():
                    text = cfg_path.read_text(encoding="utf-8-sig")
                    return "AmneziaWG" if obhod_awg.is_amneziawg_obfuscated(text) else "WireGuard"
            except Exception:
                pass
        return native
    if "outbound" in server:
        ob = server["outbound"]
        kind = str(ob.get("type") or "").lower()
        tr_type = str((ob.get("transport") or {}).get("type") or "").lower()
        is_reality = bool((ob.get("tls") or {}).get("reality", {}).get("enabled"))
        if kind == "vless":
            if tr_type == "xhttp":
                return "VLESS XHTTP"
            if is_reality:
                return "VLESS Reality"
            return "VLESS"
        return PROFILE_PROTOCOL_LABELS.get(kind, kind.upper())
    if server.get("hy2") or server.get("ss"):
        return "VPS"
    return "VPN"


def update_vpn(
    server_id: str,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    backup_id: str | None = None,
    vpn_mode: str | None = None,
    vpn_rules: list[str] | None = None,
    raw_config: str | None = None,
    kill_switch: bool | None = None,
    kill_switch_scope: str | None = None,
    kill_switch_rules: list[str] | None = None,
    kill_switch_strict_when_off: bool | None = None,
) -> dict:
    """Update multi-VPN fields on a stored server record."""
    data = load_servers()
    target = next((s for s in data["servers"] if s.get("id") == server_id), None)
    if target is None:
        raise KeyError(server_id)
    if name is not None and name.strip():
        target["name"] = name.strip()[:40]
    if enabled is not None:
        target["enabled"] = bool(enabled)
    if backup_id is not None:
        target["backup_id"] = "" if backup_id == server_id else str(backup_id).strip()
    if vpn_mode is not None:
        if vpn_mode not in VPN_ROUTING_MODES:
            raise ValueError("Режим трафика должен быть all, except или only")
        target["vpn_mode"] = vpn_mode
    if vpn_rules is not None:
        cleaned = [str(r).strip() for r in vpn_rules if str(r).strip()]
        parse_vpn_rules(cleaned)  # validate before saving
        target["vpn_rules"] = cleaned
    if raw_config is not None:
        target["raw_config"] = str(raw_config)
    if kill_switch is not None:
        target["kill_switch"] = bool(kill_switch)
    if kill_switch_scope is not None:
        target["kill_switch_scope"] = _normalize_ks_scope(kill_switch_scope)
    if kill_switch_rules is not None:
        cleaned_ks = [str(r).strip() for r in kill_switch_rules if str(r).strip()]
        parse_vpn_rules(cleaned_ks)  # validate before saving
        target["kill_switch_rules"] = cleaned_ks
    if kill_switch_strict_when_off is not None:
        target["kill_switch_strict_when_off"] = bool(kill_switch_strict_when_off)
    save_servers(data)
    return target


def build_multi_config(
    vpns: list[dict] | None = None,
    *,
    active_overrides: dict[str, str] | None = None,
    target: str = "desktop",
) -> dict:
    """Compile a single sing-box TUN config for multiple simultaneously enabled VPNs.

    Priority order:
      1. 'only' VPNs (exact domains, CIDRs including private office subnets, apps)
      2. Private LAN direct
      3. 'except' VPNs (exclusions -> direct, remaining traffic -> this VPN)
      4. 'all' VPNs (remaining traffic -> this VPN)
    """
    all_servers = list(vpns) if vpns is not None else list_servers()
    by_id = {s.get("id"): s for s in all_servers if s.get("id")}
    overrides = active_overrides or {}
    enabled_vpns = [s for s in all_servers if s.get("enabled") and not native_protocol(s)]
    strict_locked_vpns = [
        s for s in all_servers
        if not s.get("enabled")
        and not native_protocol(s)
        and s.get("kill_switch")
        and s.get("kill_switch_strict_when_off")
    ]
    if not enabled_vpns and not strict_locked_vpns:
        raise ValueError("Нет ни одного включённого sing-box VPN")

    options = get_options()
    lists = get_lists()
    android = target == "android"
    route_exclude = list(lists.get("route_exclude") or DEFAULT_LISTS["route_exclude"])

    outbounds: list[dict] = []
    direct_server_cidrs: list[str] = []
    vpn_tags: dict[str, str] = {}

    # Pre-resolve all needed server hostnames in parallel with TTL cache
    resolve_batch: list[dict] = []
    for vpn in enabled_vpns:
        vid = str(vpn.get("id") or "")
        eff = by_id.get(overrides.get(vid, ""), vpn)
        if native_protocol(eff):
            eff = vpn
        if is_auto_select(eff):
            sub_url = str(eff.get("auto_select_group") or "")
            resolve_batch.extend(
                s for s in all_servers
                if not is_auto_select(s)
                and not native_protocol(s)
                and (s.get("profile_options") or {}).get("subscription_url") == sub_url
            )
        else:
            resolve_batch.append(eff)
    resolved_ips = _resolve_servers_ips(resolve_batch)

    for idx, vpn in enumerate(enabled_vpns):
        vid = str(vpn.get("id") or idx)
        effective = by_id.get(overrides.get(vid, ""), vpn)
        if native_protocol(effective):
            effective = vpn
        if is_auto_select(effective):
            sub_url = str(effective.get("auto_select_group") or "")
            siblings = [
                s for s in all_servers
                if not is_auto_select(s)
                and not native_protocol(s)
                and (s.get("profile_options") or {}).get("subscription_url") == sub_url
            ]
            member_tags: list[str] = []
            for n_idx, sib in enumerate(siblings):
                try:
                    c_obs, c_final = build_outbounds(sib, options["transport"])
                except Exception:
                    continue
                prefix = f"v{idx}-n{n_idx}-"
                tag_map: dict[str, str] = {}
                for ob in c_obs:
                    if ob.get("tag") == "direct":
                        continue
                    old_tag = ob["tag"]
                    new_tag = prefix + old_tag
                    tag_map[old_tag] = new_tag
                    ob_copy = copy.deepcopy(ob)
                    ob_copy["tag"] = new_tag
                    if "outbounds" in ob_copy:
                        ob_copy["outbounds"] = [tag_map.get(t, t) for t in ob_copy["outbounds"]]
                    outbounds.append(ob_copy)
                if c_final in tag_map:
                    member_tags.append(tag_map[c_final])
                try:
                    ip = resolved_ips.get(str(sib.get("host") or "").strip()) or server_ip(sib)
                    cidr = f"{ip}/{128 if ipaddress.ip_address(ip).version == 6 else 32}"
                    if cidr not in direct_server_cidrs:
                        direct_server_cidrs.append(cidr)
                except Exception:
                    pass
            if member_tags:
                auto_tag = f"v{idx}-auto"
                outbounds.append({
                    "type": "urltest",
                    "tag": auto_tag,
                    "outbounds": member_tags,
                    "url": "https://www.gstatic.com/generate_204",
                    "interval": "3m",
                    "tolerance": 50,
                    "idle_timeout": "10m",
                    "interrupt_exist_connections": False,
                })
                vpn_tags[vid] = auto_tag
            continue
        c_obs, c_final = build_outbounds(effective, options["transport"])
        prefix = f"v{idx}-"
        tag_map: dict[str, str] = {}
        for ob in c_obs:
            if ob.get("tag") == "direct":
                continue
            old_tag = ob["tag"]
            new_tag = prefix + old_tag
            tag_map[old_tag] = new_tag
            ob_copy = copy.deepcopy(ob)
            ob_copy["tag"] = new_tag
            if "outbounds" in ob_copy:
                ob_copy["outbounds"] = [tag_map.get(t, t) for t in ob_copy["outbounds"]]
            outbounds.append(ob_copy)
        if c_final in tag_map:
            vpn_tags[vid] = tag_map[c_final]
        try:
            ip = resolved_ips.get(str(effective.get("host") or "").strip()) or server_ip(effective)
            cidr = f"{ip}/{128 if ipaddress.ip_address(ip).version == 6 else 32}"
            if cidr not in direct_server_cidrs:
                direct_server_cidrs.append(cidr)
        except Exception:
            pass
        for extra_h in server_hosts(effective):
            if _is_ip(extra_h):
                try:
                    extra_c = f"{extra_h}/{128 if ipaddress.ip_address(extra_h).version == 6 else 32}"
                    if extra_c not in direct_server_cidrs:
                        direct_server_cidrs.append(extra_c)
                except ValueError:
                    pass

    outbounds.append({"type": "direct", "tag": "direct"})

    route_rules: list[dict] = [
        {"port": 53, "action": "hijack-dns"},
        {"action": "sniff", "timeout": "300ms"},
        {"protocol": "dns", "action": "hijack-dns"},
    ]
    if direct_server_cidrs:
        route_rules.append({"ip_cidr": direct_server_cidrs, "outbound": "direct"})
    # Route internal OBHOD IP-discovery VIP through the active OBHOD VPS tunnel before ip_is_private.
    if not android:
        sync_tag = next(
            (vpn_tags.get(str(v.get("id") or "")) for v in enabled_vpns if is_obhod_vps(v) and vpn_tags.get(str(v.get("id") or ""))),
            None,
        )
        if sync_tag:
            route_rules.append({"ip_cidr": [f"{SYNC_VIP}/32"], "outbound": sync_tag})

    dns_rules: list[dict] = []
    only_vpns = [v for v in enabled_vpns if (v.get("vpn_mode") or "all") == "only"]
    except_vpns = [v for v in enabled_vpns if (v.get("vpn_mode") or "all") == "except"]
    all_vpns = [v for v in enabled_vpns if (v.get("vpn_mode") or "all") == "all"]

    # Priority 1: ONLY VPNs (evaluated BEFORE ip_is_private so office 10.x.x.x subnets work!)
    for v in only_vpns:
        tag = vpn_tags.get(str(v.get("id") or ""))
        if not tag:
            continue
        parsed = parse_vpn_rules(v.get("vpn_rules") or [])
        if parsed["cidrs"]:
            route_rules.append({"ip_cidr": parsed["cidrs"], "outbound": tag})
            route_exclude = _subtract_cidrs(route_exclude, parsed["cidrs"])
        if not android and parsed["apps"]:
            route_rules.append({"process_name": parsed["apps"], "outbound": tag})
            dns_rules.append({"process_name": parsed["apps"], "server": "doh"})
        if parsed["domains"]:
            route_rules.append({"domain_suffix": parsed["domains"], "outbound": tag})
            dns_rules.append({"domain_suffix": parsed["domains"], "server": "doh"})

    # Priority 1b: Per-VPN Kill Switch (strict when off) for disabled ONLY or custom-scope VPNs
    for v in strict_locked_vpns:
        ks_scope = _normalize_ks_scope(v.get("kill_switch_scope"))
        if ks_scope == "only":
            parsed = parse_vpn_rules(v.get("kill_switch_rules") or [])
            if parsed["cidrs"]:
                route_rules.append({"ip_cidr": parsed["cidrs"], "action": "reject"})
                route_exclude = _subtract_cidrs(route_exclude, parsed["cidrs"])
            if not android and parsed["apps"]:
                route_rules.append({"process_name": parsed["apps"], "action": "reject"})
            if parsed["domains"]:
                route_rules.append({"domain_suffix": parsed["domains"], "action": "reject"})
        elif ks_scope == "vpn_rules" and (v.get("vpn_mode") or "all") == "only":
            parsed = parse_vpn_rules(v.get("vpn_rules") or [])
            if parsed["cidrs"]:
                route_rules.append({"ip_cidr": parsed["cidrs"], "action": "reject"})
                route_exclude = _subtract_cidrs(route_exclude, parsed["cidrs"])
            if not android and parsed["apps"]:
                route_rules.append({"process_name": parsed["apps"], "action": "reject"})
            if parsed["domains"]:
                route_rules.append({"domain_suffix": parsed["domains"], "action": "reject"})

    route_rules.append({"ip_is_private": True, "outbound": "direct"})

    # Priority 2: EXCEPT VPNs
    route_final = "direct"
    dns_final = "dns-local"
    for v in except_vpns:
        tag = vpn_tags.get(str(v.get("id") or ""))
        if not tag:
            continue
        parsed = parse_vpn_rules(v.get("vpn_rules") or [])
        if not android and parsed["apps"]:
            route_rules.append({"process_name": parsed["apps"], "outbound": "direct"})
            dns_rules.append({"process_name": parsed["apps"], "server": "dns-local"})
        if parsed["domains"]:
            route_rules.append({"domain_suffix": parsed["domains"], "outbound": "direct"})
            dns_rules.append({"domain_suffix": parsed["domains"], "server": "dns-local"})
        if parsed["cidrs"]:
            route_rules.append({"ip_cidr": parsed["cidrs"], "outbound": "direct"})
        if route_final == "direct":
            route_final = tag
            dns_final = "doh"

    for v in strict_locked_vpns:
        if (v.get("kill_switch_scope") or "vpn_rules") == "vpn_rules" and (v.get("vpn_mode") or "all") == "except":
            parsed = parse_vpn_rules(v.get("vpn_rules") or [])
            if not android and parsed["apps"]:
                route_rules.append({"process_name": parsed["apps"], "outbound": "direct"})
            if parsed["domains"]:
                route_rules.append({"domain_suffix": parsed["domains"], "outbound": "direct"})
            if parsed["cidrs"]:
                route_rules.append({"ip_cidr": parsed["cidrs"], "outbound": "direct"})

    # Priority 3: ALL VPNs
    for v in all_vpns:
        tag = vpn_tags.get(str(v.get("id") or ""))
        if tag and route_final == "direct":
            route_final = tag
            dns_final = "doh"

    if route_final != "direct":
        route_rules.append({"ip_version": 6, "action": "reject"})

    reject_all_default = any(
        (v.get("kill_switch_scope") or "vpn_rules") == "all"
        or ((v.get("kill_switch_scope") or "vpn_rules") == "vpn_rules" and (v.get("vpn_mode") or "all") != "only")
        for v in strict_locked_vpns
    )
    if reject_all_default and route_final == "direct":
        route_rules.append({"action": "reject"})

    primary_dns_detour = route_final if route_final != "direct" else next(iter(vpn_tags.values()), "direct")
    doh: dict = {
        "type": "https",
        "tag": "doh",
        "server": options["doh_server"],
        "path": "/dns-query",
    }
    if primary_dns_detour != "direct":
        doh["detour"] = primary_dns_detour
    if not _is_ip(options["doh_server"]):
        doh["domain_resolver"] = "dns-local"

    # Exclude all configured VPN server literal IPs from TUN auto_route so OS traffic
    # (and direct TCP ping probes) reach VPN servers over the physical NIC without
    # hitting local gVisor SYN-ACK.
    for srv in all_servers:
        if native_protocol(srv):
            continue
        raw_hosts = server_hosts(srv)
        ob_server = str((srv.get("outbound") or {}).get("server") or "").strip()
        if ob_server and ob_server not in raw_hosts:
            raw_hosts.append(ob_server)
        for raw_host in raw_hosts:
            if raw_host and _is_ip(raw_host):
                try:
                    cidr = f"{raw_host}/{128 if ipaddress.ip_address(raw_host).version == 6 else 32}"
                    if cidr not in route_exclude:
                        route_exclude.append(cidr)
                except ValueError:
                    pass

    kill_switch = bool(options.get("kill_switch")) or any(
        v.get("kill_switch") and (v.get("kill_switch_scope") or "vpn_rules") == "all"
        for v in (enabled_vpns + strict_locked_vpns)
    )
    sb_log_level = {"minimal": "error", "standard": "info", "diagnostic": "debug"}.get(
        options.get("log_level", "standard"), "info"
    )
    tun = {
        "type": "tun",
        "tag": "tun-in",
        "interface_name": f"vnic{int(time.time()) % 1000000}",
        "address": [f"{TUN_ADDR}/30", TUN_IPV6_ADDR] if (enabled_vpns or kill_switch) else [f"{TUN_ADDR}/30"],
        "mtu": 1280 if android else int(options["mtu"]),
        "auto_route": True,
        "strict_route": bool(kill_switch or route_final != "direct"),
        "stack": "system" if android else "mixed",
        "route_exclude_address": route_exclude,
    }
    if android:
        tun.pop("interface_name", None)
        tun.pop("strict_route", None)
    outbounds, endpoints = _split_wireguard_endpoints(outbounds)
    cfg = {
        "log": {"level": sb_log_level, "timestamp": True},
        "dns": {
            "servers": [
                doh,
                {"type": "local", "tag": "dns-local"},
            ],
            "rules": dns_rules,
            "final": dns_final,
            "strategy": "ipv4_only",
            "independent_cache": True,
        },
        "inbounds": [tun],
        "outbounds": outbounds,
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "doh" if route_final != "direct" else "dns-local",
            "rules": route_rules,
            "final": route_final,
        },
    }
    if endpoints:
        cfg["endpoints"] = endpoints
    return cfg


def _resolve_cross_engine_auto(
    auto_srv: dict,
    all_servers: list[dict],
    latencies: dict[str, int | None] | None = None,
) -> tuple[str, dict | None]:
    """Resolve an Auto-Select node across sing-box and native engines (WireGuard/AmneziaWG/OpenVPN)."""
    sub_url = str(auto_srv.get("auto_select_group") or "")
    members = [
        s for s in all_servers
        if not is_auto_select(s)
        and (s.get("profile_options") or {}).get("subscription_url") == sub_url
    ]
    if not members:
        return "empty", None
    has_native = any(native_protocol(m) for m in members)
    if not has_native:
        return "singbox_urltest", auto_srv
    import obhod_failover as failover
    lats = latencies if latencies is not None else failover.measure_all_servers(members, timeout=1.5)
    chosen = failover.pick_best_server(members, lats, mode="failover")
    if chosen is None:
        return "empty", None
    if native_protocol(chosen):
        merged = dict(chosen)
        for k in ("vpn_mode", "vpn_rules", "kill_switch", "kill_switch_scope", "kill_switch_rules"):
            if k in auto_srv:
                merged[k] = auto_srv[k]
        return "native", merged
    return "singbox_member", chosen


def start_multi_obhod(active_overrides: dict[str, str] | None = None) -> tuple[bool, str]:
    """Start or reconcile all currently enabled VPNs (sing-box multi-tunnel + native + cross-engine Auto-Select)."""
    assert plat is not None
    all_servers = list_servers()
    enabled = [s for s in all_servers if s.get("enabled")]
    strict_locked = [
        s for s in all_servers
        if not s.get("enabled")
        and not native_protocol(s)
        and not is_auto_select(s)
        and s.get("kill_switch")
        and s.get("kill_switch_strict_when_off")
    ]
    if not enabled and not strict_locked:
        stop_obhod()
        return True, "Все VPN выключены"

    overrides = dict(active_overrides or {})
    sb_enabled: list[dict] = []
    native_enabled: list[dict] = []
    effective_servers = [dict(s) for s in all_servers]
    eff_by_id = {str(s.get("id") or ""): s for s in effective_servers}

    for srv in enabled:
        sid = str(srv.get("id") or "")
        if is_auto_select(srv):
            kind, picked = _resolve_cross_engine_auto(srv, all_servers)
            if kind == "native" and picked is not None:
                native_enabled.append(picked)
                if sid in eff_by_id:
                    eff_by_id[sid]["enabled"] = False
                emit_log(f"Авто выбор → {picked.get('name', '')} ({vpn_protocol_label(picked)})", "INFO")
            elif kind == "singbox_member" and picked is not None:
                overrides[sid] = str(picked.get("id") or "")
                sb_enabled.append(srv)
                emit_log(f"Авто выбор → {picked.get('name', '')} ({vpn_protocol_label(picked)})", "INFO")
            elif kind == "singbox_urltest":
                sb_enabled.append(srv)
            else:
                if sid in eff_by_id:
                    eff_by_id[sid]["enabled"] = False
        elif native_protocol(srv):
            native_enabled.append(srv)
        else:
            sb_enabled.append(srv)

    # Enforce OS-level Kill Switch BEFORE stopping/restarting sing-box (eliminates leak window)
    opts = get_options()
    want_ks = bool(opts.get("kill_switch")) or any(
        v.get("kill_switch") and _normalize_ks_scope(v.get("kill_switch_scope")) == "all"
        for v in (sb_enabled + strict_locked + native_enabled)
    )
    if want_ks and hasattr(plat, "enable_kill_switch"):
        ks_targets: list[dict] = []
        for srv in sb_enabled:
            sid = str(srv.get("id") or "")
            eff = eff_by_id.get(overrides.get(sid, ""), srv)
            if is_auto_select(eff):
                sub_url = str(eff.get("auto_select_group") or "")
                ks_targets.extend(
                    s for s in all_servers
                    if not is_auto_select(s)
                    and not native_protocol(s)
                    and (s.get("profile_options") or {}).get("subscription_url") == sub_url
                )
            else:
                ks_targets.append(eff)
        ks_targets.extend(native_enabled)

        raw_hosts: list[str] = []
        for srv in ks_targets:
            if native_protocol(srv):
                try:
                    import obhod_failover as failover
                    native_ep = failover._native_probe_target(srv)
                    if native_ep and native_ep[0] and native_ep[0] not in raw_hosts:
                        raw_hosts.append(native_ep[0])
                except Exception:
                    pass
            for h in server_hosts(srv):
                if h and h not in ("auto", "AmneziaWG", "OpenVPN") and h not in raw_hosts:
                    raw_hosts.append(h)
            ob_srv = str((srv.get("outbound") or {}).get("server") or "").strip()
            if ob_srv and ob_srv not in raw_hosts:
                raw_hosts.append(ob_srv)

        resolved_ks = _resolve_servers_ips(ks_targets)
        server_ips: list[str] = []
        for h in raw_hosts:
            if _is_ip(h):
                if h not in server_ips:
                    server_ips.append(h)
                continue
            found_any = False
            try:
                for info in socket.getaddrinfo(h, None, socket.AF_UNSPEC):
                    ip = str(info[4][0]).split("%", 1)[0]
                    if _is_ip(ip) and ip not in server_ips:
                        server_ips.append(ip)
                        found_any = True
            except OSError:
                pass
            if not found_any:
                fallback_ip = resolved_ks.get(h, "")
                if fallback_ip and _is_ip(fallback_ip) and fallback_ip not in server_ips:
                    server_ips.append(fallback_ip)
        try:
            plat.enable_kill_switch(server_ips)
            emit_log("Kill Switch активен · прямой выход в интернет заблокирован", "OK")
        except Exception as exc:
            emit_log(f"Kill Switch не удалось включить: {exc}", "WARN")
    elif not want_ks and hasattr(plat, "disable_kill_switch"):
        try:
            plat.disable_kill_switch()
        except Exception as exc:
            emit_log(f"Ошибка снятия Kill Switch: {exc}", "WARN")

    # Stop any native engine that is no longer enabled BEFORE launching sing-box
    want_ovpn = any("ovpn_id" in nv for nv in native_enabled)
    want_awg = any("awg_id" in nv for nv in native_enabled)
    if not want_ovpn:
        try:
            import obhod_openvpn
            if obhod_openvpn.is_running():
                obhod_openvpn.stop()
        except Exception:
            pass
    if not want_awg:
        try:
            import obhod_awg
            if obhod_awg.is_running():
                obhod_awg.stop()
        except Exception:
            pass

    # Start sing-box multi-tunnel if any sing-box VPNs are enabled or strict-locked by Kill Switch
    if sb_enabled or strict_locked:
        try:
            cfg_dict = build_multi_config(effective_servers, active_overrides=overrides)
            cfg = config_file()
            _write_json(cfg, cfg_dict)
        except Exception as exc:
            emit_log(f"Ошибка сборки мульти-конфига: {exc}", "ERROR")
            return False, str(exc)

        was_running = plat.find_running_pid() is not None
        if was_running:
            plat.stop_singbox()
        plat.clear_leftovers()
        if not plat.launch_singbox(cfg):
            tail = plat.core_log_tail()
            plat.clear_leftovers()
            emit_log("sing-box не запустился", "ERROR")
            return False, f"sing-box не запустился.\n{tail}"
        emit_log(f"Мульти-туннель активен · VPN: {', '.join(s['name'] for s in sb_enabled)}", "OK")
    else:
        plat.stop_singbox()

    # Apply or restore browser privacy policies (WebRTC / Geolocation / DoH)
    if opts.get("browser_privacy", True) and (sb_enabled or native_enabled):
        if hasattr(plat, "apply_privacy_policies"):
            try:
                plat.apply_privacy_policies()
            except Exception as exc:
                emit_log(f"Политики приватности браузеров не применены: {exc}", "WARN")
    elif hasattr(plat, "restore_privacy_policies"):
        try:
            plat.restore_privacy_policies()
        except Exception as exc:
            emit_log(f"Ошибка восстановления политик браузеров: {exc}", "WARN")

    # Start native VPNs (WireGuard / AmneziaWG / OpenVPN) if enabled
    for nv in native_enabled:
        mode_map = {"all": "vpn", "except": "vpn_minus", "only": "vpn_plus"}
        nmode = mode_map.get(nv.get("vpn_mode") or "all", "vpn")
        parsed = parse_vpn_rules(nv.get("vpn_rules") or [])
        nlists = {
            "proxy_domains": parsed["domains"],
            "proxy_cidr": parsed["cidrs"],
            "always_direct_domains": parsed["domains"],
            "always_direct_cidr": parsed["cidrs"],
        }
        if "ovpn_id" in nv:
            import obhod_openvpn
            ok, msg = obhod_openvpn.start(native_path(nv), mode=nmode, lists=nlists)
            if not ok:
                return False, msg
        elif "awg_id" in nv:
            import obhod_awg
            ks = bool(get_options().get("kill_switch"))
            ok, msg = obhod_awg.start(awg_path(nv), mode=nmode, lists=nlists, kill_switch=ks)
            if not ok:
                return False, msg

    return True, f"Активно VPN: {len(enabled)}"
