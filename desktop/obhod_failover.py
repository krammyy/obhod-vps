# -*- coding: utf-8 -*-
"""Parallel server latency tester and cross-engine auto-failover watchdog for OBHOD."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import time
from typing import Callable

import obhod_core as core
import obhod_net as net


def server_endpoint(server: dict) -> tuple[str, int] | None:
    """Return (host, port) for TCP latency probing, or None for native/auto-select profiles."""
    if not isinstance(server, dict) or core.native_protocol(server) or core.is_auto_select(server):
        return None
    if "outbound" in server:
        ob = server["outbound"]
        host = str(ob.get("server") or server.get("host") or "").strip()
        port = int(ob.get("server_port") or 443)
        return (host, port) if host else None
    host = str(server.get("host") or "").strip()
    if not host:
        return None
    if server.get("hy2") and server["hy2"].get("port"):
        return host, int(server["hy2"]["port"])
    if server.get("ss") and server["ss"].get("port"):
        ss_port = int(server["ss"]["port"])
        return None if ss_port == 8388 else (host, ss_port)
    return host, 443


def _native_probe_target(server: dict) -> tuple[str, int, str] | None:
    """Return (host, port, proto) for a native WireGuard/AmneziaWG/OpenVPN profile."""
    native = core.native_protocol(server)
    if not native:
        return None
    try:
        cfg_path = core.native_path(server)
        if not cfg_path.is_file():
            return None
        text = cfg_path.read_text(encoding="utf-8-sig")
    except Exception:
        return None
    if native == "AmneziaWG":
        for line in text.splitlines():
            clean = line.partition("#")[0].strip()
            if clean.lower().startswith("endpoint") and "=" in clean:
                ep = clean.partition("=")[2].strip()
                host, sep, port_s = ep.rpartition(":")
                host = host.strip("[]").strip()
                if host and sep:
                    try:
                        return host, int(port_s), "udp"
                    except ValueError:
                        return host, 0, "udp"
    elif native == "OpenVPN":
        proto = "udp"
        remote_host = ""
        remote_port = 1194
        for line in text.splitlines():
            clean = line.strip()
            if not clean or clean.startswith(("#", ";")):
                continue
            parts = clean.split()
            if len(parts) >= 2 and parts[0] == "proto":
                proto = "tcp" if parts[1].lower().startswith("tcp") else "udp"
            elif len(parts) >= 2 and parts[0] == "remote" and not remote_host:
                remote_host = parts[1]
                if len(parts) >= 3:
                    try:
                        remote_port = int(parts[2])
                    except ValueError:
                        pass
        if remote_host:
            return remote_host, remote_port, proto
    return None


def _native_internal_targets(server: dict) -> list[str]:
    """Extract internal IPv4 targets (DNS / tunnel gateway) for active native WG/AWG/OpenVPN fallback ping."""
    import ipaddress
    native = core.native_protocol(server)
    if not native:
        return []
    try:
        cfg_path = core.native_path(server)
        if not cfg_path.is_file():
            return []
        text = cfg_path.read_text(encoding="utf-8-sig")
    except Exception:
        return []

    targets: list[str] = []
    if native == "AmneziaWG":
        for line in text.splitlines():
            clean = line.partition("#")[0].strip()
            low = clean.lower()
            if low.startswith("dns") and "=" in clean:
                for item in clean.partition("=")[2].split(","):
                    item = item.strip()
                    try:
                        ip = ipaddress.IPv4Address(item)
                        if str(ip) not in targets:
                            targets.append(str(ip))
                    except ValueError:
                        continue
            elif low.startswith("address") and "=" in clean:
                for item in clean.partition("=")[2].split(","):
                    item = item.strip()
                    if ":" in item:
                        continue
                    try:
                        iface = ipaddress.IPv4Interface(item)
                        net_obj = iface.network
                        if net_obj.prefixlen <= 30:
                            gw = str(net_obj.network_address + 1)
                            if gw != str(iface.ip) and gw not in targets:
                                targets.append(gw)
                    except ValueError:
                        continue
    elif native == "OpenVPN":
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) >= 3 and parts[0] == "dhcp-option" and parts[1].upper() == "DNS":
                try:
                    ip = ipaddress.IPv4Address(parts[2])
                    if str(ip) not in targets:
                        targets.append(str(ip))
                except ValueError:
                    continue
    return targets


def _is_native_tunnel_running(server: dict) -> bool:
    native = core.native_protocol(server)
    if native == "AmneziaWG":
        try:
            import obhod_awg
            return bool(obhod_awg.is_running())
        except Exception:
            return False
    if native == "OpenVPN":
        try:
            import obhod_openvpn
            return bool(obhod_openvpn.is_running())
        except Exception:
            return False
    return False


def measure_server_latency(server: dict, timeout: float = 2.0) -> int | None:
    """Measure direct RTT in ms to the server's endpoint (TCP for sing-box/OVPN-TCP, ICMP + internal fallback for WG/AWG/OVPN-UDP)."""
    timeout_ms = max(200, int(round(float(timeout) * 1000)))
    ep = server_endpoint(server)
    if ep is not None:
        host, port = ep
        return net.tcp_ping(host, port, timeout_ms=timeout_ms, bypass_tun=True)
    native_ep = _native_probe_target(server)
    if native_ep is None:
        return None
    host, port, proto = native_ep
    if proto == "tcp" and port > 0:
        rtt = net.tcp_ping(host, port, timeout_ms=timeout_ms, bypass_tun=True)
        if rtt is not None:
            return rtt
    rtt = net.icmp_ping(host, timeout=timeout_ms)
    if rtt is not None:
        return rtt
    # Fallback when WAN ICMP is blocked on router/firewall: probe internal tunnel DNS/gateway if tunnel is active.
    if server.get("enabled") and _is_native_tunnel_running(server):
        for internal_ip in _native_internal_targets(server)[:3]:
            internal_rtt = net.icmp_ping(internal_ip, timeout=min(timeout_ms, 1200))
            if internal_rtt is not None:
                return internal_rtt
    return None


def measure_all_servers(
    servers: list[dict],
    *,
    timeout: float = 2.0,
    max_workers: int = 8,
    probe_fn: Callable[[dict, float], int | None] | None = None,
) -> dict[str, int | None]:
    """Probe all servers concurrently and return {server_id: rtt_ms | None}."""
    probe = probe_fn or measure_server_latency
    results: dict[str, int | None] = {}
    if not servers:
        return results
    workers = max(1, min(max_workers, len(servers)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(probe, srv, timeout): str(srv.get("id") or "") for srv in servers}
        for fut in as_completed(futures):
            sid = futures[fut]
            try:
                results[sid] = fut.result()
            except Exception:
                results[sid] = None
    # Populate auto-select virtual nodes with the best (lowest) live RTT from their group
    for srv in servers:
        if core.is_auto_select(srv):
            sub_url = str(srv.get("auto_select_group") or "")
            member_rtts = [
                results[str(m.get("id") or "")]
                for m in servers
                if not core.is_auto_select(m)
                and (m.get("profile_options") or {}).get("subscription_url") == sub_url
                and results.get(str(m.get("id") or "")) is not None
            ]
            results[str(srv.get("id") or "")] = min(member_rtts) if member_rtts else None
    return results


def pick_best_server(
    servers: list[dict],
    latencies: dict[str, int | None],
    *,
    mode: str = "auto_fastest",
    exclude_id: str = "",
) -> dict | None:
    """Choose the best live candidate according to 'auto_fastest' or 'failover' priority."""
    candidates = [s for s in servers if s.get("id") != exclude_id]
    if not candidates:
        return None
    if mode == "failover":
        candidates.sort(key=lambda s: int((s.get("profile_options") or {}).get("priority", 100)))
        for srv in candidates:
            rtt = latencies.get(str(srv.get("id") or ""))
            if rtt is not None:
                return srv
        return candidates[0]
    # auto_fastest: prefer lowest live RTT
    live = [
        (latencies[str(s.get("id") or "")], s)
        for s in candidates
        if latencies.get(str(s.get("id") or "")) is not None
    ]
    if live:
        live.sort(key=lambda item: item[0])
        return live[0][1]
    return None


class FailoverWatchdog:
    """Monitors active tunnel health and triggers server switch on sustained failure."""

    def __init__(
        self,
        *,
        threshold: int = 3,
        cooldown_sec: float = 60.0,
        mode: str = "failover",
        on_switch: Callable[[dict], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = max(1, int(threshold))
        self.cooldown_sec = max(5.0, float(cooldown_sec))
        self.mode = mode
        self.on_switch = on_switch
        self._clock = clock
        self._failures = 0
        self._last_switch = -1e9
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._failures = 0

    def record_sample(
        self,
        rtt: int | None,
        *,
        current_id: str,
        servers: list[dict],
        latencies: dict[str, int | None] | None = None,
    ) -> dict | None:
        """Record one health probe sample. Returns the chosen backup server if switching."""
        with self._lock:
            if rtt is not None:
                self._failures = 0
                return None
            self._failures += 1
            if self._failures < self.threshold:
                return None
            now = self._clock()
            if now - self._last_switch < self.cooldown_sec:
                return None
            if len(servers) < 2:
                return None
            if latencies is None:
                latencies = measure_all_servers(servers)
            chosen = pick_best_server(servers, latencies, mode=self.mode, exclude_id=current_id)
            if chosen is None:
                return None
            self._failures = 0
            self._last_switch = now
        if self.on_switch is not None:
            self.on_switch(chosen)
        return chosen


class PerVpnFailoverManager:
    """Tracks independent failover & auto-return state for each enabled VPN."""

    def __init__(
        self,
        *,
        threshold: int = 3,
        recover_threshold: int = 2,
        cooldown_sec: float = 30.0,
        auto_return: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = max(1, int(threshold))
        self.recover_threshold = max(1, int(recover_threshold))
        self.cooldown_sec = max(5.0, float(cooldown_sec))
        self.auto_return = bool(auto_return)
        self._clock = clock
        self._fail_counts: dict[str, int] = {}
        self._ok_counts: dict[str, int] = {}
        self._active_overrides: dict[str, str] = {}
        self._last_change: dict[str, float] = {}
        self._lock = threading.Lock()

    def overrides(self) -> dict[str, str]:
        with self._lock:
            return dict(self._active_overrides)

    def force_toggle(self, vpn_id: str, backup_id: str) -> bool:
        """Manually toggle failover for testing. Returns True if now on backup."""
        with self._lock:
            if vpn_id in self._active_overrides:
                self._active_overrides.pop(vpn_id, None)
                self._fail_counts[vpn_id] = 0
                self._ok_counts[vpn_id] = 0
                return False
            if not backup_id:
                return False
            self._active_overrides[vpn_id] = backup_id
            self._last_change[vpn_id] = self._clock()
            return True

    def record(self, vpn_id: str, rtt: int | None, *, backup_id: str) -> tuple[bool, str | None]:
        """Record a probe for vpn_id. Returns (changed, active_backup_id_or_None)."""
        with self._lock:
            now = self._clock()
            on_backup = vpn_id in self._active_overrides
            if rtt is None:
                self._ok_counts[vpn_id] = 0
                self._fail_counts[vpn_id] = self._fail_counts.get(vpn_id, 0) + 1
                if (
                    not on_backup
                    and backup_id
                    and self._fail_counts[vpn_id] >= self.threshold
                    and now - self._last_change.get(vpn_id, -1e9) >= self.cooldown_sec
                ):
                    self._active_overrides[vpn_id] = backup_id
                    self._last_change[vpn_id] = now
                    return True, backup_id
                return False, self._active_overrides.get(vpn_id)

            # Primary is alive
            self._fail_counts[vpn_id] = 0
            if on_backup and self.auto_return:
                self._ok_counts[vpn_id] = self._ok_counts.get(vpn_id, 0) + 1
                if (
                    self._ok_counts[vpn_id] >= self.recover_threshold
                    and now - self._last_change.get(vpn_id, -1e9) >= self.cooldown_sec
                ):
                    self._active_overrides.pop(vpn_id, None)
                    self._ok_counts[vpn_id] = 0
                    self._last_change[vpn_id] = now
                    return True, None
            return False, self._active_overrides.get(vpn_id)
