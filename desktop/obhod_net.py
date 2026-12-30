"""Objective network monitor (TCP RTT + jitter/loss) and 4-stage VPN diagnostics."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import re
import socket
import ssl
import statistics
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

DEFAULT_TARGET = '1.1.1.1'
PROBE_ENDPOINTS: tuple[tuple[str, int], ...] = (
    ('1.1.1.1', 443),
    ('8.8.8.8', 443),
)
ICMP_ECHO_PAYLOAD = b'abcdefghijklmnopqrstuvwabcdefghi'
HTTP_PROBE_ENDPOINTS: tuple[tuple[str, int, str], ...] = (
    ('1.1.1.1', 443, 'cp.cloudflare.com'),
    ('1.0.0.1', 443, 'cp.cloudflare.com'),
)

_PROBE_LOCK = threading.Lock()
_PROBE_SOCK: socket.socket | None = None
_PROBE_EP_IDX = 0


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


def _win_physical_if_index() -> int | None:
    """Return Windows interface index of the physical default gateway (ignoring 198.18.x TUN)."""
    if sys.platform != 'win32':
        return None
    try:
        dll = C.WinDLL('iphlpapi')
        dll.GetIpForwardTable.argtypes = [C.c_void_p, C.POINTER(W.ULONG), W.BOOL]
        dll.GetIpForwardTable.restype = W.DWORD
        size = W.ULONG(0)
        rc = dll.GetIpForwardTable(None, C.byref(size), False)
        if rc != 122 or size.value < 4:  # ERROR_INSUFFICIENT_BUFFER
            return None
        buf = C.create_string_buffer(size.value)
        rc = dll.GetIpForwardTable(buf, C.byref(size), False)
        if rc != 0:
            return None
        raw = buf.raw
        count = struct.unpack_from('<I', raw, 0)[0]
        best: tuple[int, int] | None = None
        for idx in range(count):
            off = 4 + idx * 56
            if off + 40 > len(raw):
                break
            dest, mask, _pol, nexthop, if_index, _t, _p, _a, _as, metric1 = struct.unpack_from('<10I', raw, off)
            if dest != 0 or mask != 0 or if_index == 0:
                continue
            nh_ip = socket.inet_ntoa(struct.pack('<I', nexthop))
            if nh_ip.startswith(('0.', '127.', '198.18.', '169.254.')):
                continue
            if best is None or metric1 < best[0]:
                best = (metric1, if_index)
        return best[1] if best is not None else None
    except Exception:
        return None


def tcp_ping(host: str, port: int = 443, timeout_ms: int = 2000, *, bypass_tun: bool = False) -> int | None:
    """Measure real TCP handshake RTT in milliseconds (optionally bypassing Windows TUN)."""
    timeout_s = max(0.2, timeout_ms / 1000.0)
    sock = None
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            return None
        af, stype, proto, _canon, sa = infos[0]
        sock = socket.socket(af, stype, proto)
        sock.settimeout(timeout_s)
        if bypass_tun and sys.platform == 'win32' and af == socket.AF_INET:
            if_idx = _win_physical_if_index()
            if if_idx:
                try:
                    # IP_UNICAST_IF = 31 on Windows (interface index in network byte order)
                    sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack('!I', if_idx))
                except OSError:
                    pass
        started = time.perf_counter()
        sock.connect(sa)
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


def reset_tunnel_probe() -> None:
    """Close the persistent Keep-Alive telemetry socket (e.g., on VPN state change)."""
    global _PROBE_SOCK
    with _PROBE_LOCK:
        if _PROBE_SOCK is not None:
            try:
                _PROBE_SOCK.close()
            except OSError:
                pass
            _PROBE_SOCK = None


def _read_http_headers(sock: socket.socket) -> str | None:
    buf = bytearray()
    while len(buf) < 4096:
        chunk = sock.recv(1024)
        if not chunk:
            return None
        buf.extend(chunk)
        if b"\r\n\r\n" in buf:
            break
    text = buf.decode("ascii", "replace")
    return text if text.startswith("HTTP/") else None


def _send_keepalive_head(sock: socket.socket, host_header: str) -> int | None:
    global _PROBE_SOCK
    req = f"HEAD /generate_204 HTTP/1.1\r\nHost: {host_header}\r\nConnection: keep-alive\r\n\r\n".encode("ascii")
    started = time.perf_counter()
    sock.sendall(req)
    resp = _read_http_headers(sock)
    if resp is None:
        return None
    ms = max(1, round((time.perf_counter() - started) * 1000.0))
    if "connection: close" in resp.lower():
        try:
            sock.close()
        except OSError:
            pass
        with _PROBE_LOCK:
            if _PROBE_SOCK is sock:
                _PROBE_SOCK = None
    return ms


def probe_tunnel_http(timeout_ms: int = 2500) -> tuple[int | None, str]:
    """Objective 1-RTT end-to-end latency probe over persistent HTTP/1.1 Keep-Alive.

    Avoids both fake local TUN SYN-ACK (10ms) and inflated 3-RTT cold handshakes.
    """
    global _PROBE_SOCK, _PROBE_EP_IDX
    timeout_s = max(0.3, timeout_ms / 1000.0)

    # Fast path: reuse open Keep-Alive socket
    with _PROBE_LOCK:
        existing = _PROBE_SOCK
        ep_idx = _PROBE_EP_IDX
    if existing is not None:
        ip, _port, host_hdr = HTTP_PROBE_ENDPOINTS[ep_idx % len(HTTP_PROBE_ENDPOINTS)]
        try:
            existing.settimeout(timeout_s)
            ms = _send_keepalive_head(existing, host_hdr)
            if ms is not None:
                return ms, ip
        except OSError:
            pass
        reset_tunnel_probe()

    # Cold connect + 1 warmup HEAD so timed sample is pure 1-RTT
    for offset in range(len(HTTP_PROBE_ENDPOINTS)):
        idx = (ep_idx + offset) % len(HTTP_PROBE_ENDPOINTS)
        ip, port, host_hdr = HTTP_PROBE_ENDPOINTS[idx]
        raw_sock = None
        sock = None
        try:
            raw_sock = socket.create_connection((ip, port), timeout=timeout_s)
            raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            raw_sock.settimeout(timeout_s)
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(raw_sock, server_hostname=host_hdr)
            raw_sock = None
            sock.settimeout(timeout_s)
            warm = _send_keepalive_head(sock, host_hdr)
            if warm is None:
                sock.close()
                continue
            steady = _send_keepalive_head(sock, host_hdr)
            if steady is not None:
                with _PROBE_LOCK:
                    if _PROBE_SOCK is not None and _PROBE_SOCK is not sock:
                        try:
                            _PROBE_SOCK.close()
                        except OSError:
                            pass
                    _PROBE_SOCK = sock
                    _PROBE_EP_IDX = idx
                return steady, ip
            sock.close()
            return warm, ip
        except OSError:
            for s in (sock, raw_sock):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
    return None, HTTP_PROBE_ENDPOINTS[0][0]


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
        try:
            dest_ip = target
            socket.inet_aton(dest_ip)
        except OSError:
            dest_ip = socket.gethostbyname(target)
        dest = struct.unpack('<I', socket.inet_aton(dest_ip))[0]
        payload = C.create_string_buffer(ICMP_ECHO_PAYLOAD, len(ICMP_ECHO_PAYLOAD))
        reply = C.create_string_buffer(256)
        n = dll.IcmpSendEcho(handle, dest, payload, len(ICMP_ECHO_PAYLOAD), None, reply, len(reply), timeout)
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


def probe_exit_ip(timeout_s: float = 2.5) -> tuple[str | None, str | None]:
    """Fast lightweight Exit IP + country code lookup via Cloudflare trace."""
    import urllib.request
    try:
        import obhod_core as core
        ua = core.NEUTRAL_USER_AGENT
    except Exception:
        ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

    for url in ("https://1.1.1.1/cdn-cgi/trace", "https://1.0.0.1/cdn-cgi/trace"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = resp.read(2048).decode("utf-8", "replace")
            ip_val: str | None = None
            loc_val: str | None = None
            for line in body.splitlines():
                if line.startswith("ip="):
                    ip_val = line[3:].strip() or None
                elif line.startswith("loc="):
                    loc_val = line[4:].strip().upper() or None
            if ip_val:
                return ip_val, loc_val
        except Exception:
            continue
    return None, None


def get_net_bytes() -> tuple[int, int]:
    """Return cumulative (rx_bytes, tx_bytes) for active TUN or non-loopback NICs."""
    if sys.platform == "linux":
        try:
            tun_rx = tun_tx = 0
            all_rx = all_tx = 0
            with open("/proc/net/dev", encoding="utf-8", errors="ignore") as f:
                for line in f.readlines()[2:]:
                    if ":" not in line:
                        continue
                    iface, rest = line.split(":", 1)
                    iface = iface.strip()
                    parts = rest.split()
                    if len(parts) < 10 or iface == "lo":
                        continue
                    rx, tx = int(parts[0]), int(parts[8])
                    if iface.startswith(("vnic", "obh", "tun")):
                        tun_rx += rx
                        tun_tx += tx
                    else:
                        all_rx += rx
                        all_tx += tx
            if tun_rx or tun_tx:
                return tun_rx, tun_tx
            return all_rx, all_tx
        except Exception:
            return 0, 0

    if sys.platform == "win32":
        try:
            dll = C.WinDLL("iphlpapi")
            dll.GetIfTable.argtypes = [C.c_void_p, C.POINTER(W.ULONG), W.BOOL]
            dll.GetIfTable.restype = W.DWORD
            size = W.ULONG(0)
            rc = dll.GetIfTable(None, C.byref(size), False)
            if rc != 122 or size.value < 4:
                return 0, 0
            buf = C.create_string_buffer(size.value)
            rc = dll.GetIfTable(buf, C.byref(size), False)
            if rc != 0:
                return 0, 0
            raw = buf.raw
            count = struct.unpack_from("<I", raw, 0)[0]
            tun_rx = tun_tx = 0
            all_rx = all_tx = 0
            row_size = 860
            for idx in range(count):
                off = 4 + idx * row_size
                if off + row_size > len(raw):
                    break
                dw_type = struct.unpack_from("<I", raw, off + 516)[0]
                if dw_type == 24:  # IF_TYPE_SOFTWARE_LOOPBACK
                    continue
                in_oct = struct.unpack_from("<I", raw, off + 552)[0]
                out_oct = struct.unpack_from("<I", raw, off + 576)[0]
                descr_len = min(256, struct.unpack_from("<I", raw, off + 600)[0])
                descr = raw[off + 604 : off + 604 + descr_len].decode("ascii", "ignore").lower()
                if "wintun" in descr or "sing-tun" in descr or "vnic" in descr or "obh" in descr:
                    tun_rx += in_oct
                    tun_tx += out_oct
                elif dw_type in (6, 71):  # Ethernet / Wi-Fi
                    all_rx += in_oct
                    all_tx += out_oct
            if tun_rx or tun_tx:
                return tun_rx, tun_tx
            return all_rx, all_tx
        except Exception:
            return 0, 0
    return 0, 0
