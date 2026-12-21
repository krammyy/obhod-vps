# -*- coding: utf-8 -*-
"""
Local Unix-socket IPC and state/exceptions coordinator for OBHOD.

Provides a single source of truth shared between:
- obhod_daemon.py (headless background service)
- obhod_webview.py (desktop GUI)
- obhod_ctl.py (thin CLI used by the iRiS/Quickshell widget)

Socket path: $XDG_RUNTIME_DIR/obhod.sock (mode 0600).
Protocol: newline-delimited JSON.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time
from typing import Any, Callable

import obhod_core as core

TARGET_PING = "1.1.1.1"
_COUNTERS = ("rx_bytes", "tx_bytes", "rx_packets", "tx_packets")
_BIN_IP = "/run/current-system/sw/bin/ip"
_BIN_PING = "/run/current-system/sw/bin/ping"


def socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "obhod.sock"
    return Path(f"/tmp/obhod-{os.getuid()}.sock")


def _ip_bin() -> str:
    return _BIN_IP if os.path.isfile(_BIN_IP) else "ip"


def _ping_bin() -> str:
    return _BIN_PING if os.path.isfile(_BIN_PING) else "ping"


# ─── Network monitor (read-only) ──────────────────────────────


def _routes(*args: str) -> list[dict]:
    try:
        p = subprocess.run([_ip_bin(), "-j", "-4", "route", *args],
                           capture_output=True, timeout=1.0)
        return json.loads(p.stdout) if p.returncode == 0 else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def network_snapshot() -> tuple[str, str, tuple[int, ...] | None]:
    route = next(iter(_routes("get", TARGET_PING)), {}).get("dev", "")
    defaults = _routes("show", "table", "main", "default")
    uplink = next(
        (r["dev"] for r in sorted(defaults, key=lambda x: x.get("metric", 0))
         if r.get("dev") and r["dev"] not in ("awg0", "res0", "lo")),
        "",
    )
    try:
        stats = Path("/sys/class/net") / uplink / "statistics"
        values = tuple(int((stats / name).read_text()) for name in _COUNTERS) if uplink else None
    except (OSError, ValueError):
        values = None
    return route, uplink, values


def ping_once() -> float | None:
    try:
        p = subprocess.run(
            [_ping_bin(), "-4", "-n", "-c", "1", "-W", "1", TARGET_PING],
            capture_output=True, text=True, timeout=1.5, env={"LC_ALL": "C"},
        )
        m = re.search(r"time[=<]([\d.]+)", p.stdout)
        return float(m[1]) if m and p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _rates(previous: tuple[int, ...] | None, current: tuple[int, ...] | None,
           seconds: float) -> list[int | None]:
    if previous is None or current is None or seconds <= 0:
        return [None, None, None, None]
    if any(b < a for a, b in zip(previous, current)):
        return [None, None, None, None]
    return [round((b - a) / seconds) for a, b in zip(previous, current)]


# ─── Unified exceptions stored in settings.json ───────────────


def load_exceptions() -> dict:
    settings = core.load_settings()
    exc = settings.get("exceptions")
    if not isinstance(exc, dict):
        exc = {"paused": False, "apps": [], "sites": []}
    exc.setdefault("paused", False)
    exc.setdefault("apps", [])
    exc.setdefault("sites", [])
    exc["ready"] = True
    return exc


def _sync_exceptions_to_lists(settings: dict, exc: dict) -> None:
    lists = settings.setdefault("lists", {})
    enabled_sites: list[str] = []
    if not exc.get("paused"):
        for item in exc.get("sites") or []:
            if item.get("enabled") and item.get("value"):
                v = str(item["value"]).strip().lower()
                if v and v not in enabled_sites:
                    enabled_sites.append(v)
    existing = [str(x).strip().lower() for x in (lists.get("always_direct_domains") or []) if str(x).strip()]
    for domain in enabled_sites:
        if domain not in existing:
            existing.append(domain)
    lists["always_direct_domains"] = existing


def save_exceptions(exc: dict) -> dict:
    settings = core.load_settings()
    clean = {
        "paused": bool(exc.get("paused")),
        "apps": list(exc.get("apps") or []),
        "sites": list(exc.get("sites") or []),
    }
    settings["exceptions"] = clean
    _sync_exceptions_to_lists(settings, clean)
    core.save_settings(settings)
    return clean


def _normalize_kind(kind: str) -> str:
    k = str(kind or "").strip().lower()
    if k in ("app", "apps"):
        return "apps"
    if k in ("site", "sites", "domain", "domains"):
        return "sites"
    raise ValueError("kind должен быть 'apps' или 'sites'")


def _profile_summary(server: dict, active_id: str | None) -> dict:
    proto = core.native_protocol(server)
    if not proto:
        out = server.get("outbound") or {}
        if out.get("type"):
            proto = str(out["type"])
        elif server.get("hy2"):
            proto = "Hysteria2"
        elif server.get("ss"):
            proto = "Shadowsocks"
        else:
            proto = "sing-box"
    return {
        "id": server.get("id", ""),
        "name": server.get("name", ""),
        "host": server.get("host", ""),
        "protocol": proto,
        "enabled": bool(server.get("enabled", False)),
        "active": server.get("id") == active_id,
        "role": "office" if proto == "OpenVPN" or "офис" in str(server.get("name", "")).lower() else "primary",
    }


def _live_systemd_active(unit: str) -> bool:
    try:
        r = subprocess.run(
            ["/run/current-system/sw/bin/systemctl", "is-active", "--quiet", unit],
            timeout=1.0,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def legacy_state_map() -> dict[str, bool]:
    """Read live active state of transitional systemd VPN units."""
    return {
        "awg": _live_systemd_active("hostkey-awg.service"),
        "reserve": _live_systemd_active("hostkey-reserve-tun.service"),
        "office": _live_systemd_active("hostkey-office.service"),
    }


def live_enabled_for_server(server: dict, legacy: dict[str, bool] | None = None) -> bool | None:
    """Return real systemd-backed enabled state for a known transitional profile, or None."""
    name_l = str(server.get("name") or "").lower()
    proto = core.native_protocol(server)
    state = legacy if legacy is not None else legacy_state_map()
    if proto == "OpenVPN" or "офис" in name_l:
        return bool(state.get("office", False))
    if "резерв" in name_l or server.get("host") == "185.184.120.250":
        return bool(state.get("reserve", False))
    if proto == "AmneziaWG" or "hostkey" in name_l:
        return bool(state.get("awg", False))
    return None


def build_status(sample: dict | None = None, daemon_online: bool = False) -> dict:
    data = core.load_servers()
    active_id = data.get("active")
    # Transitional read-only visibility into active system tunnels while migrating.
    legacy = legacy_state_map()
    profiles = []
    for s in (data.get("servers") or []):
        summary = _profile_summary(s, active_id)
        live = live_enabled_for_server(s, legacy)
        if live is not None:
            summary["enabled"] = live
            summary["active"] = live
        profiles.append(summary)
    settings = core.load_settings()
    options = settings.get("options") or {}
    exc = load_exceptions()

    route = (sample or {}).get("route")
    if route is None:
        route, uplink, _ = network_snapshot()
    else:
        uplink = (sample or {}).get("uplink", "")

    return {
        "version": core.APP_VERSION,
        "daemon_online": daemon_online,
        "mode": core.normalize_mode(settings.get("mode")),
        "active_id": active_id,
        "profiles": profiles,
        "kill_switch": bool(options.get("kill_switch", False)),
        "route": route,
        "uplink": uplink,
        "rates": (sample or {}).get("rates", [None, None, None, None]),
        "rtt": (sample or {}).get("rtt"),
        "probes": (sample or {}).get("probes", 0),
        "lost": (sample or {}).get("lost", 0),
        "exceptions": exc,
        "legacy_services": legacy,
        "updated_at": time.time(),
    }


# ─── IPC Server ───────────────────────────────────────────────


class ObhodIpcServer:
    """Thread-safe Unix socket server broadcasting state updates."""

    def __init__(
        self,
        path: Path | None = None,
        on_profile_toggle: Callable[[str, bool], tuple[bool, str]] | None = None,
        on_change: Callable[[str, dict[str, Any] | None], None] | None = None,
    ) -> None:
        self.path = path or socket_path()
        self.on_profile_toggle = on_profile_toggle
        self.on_change = on_change
        self._stop = threading.Event()
        self._server_sock: socket.socket | None = None
        self._subs_lock = threading.Lock()
        self._subscribers: list[socket.socket] = []
        self._sample_lock = threading.Lock()
        self._last_sample: dict = {
            "route": "", "uplink": "", "rates": [None, None, None, None],
            "rtt": None, "probes": 0, "lost": 0,
        }
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                # Check if another daemon is already listening.
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(0.5)
                probe.connect(str(self.path))
                probe.close()
                raise RuntimeError(f"IPC socket already active: {self.path}")
            except OSError:
                self.path.unlink(missing_ok=True)

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.path))
        os.chmod(self.path, 0o600)
        srv.listen(16)
        srv.settimeout(0.5)
        self._server_sock = srv

        t_accept = threading.Thread(target=self._accept_loop, name="obhod-ipc-accept", daemon=True)
        t_mon = threading.Thread(target=self._monitor_loop, name="obhod-ipc-monitor", daemon=True)
        t_accept.start()
        t_mon.start()
        self._threads.extend([t_accept, t_mon])

    def stop(self) -> None:
        self._stop.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
        with self._subs_lock:
            for conn in self._subscribers:
                try:
                    conn.close()
                except OSError:
                    pass
            self._subscribers.clear()
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

    def _snapshot(self) -> dict:
        with self._sample_lock:
            sample = dict(self._last_sample)
        return build_status(sample=sample, daemon_online=True)

    def broadcast(self, reason: str = "update") -> None:
        payload = json.dumps({"event": "status", "reason": reason, "data": self._snapshot()},
                             ensure_ascii=False) + "\n"
        raw = payload.encode("utf-8")
        dead: list[socket.socket] = []
        with self._subs_lock:
            for conn in self._subscribers:
                try:
                    conn.sendall(raw)
                except OSError:
                    dead.append(conn)
            for conn in dead:
                self._subscribers.remove(conn)
                try:
                    conn.close()
                except OSError:
                    pass

    def _monitor_loop(self) -> None:
        history: deque[float | None] = deque(maxlen=10)
        future = None
        prev_route = prev_uplink = None
        prev_time, prev_values, last_ping = 0.0, None, 0.0
        with ThreadPoolExecutor(max_workers=1) as pool:
            while not self._stop.is_set():
                now = time.monotonic()
                route, uplink, values = network_snapshot()
                if route != prev_route:
                    history.clear()
                    last_ping = 0.0
                    future = None
                if future is not None and future.done():
                    try:
                        history.append(future.result())
                    except Exception:
                        history.append(None)
                    future = None
                if route and future is None and now - last_ping >= 4.0:
                    future = pool.submit(ping_once)
                    last_ping = now
                speed = _rates(prev_values if uplink == prev_uplink else None,
                               values, now - prev_time)
                sample = {
                    "route": route,
                    "uplink": uplink,
                    "rates": speed,
                    "rtt": history[-1] if history else None,
                    "probes": len(history),
                    "lost": history.count(None),
                }
                with self._sample_lock:
                    self._last_sample = sample
                if self._subscribers:
                    self.broadcast("monitor")
                prev_route, prev_uplink, prev_time, prev_values = route, uplink, now, values
                self._stop.wait(max(0.2, now + 1.5 - time.monotonic()))

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        keep_open = False
        try:
            with conn.makefile("r", encoding="utf-8") as reader:
                for line in reader:
                    line = line.strip()
                    if not line:
                        continue
                    req = json.loads(line)
                    req_id = req.get("id")
                    cmd = str(req.get("cmd") or "")
                    args = req.get("args") or {}
                    if cmd == "subscribe":
                        resp = {"id": req_id, "ok": True, "data": self._snapshot()}
                        conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                        with self._subs_lock:
                            self._subscribers.append(conn)
                        keep_open = True
                        while not self._stop.is_set():
                            # Wait until client disconnects.
                            if not reader.readline():
                                break
                        return
                    try:
                        data = self._dispatch(cmd, args)
                        resp = {"id": req_id, "ok": True, "data": data}
                    except Exception as exc:
                        resp = {"id": req_id, "ok": False, "error": str(exc)}
                    conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        except (OSError, ValueError):
            pass
        finally:
            if keep_open:
                with self._subs_lock:
                    if conn in self._subscribers:
                        self._subscribers.remove(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _notify_change(self, reason: str, args: dict[str, Any] | None = None) -> None:
        if self.on_change:
            try:
                self.on_change(reason, args)
            except Exception:
                pass
        self.broadcast(reason)

    def _dispatch(self, cmd: str, args: dict[str, Any]) -> Any:
        if cmd == "status":
            return self._snapshot()
        if cmd == "profile.list":
            return self._snapshot()["profiles"]
        if cmd == "profile.set_active":
            pid = str(args.get("id") or "")
            core.set_active_server(pid)
            self._notify_change("profile.set_active")
            return self._snapshot()
        if cmd == "profile.toggle":
            pid = str(args.get("id") or "")
            data = core.load_servers()
            target = next((s for s in data.get("servers") or [] if s.get("id") == pid), None)
            if not target:
                raise ValueError(f"Профиль не найден: {pid}")
            new_state = (not bool(target.get("enabled"))) if "enabled" not in args else bool(args["enabled"])
            if self.on_profile_toggle:
                ok, msg = self.on_profile_toggle(pid, new_state)
                if not ok:
                    raise RuntimeError(msg or "Не удалось переключить профиль")
            else:
                target["enabled"] = new_state
                if new_state:
                    data["active"] = pid
                core.save_servers(data)
            self._notify_change("profile.toggle")
            return self._snapshot()
        if cmd == "exceptions.list":
            return load_exceptions()
        if cmd == "exceptions.set_paused":
            exc = load_exceptions()
            exc["paused"] = bool(args.get("paused"))
            save_exceptions(exc)
            self._notify_change("exceptions.set_paused", {"paused": exc["paused"]})
            return exc
        if cmd == "exceptions.toggle":
            kind = _normalize_kind(args.get("kind", ""))
            value = str(args.get("value") or "").strip().lower()
            exc = load_exceptions()
            item = next((x for x in exc[kind] if str(x.get("value", "")).strip().lower() == value), None)
            if not item:
                raise ValueError(f"Исключение не найдено: {value}")
            item["enabled"] = (not bool(item.get("enabled"))) if "enabled" not in args else bool(args["enabled"])
            save_exceptions(exc)
            self._notify_change("exceptions.toggle", {"kind": kind, "value": value, "enabled": item["enabled"]})
            return exc
        if cmd == "exceptions.add":
            kind = _normalize_kind(args.get("kind", ""))
            name = str(args.get("name") or args.get("value") or "").strip()
            value = str(args.get("value") or "").strip()
            if not value:
                raise ValueError("Пустое значение исключения")
            exc = load_exceptions()
            if any(str(x.get("value", "")).strip().lower() == value.lower() for x in exc[kind]):
                raise ValueError(f"Уже есть в списке: {value}")
            entry = {
                "name": name or value,
                "value": value,
                "enabled": True,
                "subdomains": bool(args.get("subdomains", kind == "sites")),
            }
            exc[kind].append(entry)
            save_exceptions(exc)
            self._notify_change("exceptions.add", {"kind": kind, **entry})
            return exc
        if cmd == "exceptions.remove":
            kind = _normalize_kind(args.get("kind", ""))
            value = str(args.get("value") or "").strip().lower()
            exc = load_exceptions()
            before = len(exc[kind])
            exc[kind] = [x for x in exc[kind] if str(x.get("value", "")).strip().lower() != value]
            if len(exc[kind]) == before:
                raise ValueError(f"Исключение не найдено: {value}")
            save_exceptions(exc)
            self._notify_change("exceptions.remove", {"kind": kind, "value": value})
            return exc
        if cmd == "options.set":
            key = str(args.get("key") or "")
            if key not in ("kill_switch", "autostart"):
                raise ValueError(f"Опция не поддерживается через IPC: {key}")
            settings = core.load_settings()
            opts = settings.setdefault("options", {})
            opts[key] = bool(args.get("value"))
            core.save_settings(settings)
            self._notify_change("options.set")
            return self._snapshot()
        raise ValueError(f"Неизвестная команда IPC: {cmd}")


# ─── IPC Client helper ────────────────────────────────────────


def send_request(cmd: str, args: dict[str, Any] | None = None,
                 path: Path | None = None, timeout: float = 3.0) -> dict:
    sock_p = path or socket_path()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(sock_p))
        payload = json.dumps({"id": 1, "cmd": cmd, "args": args or {}}, ensure_ascii=False) + "\n"
        s.sendall(payload.encode("utf-8"))
        with s.makefile("r", encoding="utf-8") as reader:
            line = reader.readline()
            if not line:
                raise RuntimeError("Пустой ответ от OBHOD IPC")
            return json.loads(line)
