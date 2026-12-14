"""Objective network monitor (TCP RTT + jitter/loss) and 4-stage VPN diagnostics."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import re
import socket
import statistics
import struct
import subprocess
import sys
import time
from dataclasses import dataclass

DEFAULT_TARGET = '1.1.1.1'
PROBE_ENDPOINTS: tuple[tuple[str, int], ...] = (
    ('1.1.1.1', 443),
    ('8.8.8.8', 443),
)


@dataclass(frozen=True)
class NetStats:
    current: int | None
    avg: int | None
    jitter: int | None
    loss: int | None
    status: str


def summarize(samples):
    """Legacy 3-tuple summary kept compatible with existing tests."""
    if not samples:
        return None, None, 'Измерение…'
    lost = samples.count(None)
    status = ('Нет ответа' if lost == len(samples) else 'Тайм-аут' if samples[-1] is None
              else 'Есть потери' if lost else 'Стабильно')
    return samples[-1], round(100 * lost / len(samples)), status


def analyze(samples: list[int | None]) -> NetStats:
    """Objective rolling metrics: current RTT, median/avg RTT, jitter, loss %, status."""
    if not samples:
        return NetStats(None, None, None, None, 'Измерение…')
    total = len(samples)
    valid = [v for v in samples if v is not None]
    lost = total - len(valid)
    loss = round(100 * lost / total)
    current = samples[-1]
    if not valid:
        return NetStats(None, None, None, 100, 'Нет сети')
    avg = round(statistics.median(valid))
    diffs = [abs(b - a) for a, b in zip(valid, valid[1:])]
    jitter = round(sum(diffs) / len(diffs)) if diffs else 0
    tail_lost = len(samples) >= 2 and samples[-1] is None and samples[-2] is None
    if tail_lost:
        status = 'Обрыв связи'
    elif current is None:
        status = 'Тайм-аут'
    elif loss >= 15 or jitter >= 80:
        status = 'Нестабильно'
    elif loss > 0:
        status = 'Есть потери'
    elif avg >= 220:
        status = 'Высокий пинг'
    else:
        status = 'Стабильно'
    return NetStats(current=current, avg=avg, jitter=jitter, loss=loss, status=status)


def tcp_ping(host: str, port: int = 443, timeout_ms: int = 2000) -> int | None:
    """Measure real TCP handshake RTT in milliseconds (works over all VPNs & direct)."""
    timeout_s = max(0.2, timeout_ms / 1000.0)
    started = time.perf_counter()
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=timeout_s)
        elapsed = (time.perf_counter() - started) * 1000.0
        return max(1, round(elapsed))
    except OSError:
        return None
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def probe_tcp(endpoints: tuple[tuple[str, int], ...] = PROBE_ENDPOINTS, timeout_ms: int = 2000) -> tuple[int | None, str]:
    """Try primary TCP endpoint, falling back to secondary to avoid single-host blips."""
    for host, port in endpoints:
        rtt = tcp_ping(host, port, timeout_ms=timeout_ms)
        if rtt is not None:
            return rtt, host
    return None, endpoints[0][0]


def ping(target: str = DEFAULT_TARGET, timeout: int = 2000) -> int | None:
    """Primary latency probe: TCP/443 handshake (accurate through TUN/VPN), ICMP fallback."""
    rtt = tcp_ping(target, 443, timeout_ms=timeout)
    if rtt is not None:
        return rtt
    if target == DEFAULT_TARGET:
        fallback = tcp_ping('8.8.8.8', 443, timeout_ms=timeout)
        if fallback is not None:
            return fallback
    return icmp_ping(target, timeout=min(timeout, 1200))


def icmp_ping(target: str, timeout: int = 1000) -> int | None:
    """Raw Windows ICMP echo (useful for local gateway diagnostics)."""
    if sys.platform != 'win32':
        return None
    dll = C.WinDLL('iphlpapi', use_last_error=True)
    dll.IcmpCreateFile.restype = W.HANDLE
    dll.IcmpCloseHandle.argtypes = [W.HANDLE]
    dll.IcmpSendEcho.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.WORD, C.c_void_p,
                                 C.c_void_p, W.DWORD, W.DWORD]
    dll.IcmpSendEcho.restype = W.DWORD
    handle = dll.IcmpCreateFile()
    if not handle or handle == C.c_void_p(-1).value:
        return None
    try:
        dest = struct.unpack('<I', socket.inet_aton(target))[0]
        payload = C.create_string_buffer(b'OBHOD')
        reply = C.create_string_buffer(256)
        n = dll.IcmpSendEcho(handle, dest, payload, 5, None, reply, len(reply), timeout)
        if n:
            _, status, milliseconds = struct.unpack_from('<III', reply)
            if not status:
                return milliseconds
        return None
    except OSError:
        return None
    finally:
        dll.IcmpCloseHandle(handle)


def default_gateway() -> str | None:
    """Best-effort Windows IPv4 default gateway detection (excluding 198.18.x TUN)."""
    if sys.platform != 'win32':
        return None
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        res = subprocess.run(
            ['route', 'print', '-4', '0.0.0.0'],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=5, creationflags=flags,
        )
        for line in (res.stdout or '').splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] == '0.0.0.0' and parts[1] == '0.0.0.0':
                gw = parts[2]
                if re.fullmatch(r'\d+\.\d+\.\d+\.\d+', gw) and not gw.startswith('198.18.'):
                    return gw
    except Exception:
        pass
    return None


def _server_endpoint(server: dict | None) -> tuple[str | None, int | None]:
    if not server:
        return None, None
    if 'outbound' in server:
        ob = server['outbound']
        return ob.get('server'), ob.get('server_port')
    if server.get('ss'):
        return server.get('host'), int(server['ss']['port'])
    if server.get('hy2'):
        return server.get('host'), int(server['hy2']['port'])
    return None, None


def run_diagnostics(server: dict | None = None, *, vpn_on: bool = False) -> dict:
    """
    Run a 4-stage network diagnostic to separate ISP/local issues from VPN issues.
    Returns dict with keys: gateway, dns_resolve, endpoint, internet, verdict, summary_lines.
    """
    lines: list[str] = []
    # Stage 1: local gateway
    gw = default_gateway()
    gw_ms = icmp_ping(gw, timeout=1000) if gw else None
    if gw:
        lines.append(f"1. Локальный шлюз ({gw}): {'ОК · ' + str(gw_ms) + ' мс' if gw_ms is not None else 'НЕТ ОТВЕТА'}")
    else:
        lines.append("1. Локальный шлюз: не определён")

    # Stage 2: DNS resolution
    dns_ok = False
    dns_ms = None
    try:
        t0 = time.perf_counter()
        socket.getaddrinfo('cloudflare.com', 443)
        dns_ms = max(1, round((time.perf_counter() - t0) * 1000))
        dns_ok = True
        lines.append(f"2. DNS-резолвинг (cloudflare.com): ОК · {dns_ms} мс")
    except OSError as exc:
        lines.append(f"2. DNS-резолвинг: ОШИБКА ({exc})")

    # Stage 3: VPN server endpoint reachability (when applicable)
    ep_host, ep_port = _server_endpoint(server)
    ep_ms = None
    ep_checked = False
    if ep_host and ep_port:
        ep_checked = True
        ep_ms = tcp_ping(ep_host, int(ep_port), timeout_ms=2500)
        lines.append(
            f"3. Сервер VPN ({ep_host}:{ep_port}): "
            + (f"ОК · {ep_ms} мс" if ep_ms is not None else "НЕТ ОТВЕТА (TCP)")
        )
    else:
        lines.append("3. Сервер VPN: профиль без TCP-проверки или не выбран")

    # Stage 4: External HTTPS/TCP reachability (through VPN if connected, else ISP)
    cf_ms = tcp_ping('1.1.1.1', 443, timeout_ms=2500)
    gg_ms = tcp_ping('8.8.8.8', 443, timeout_ms=2500)
    inet_ok = cf_ms is not None or gg_ms is not None
    lines.append(
        f"4. Внешняя сеть ({'через VPN' if vpn_on else 'напрямую'}): "
        f"1.1.1.1={f'{cf_ms} мс' if cf_ms is not None else 'тайм-аут'}, "
        f"8.8.8.8={f'{gg_ms} мс' if gg_ms is not None else 'тайм-аут'}"
    )

    # Clear verdict
    if gw and gw_ms is None and not inet_ok:
        verdict = "ПРОБЛЕМА В ЛОКАЛЬНОЙ СЕТИ (нет ответа от роутера/шлюза — проверь Wi-Fi/кабель)"
    elif not vpn_on and not inet_ok:
        verdict = "ПРОБЛЕМА У ПРОВАЙДЕРА (нет доступа в интернет без VPN)"
    elif vpn_on and not inet_ok and ep_checked and ep_ms is not None:
        verdict = "ПРОБЛЕМА НА СТОРОНЕ VPN (сервер доступен, но туннель не пропускает трафик — смени профиль/протокол)"
    elif vpn_on and not inet_ok and ep_checked and ep_ms is None:
        verdict = "ПРОБЛЕМА С ДОСТУПОМ К VPN-СЕРВЕРУ (сервер лежит или блокируется провайдером)"
    elif vpn_on and not inet_ok:
        verdict = "ПРОБЛЕМА В VPN-ТУННЕЛЕ (внешняя сеть не отвечает при активном VPN — проверь без VPN)"
    elif inet_ok and not dns_ok:
        verdict = "ПРОБЛЕМА С DNS (IP доступны, но домены не резолвятся — проверь DoH в настройках)"
    elif inet_ok and (cf_ms or gg_ms or 0) > 250:
        verdict = "ДЕГРАДАЦИЯ КАНАЛА (высокая задержка >250 мс — возможна перегрузка VPN-сервера или маршрута)"
    else:
        verdict = "СЕТЬ И VPN РАБОТАЮТ ШТАТНО"

    lines.append(f"ВЕРДИКТ: {verdict}")
    return {
        'gateway': (gw, gw_ms),
        'dns': (dns_ok, dns_ms),
        'endpoint': (ep_host, ep_port, ep_ms),
        'internet': (cf_ms, gg_ms),
        'verdict': verdict,
        'summary_lines': lines,
    }
