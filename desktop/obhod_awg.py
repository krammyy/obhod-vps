"""Non-GUI Windows backend for OBHOD's managed AmneziaWG tunnel."""

import base64
import binascii
import ctypes
import hashlib
import ipaddress
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path


MAX_CONFIG_BYTES = 64 * 1024
_INVALID = "Invalid AmneziaWG configuration."
_INTERFACE = frozenset("privatekey address dns mtu listenport jc jmin jmax s1 s2 h1 h2 h3 h4".split())
_PEER = frozenset("publickey presharedkey endpoint allowedips persistentkeepalive".split())
_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


def _decimal(value: str, minimum: int, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]{1,10}", value) or not minimum <= int(value) <= maximum:
        raise ValueError
    return int(value)


def _host(value: str) -> None:
    if len(value.rstrip(".")) > 253 or not all(_LABEL.fullmatch(label) for label in value.removesuffix(".").split(".")):
        raise ValueError
    if re.fullmatch(r"[0-9.]+", value):
        ipaddress.IPv4Address(value)


def _ip(value: str):
    if "%" in value:
        raise ValueError
    return ipaddress.ip_address(value)


def _validate_value(key: str, value: str) -> None:
    if key in {"privatekey", "publickey", "presharedkey"}:
        raw = base64.b64decode(value, validate=True)
        if len(raw) != 32 or not any(raw) or base64.b64encode(raw).decode("ascii") != value:
            raise ValueError
    elif key in {"address", "allowedips", "dns"}:
        for item in map(str.strip, value.split(",")):
            if key == "dns":
                if ":" in item:
                    _ip(item)
                else:
                    _host(item)
            else:
                host, slash, prefix = item.partition("/")
                addr = _ip(host)
                if slash:
                    bits = 32 if getattr(addr, "ipv4_mapped", None) else addr.max_prefixlen
                    _decimal(prefix, 0, bits)
    elif key == "endpoint":
        host, sep, port = value.rpartition(":")
        if not sep:
            raise ValueError
        _decimal(port, 1, 65535)
        if host.startswith("[") and host.endswith("]") and ":" in host:
            _ip(host[1:-1])
        else:
            _host(host)
    elif key in {"h1", "h2", "h3", "h4"}:
        _decimal(value, 0, 0xffffffff)
    elif key == "listenport":
        _decimal(value, 1, 65535)
    elif key != "persistentkeepalive" or value.lower() != "off":
        _decimal(value, 576 if key == "mtu" else 0, 65535)


def _parse(text: str) -> None:
    if len(text) > MAX_CONFIG_BYTES or len(text.encode("utf-8")) > MAX_CONFIG_BYTES:
        raise ValueError
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    if "\r" in text or "\0" in text:
        raise ValueError
    interface: dict[str, str] = {}
    peer: dict[str, str] = {}
    fields = None
    for raw in text.split("\n"):
        line = raw.partition("#")[0].strip(" \t")
        if not line:
            continue
        if not re.fullmatch(r"[\t\x20-\x7e]+", line):
            raise ValueError
        if line.lower() == "[interface]" and fields is None:
            fields, allowed = interface, _INTERFACE
        elif line.lower() == "[peer]" and fields is interface:
            fields, allowed = peer, _PEER
        else:
            key, eq, value = line.partition("=")
            key, value = key.strip().lower(), value.strip()
            if fields is None or not eq or not value or key not in allowed or key in fields:
                raise ValueError
            _validate_value(key, value)
            fields[key] = value
    if not {"privatekey", "address"} <= interface.keys() or not {"publickey", "endpoint", "allowedips"} <= peer.keys():
        raise ValueError
    junk = interface.keys() & {"jc", "jmin", "jmax"}
    if junk and (len(junk) != 3 or int(interface["jmin"]) > int(interface["jmax"])):
        raise ValueError
    headers = [int(interface[key]) for key in ("h1", "h2", "h3", "h4") if key in interface]
    if headers and (len(headers) != 4 or len(set(headers)) != 4):
        raise ValueError


def validate_config(text: str) -> None:
    """Validate the single-peer legacy schema, returning no config or field data."""
    if isinstance(text, str):
        try:
            _parse(text)
            return
        except (ValueError, binascii.Error):
            pass
    # Do not attach parser exceptions: some include the rejected value.
    raise ValueError(_INVALID) from None


_PREFIX = "AmneziaWGTunnel$OBHOD"
_MSI = "amneziawg-amd64-3.1.0.msi"
_MSI_HASH = "a1b48ea8699cd347832a3691d832004574ef8ad65bcf887611ac8acb99b7de8b"


def _exe() -> Path:
    return Path(os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", r"C:\Program Files"))) / "AmneziaWG" / "amneziawg.exe"


_LINUX_IFACE = "vnicwg"


def _linux_conf_path() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    runtime_dir = base / "obhod-vps" / "awg-runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    try:
        runtime_dir.chmod(0o700)
    except OSError:
        pass
    return runtime_dir / f"{_LINUX_IFACE}.conf"


def _write_private_file(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except Exception:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _linux_quick() -> str | None:
    import shutil
    return shutil.which("awg-quick") or shutil.which("wg-quick")


def driver_available() -> bool:
    if sys.platform != "win32":
        return bool(_linux_quick())
    return _exe().is_file()


def _run(*args, timeout=30):
    kwargs = {"timeout": timeout, "capture_output": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(args, **kwargs)


def _system(name: str) -> str:
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name)


def _state() -> int:
    if sys.platform != "win32":
        return 4 if Path(f"/sys/class/net/{_LINUX_IFACE}").exists() else 0
    try:
        result = _run(_system("sc.exe"), "query", _PREFIX, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return 0
    if result.returncode:
        return 0
    # sc prints service type first, state second, then numeric exit codes.
    values = re.findall(rb"(?m)^\s*[^:\r\n]+:\s+(\d+)\b", result.stdout)
    return int(values[1]) if len(values) >= 2 else 0


def is_running() -> bool:
    return _state() in (2, 3, 4, 5, 6, 7)


def _install():
    from obhod_core import resource_dir

    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Запусти OBHOD с правами администратора.")
    source = resource_dir() / _MSI
    if not source.is_file():
        source = Path(__file__).resolve().parent / "vendor" / _MSI
    if not source.is_file():
        raise RuntimeError("Установщик AmneziaWG отсутствует в сборке.")
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != _MSI_HASH:
        raise RuntimeError("Контрольная сумма установщика AmneziaWG не совпала.")
    with tempfile.TemporaryDirectory(prefix="obhod-awg-") as temp:
        installer = Path(temp) / _MSI
        installer.write_bytes(data)
        result = _run(_system("msiexec.exe"), "/i", str(installer), "/qn", "/norestart", "DO_NOT_LAUNCH=1", timeout=180)
    if result.returncode in (1641, 3010):
        raise RuntimeError("AmneziaWG установлен. Перезагрузи компьютер и подключись снова.")
    if result.returncode or not _exe().is_file():
        raise RuntimeError(f"Не удалось установить AmneziaWG (MSI: {result.returncode}).")


def stop():
    if sys.platform != "win32":
        import shutil
        quick = _linux_quick()
        conf_path = _linux_conf_path()
        if quick and _state():
            cmd = [quick, "down", str(conf_path) if conf_path.is_file() else _LINUX_IFACE]
            if os.geteuid() != 0 and (pk := shutil.which("pkexec")):
                cmd = [pk, *cmd]
            _run(*cmd, timeout=25)
        try:
            conf_path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    if not _state():
        return
    try:
        _run(str(_exe()), "/uninstalltunnelservice", "OBHOD", timeout=25)
        for _ in range(20):
            if not _state():
                return
            time.sleep(.25)
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError("Не удалось удалить службу туннеля OBHOD.")


def _runtime() -> Path:
    # The SYSTEM service must not load a config writable by an unelevated user.
    directory = _exe().parent / "OBHOD-tunnel"
    directory.mkdir(exist_ok=True)
    result = _run(_system("icacls.exe"), str(directory), "/inheritance:r", "/grant:r",
                  "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F")
    if result.returncode:
        raise RuntimeError("Не удалось защитить рабочий профиль AmneziaWG.")
    return directory / "OBHOD.conf"


def _resolve_domains_v4(domains: list[str]) -> list[str]:
    """Best-effort IPv4 resolution for routing rules (bounded & non-fatal)."""
    import socket
    ips: list[str] = []
    for dom in domains[:64]:
        try:
            for info in socket.getaddrinfo(dom, None, socket.AF_INET):
                ip = info[4][0]
                cidr = f"{ip}/32"
                if cidr not in ips:
                    ips.append(cidr)
        except OSError:
            pass
    return ips


def _subtract_ipv4_cidrs(excludes: list[str]) -> list[str]:
    """Return IPv4 CIDRs covering 0.0.0.0/0 minus all excluded IPv4 networks."""
    ex_nets = []
    for item in excludes:
        try:
            net = ipaddress.ip_network(item, strict=False)
            if isinstance(net, ipaddress.IPv4Network):
                ex_nets.append(net)
        except ValueError:
            pass
    remaining = [ipaddress.IPv4Network("0.0.0.0/0")]
    for ex in ex_nets:
        next_rem = []
        for net in remaining:
            if net.overlaps(ex):
                if ex.subnet_of(net):
                    next_rem.extend(net.address_exclude(ex))
            else:
                next_rem.append(net)
        remaining = next_rem
    return [str(n) for n in ipaddress.collapse_addresses(remaining)]


_AWG_OBFS_KEYS = frozenset("jc jmin jmax s1 s2 h1 h2 h3 h4".split())


def is_amneziawg_obfuscated(text: str) -> bool:
    """Return True if the config contains AmneziaWG obfuscation parameters (Jc/Jmin/S1/H1..H4)."""
    in_iface = False
    for line in text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n"):
        stripped = line.partition("#")[0].strip().lower()
        if stripped == "[interface]":
            in_iface = True
        elif stripped.startswith("[") and stripped.endswith("]"):
            in_iface = False
        elif in_iface and "=" in stripped:
            key = stripped.partition("=")[0].strip()
            if key in _AWG_OBFS_KEYS:
                return True
    return False


def _is_full_tunnel_allowed_ips(text: str) -> bool:
    """Return True if the config's [Peer] AllowedIPs routes all IPv4 traffic (0.0.0.0/0 or /1 split)."""
    in_peer = False
    for line in text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n"):
        stripped = line.partition("#")[0].strip().lower()
        if stripped == "[peer]":
            in_peer = True
        elif stripped.startswith("[") and stripped.endswith("]"):
            in_peer = False
        elif in_peer and stripped.startswith("allowedips") and "=" in stripped:
            _, _, val = stripped.partition("=")
            items = {part.strip() for part in val.split(",") if part.strip()}
            return "0.0.0.0/0" in items or {"0.0.0.0/1", "128.0.0.0/1"} <= items
    return True


def apply_routing_mode(
    text: str,
    mode: str = "vpn",
    lists: dict | None = None,
    *,
    kill_switch: bool = False,
    resolve_domains: bool = False,
) -> str:
    """Return a runtime AmneziaWG config with AllowedIPs adjusted for VPN / VPN- / VPN+."""
    lists = lists or {}
    if mode == "vpn":
        if not kill_switch and not _is_full_tunnel_allowed_ips(text):
            return text  # Preserve corporate/office split-tunnel AllowedIPs!
        new_allowed = "0.0.0.0/0" if kill_switch else "0.0.0.0/1, 128.0.0.0/1"
    elif mode == "vpn_plus":
        cidrs = [c for c in (lists.get("proxy_cidr") or []) if ":" not in c]
        proxy_domains = list(lists.get("proxy_domains") or [])
        if proxy_domains:
            if resolve_domains:
                cidrs += _resolve_domains_v4(proxy_domains)
            else:
                try:
                    import obhod_core as core
                    core.emit_log("AmneziaWG: доменные правила пропущены без локального DNS-резолва (используйте IP/CIDR)", "WARN")
                except Exception:
                    pass
        unique = list(dict.fromkeys(cidrs))
        if not unique:
            return text  # Keep original AllowedIPs when VPN+ list is empty.
        new_allowed = ", ".join(unique)
    elif mode == "vpn_minus":
        excludes = [
            "0.0.0.0/8", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16",
            "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4",
        ]
        excludes += [c for c in (lists.get("always_direct_cidr") or []) if ":" not in c]
        direct_domains = list(lists.get("always_direct_domains") or [])
        if direct_domains:
            if resolve_domains:
                excludes += _resolve_domains_v4(direct_domains)
            else:
                try:
                    import obhod_core as core
                    core.emit_log("AmneziaWG: доменные исключения пропущены без локального DNS-резолва (используйте IP/CIDR)", "WARN")
                except Exception:
                    pass
        cidrs = _subtract_ipv4_cidrs(excludes)
        if not cidrs:
            return text
        new_allowed = ", ".join(cidrs)
    else:
        return text

    out_lines = []
    in_peer = False
    replaced = False
    for line in text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n"):
        stripped = line.partition("#")[0].strip().lower()
        if stripped == "[peer]":
            in_peer = True
        elif stripped.startswith("[") and stripped.endswith("]"):
            in_peer = False
        if in_peer and stripped.startswith("allowedips") and "=" in stripped:
            out_lines.append(f"AllowedIPs = {new_allowed}")
            replaced = True
        else:
            out_lines.append(line)
    result = "\n".join(out_lines)
    if replaced:
        validate_config(result)
        return result
    return text


def start(source: Path, *, mode: str = "vpn", lists: dict | None = None, kill_switch: bool = False) -> tuple[bool, str]:
    try:
        text = source.read_text(encoding="utf-8-sig")
        validate_config(text)
        text = apply_routing_mode(text, mode=mode, lists=lists, kill_switch=kill_switch)
        if sys.platform != "win32":
            import shutil
            quick = _linux_quick()
            if not quick:
                return False, "Не найден awg-quick или wg-quick. Установите amneziawg-tools или wireguard-tools."
            stop()
            conf_path = _linux_conf_path()
            _write_private_file(conf_path, text)
            cmd = [quick, "up", str(conf_path)]
            if os.geteuid() != 0 and (pk := shutil.which("pkexec")):
                cmd = [pk, *cmd]
            result = _run(*cmd, timeout=30)
            if not result.returncode and _state() == 4:
                return True, "Туннель AmneziaWG запущен"
            stop()
            return False, "Не удалось запустить AmneziaWG на Linux. Проверь профиль и права."
        if not _exe().is_file():
            _install()
        stop()
        runtime = _runtime()
        scratch = runtime.with_suffix(".tmp")
        scratch.write_text(text, encoding="utf-8")
        scratch.replace(runtime)
        result = _run(str(_exe()), "/installtunnelservice", str(runtime), timeout=30)
        if not result.returncode:
            for _ in range(36):
                if _state() == 4:
                    result = _run(_system("sc.exe"), "config", _PREFIX, "start=", "demand", timeout=8)
                    if result.returncode:
                        stop()
                        return False, "Не удалось отключить автозапуск службы OBHOD."
                    return True, "Служба AmneziaWG запущена"
                time.sleep(.25)
        stop()
        return False, "Не удалось запустить туннель AmneziaWG. Проверь профиль и права администратора."
    except RuntimeError as exc:
        return False, str(exc)
    except (OSError, ValueError, subprocess.SubprocessError):
        if _state():
            try:
                stop()
            except RuntimeError:
                return False, "Сбой запуска AmneziaWG; проверь службу OBHOD."
        return False, "Не удалось прочитать профиль или запустить AmneziaWG."
