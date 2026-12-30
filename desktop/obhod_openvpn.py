"""Self-contained OpenVPN client profiles; never execute profile hooks."""
import ctypes
from ctypes import wintypes
import ipaddress
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time

MAX_CONFIG_BYTES = 256 * 1024
_BLOCKS = {'auth-user-pass', 'ca', 'cert', 'key', 'tls-auth', 'tls-crypt', 'tls-crypt-v2'}
_OPTIONS = set('client dev proto remote resolv-retry nobind persist-key persist-tun remote-cert-tls tls-client tun-mtu mssfix cipher data-ciphers data-ciphers-fallback auth reneg-sec ping ping-restart keepalive mute-replay-warnings verb route route-ipv6 route-nopull route-metric route-delay redirect-gateway dhcp-option pull-filter explicit-exit-notify connect-retry connect-retry-max connect-timeout auth-nocache key-direction verify-x509-name tls-version-min remote-random topology allow-compression disable-dco'.split())


def validate_config(text: str) -> str:
    text = text.removeprefix('\ufeff').replace('\r\n', '\n')
    if len(text.encode('utf-8')) > MAX_CONFIG_BYTES or '\r' in text or any(ord(c) < 32 and c not in '\t\n' for c in text):
        raise ValueError('Некорректный или слишком большой профиль OpenVPN.')
    seen, inline = set(), set()
    block = None
    for number, line in enumerate(text.split('\n'), 1):
        line = line.strip(' \t')
        if block:
            if line == f'</{block}>':
                block = None
            elif '<' in line or '>' in line:
                raise ValueError(f'OpenVPN: повреждён встроенный блок, строка {number}.')
            continue
        if not line or line.startswith(('#', ';')):
            continue
        tag = re.fullmatch(r'<([a-z0-9-]+)>', line)
        if tag and tag[1] in _BLOCKS and tag[1] not in inline:
            block = tag[1]; inline.add(block)
            continue
        words = line.split()
        op = words[0]
        if (op not in _OPTIONS or '\\' in line or
                (op == 'dev' and words != ['dev', 'tun']) or
                (op == 'remote-cert-tls' and words != ['remote-cert-tls', 'server'])):
            raise ValueError(f'OpenVPN: строка {number} не поддерживается. Нужен автономный клиентский профиль без скриптов и внешних файлов.')
        seen.add(op)
    if block or not {'client', 'dev', 'remote', 'remote-cert-tls'} <= seen or 'ca' not in inline:
        raise ValueError('OpenVPN: нужен клиентский TUN-профиль со встроенным CA и проверкой сертификата сервера.')
    return text


def bundle_root() -> Path:
    if not getattr(sys, 'frozen', False):
        return Path(__file__).resolve().parent / 'vendor' / 'openvpn-engine'
    root = Path(os.environ.get('ProgramW6432', os.environ.get('ProgramFiles', r'C:\Program Files')))
    return root / 'OBHOD' / 'openvpn'


def adapter_args(binary: Path) -> list[str]:
    if binary == bundle_root() / 'bin' / 'openvpn.exe':
        return ['--disable-dco', '--dev-node', 'OBHOD OpenVPN']
    return []


def driver_path() -> Path | None:
    private = bundle_root() / 'bin' / 'openvpn.exe'
    if private.is_file():
        return private
    if sys.platform != 'win32':
        import shutil
        found = shutil.which('openvpn')
        return Path(found) if found else None
    for key in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
        if root := os.environ.get(key):
            binary = Path(root) / 'OpenVPN' / 'bin' / 'openvpn.exe'
            if binary.is_file():
                return binary
    return None


_process = None
_event = None
_ready = threading.Event()
_failed = threading.Event()
_failure = ''
_runtime = None


def is_running() -> bool:
    return _process is not None and _process.poll() is None


def is_ready() -> bool:
    return is_running() and _ready.is_set()


def _read(proc):
    global _failure
    try:
        for raw in proc.stdout:
            if b'Initialization Sequence Completed' in raw:
                _ready.set()
            elif b'Inactivity timeout' in raw or b'SIGUSR1' in raw:
                _ready.clear()
            if b'AUTH_FAILED' in raw:
                _failure = 'OpenVPN: сервер отклонил учётные данные.'
                _failed.set()
            elif b'TLS Error' in raw or b'VERIFY ERROR' in raw:
                _failure = 'OpenVPN: не удалось установить TLS-соединение.'
            elif b'Options error' in raw or b'Exiting due to fatal error' in raw:
                _failed.set()
    finally:
        proc.stdout.close()


def _resolve_domains_v4(domains: list[str]) -> list[str]:
    ips: list[str] = []
    for dom in domains[:64]:
        try:
            for info in socket.getaddrinfo(dom, None, socket.AF_INET):
                cidr = f"{info[4][0]}/32"
                if cidr not in ips:
                    ips.append(cidr)
        except OSError:
            pass
    return ips


def _cidr_to_ovpn_route(cidr: str, gateway: str) -> str | None:
    try:
        net = ipaddress.ip_network(cidr, strict=False)
        if isinstance(net, ipaddress.IPv4Network):
            return f"route {net.network_address} {net.netmask} {gateway}"
    except ValueError:
        pass
    return None


def apply_routing_mode(
    config: str,
    mode: str = "vpn",
    lists: dict | None = None,
    *,
    resolve_domains: bool = False,
) -> str:
    """Return a runtime OpenVPN config adjusted for VPN / VPN- / VPN+ modes."""
    lists = lists or {}
    lines = config.split("\n")
    filtered: list[str] = []
    in_block = False
    for line in lines:
        s = line.strip(" \t")
        if re.fullmatch(r"<[a-z0-9-]+>", s):
            in_block = True
        elif re.fullmatch(r"</[a-z0-9-]+>", s):
            in_block = False
        if not in_block and s and not s.startswith(("#", ";")):
            op = s.split()[0]
            if mode in ("vpn", "vpn_minus") and op == "route-nopull":
                continue
            if mode == "vpn_plus" and op == "redirect-gateway":
                continue
        filtered.append(line)

    extra: list[str] = []
    if mode == "vpn":
        extra.append("redirect-gateway def1 bypass-dhcp")
    elif mode == "vpn_minus":
        extra.append("redirect-gateway def1 bypass-dhcp")
        excludes = list(lists.get("always_direct_cidr") or [])
        direct_domains = list(lists.get("always_direct_domains") or [])
        if direct_domains:
            if resolve_domains:
                excludes += _resolve_domains_v4(direct_domains)
            else:
                try:
                    import obhod_core as core
                    core.emit_log("OpenVPN: доменные исключения пропущены без локального DNS-резолва (используйте IP/CIDR)", "WARN")
                except Exception:
                    pass
        for cidr in dict.fromkeys(excludes):
            if r := _cidr_to_ovpn_route(cidr, "net_gateway"):
                extra.append(r)
    elif mode == "vpn_plus":
        extra.append("route-nopull")
        includes = list(lists.get("proxy_cidr") or [])
        proxy_domains = list(lists.get("proxy_domains") or [])
        if proxy_domains:
            if resolve_domains:
                includes += _resolve_domains_v4(proxy_domains)
            else:
                try:
                    import obhod_core as core
                    core.emit_log("OpenVPN: доменные правила пропущены без локального DNS-резолва (используйте IP/CIDR)", "WARN")
                except Exception:
                    pass
        for cidr in dict.fromkeys(includes):
            if r := _cidr_to_ovpn_route(cidr, "vpn_gateway"):
                extra.append(r)
    else:
        return config

    # Insert extra directives before the first inline <block> so OpenVPN parses cleanly.
    insert_at = next((i for i, l in enumerate(filtered) if re.fullmatch(r"<[a-z0-9-]+>", l.strip(" \t"))), len(filtered))
    merged = "\n".join(filtered[:insert_at] + extra + filtered[insert_at:])
    return validate_config(merged)


def start(path: Path, *, mode: str = "vpn", lists: dict | None = None) -> tuple[bool, str]:
    global _process, _event, _failure, _runtime
    binary = driver_path()
    if binary is None:
        if sys.platform != 'win32':
            return False, 'Движок OpenVPN не найден. Установите пакет openvpn в системе.'
        return False, 'Движок OpenVPN не найден. Запусти установщик OBHOD.'
    if is_running():
        return _ready.is_set(), 'OpenVPN уже запущен.'
    stop()
    try:
        with path.open('rb') as stream:
            config = validate_config(stream.read(MAX_CONFIG_BYTES + 1).decode('utf-8-sig'))
        config = apply_routing_mode(config, mode=mode, lists=lists)
        if sys.platform != 'win32':
            import shutil
            base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'obhod-vps' / 'openvpn-runtime'
            base.mkdir(parents=True, exist_ok=True)
            try:
                base.chmod(0o700)
            except OSError:
                pass
            _runtime = base / (secrets.token_hex(16) + '.ovpn')
            _runtime.write_text(config, encoding='utf-8')
            try:
                _runtime.chmod(0o600)
            except OSError:
                pass
            _ready.clear(); _failed.clear(); _failure = ''
            cmd = [str(binary), '--config', str(_runtime), '--script-security', '1', '--verb', '3', '--auth-nocache']
            if os.geteuid() != 0:
                pkexec = shutil.which('pkexec')
                if pkexec:
                    cmd = [pkexec, *cmd]
            _process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            threading.Thread(target=_read, args=(_process,), daemon=True).start()
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline and is_running() and not _failed.is_set():
                if _ready.wait(.2):
                    return True, 'OpenVPN подключён'
            message = _failure or 'OpenVPN не подключился. Проверь доступность сервера, профиль и права.'
            stop()
            return False, message
        directory = binary.parent / 'OBHOD-runtime'
        directory.mkdir(exist_ok=True)
        acl = subprocess.run([str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/icacls.exe'),
                              str(directory), '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F',
                              '*S-1-5-32-544:(OI)(CI)F'], capture_output=True, timeout=8,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        if acl.returncode:
            return False, 'Не удалось защитить рабочий профиль OpenVPN.'
        with (directory / (secrets.token_hex(16) + '.ovpn')).open('x', encoding='utf-8', newline='\n') as stream:
            _runtime = Path(stream.name)
            stream.write(config)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateEventW
        create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        create.restype = wintypes.HANDLE
        name = 'OBHOD-OpenVPN-' + secrets.token_hex(16)
        _event = create(None, True, False, name)
        if not _event:
            raise OSError()
        _ready.clear(); _failed.clear(); _failure = ''
        options = adapter_args(binary)
        env = os.environ.copy()
        if options:
            env['OPENSSL_MODULES'] = str(bundle_root() / 'ssl' / 'modules')
        _process = subprocess.Popen([str(binary), '--config', str(_runtime), *options, '--script-security', '1',
                                    '--service', name, '0', '--verb', '3', '--auth-nocache'],
                                    cwd=binary.parent, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=_read, args=(_process,), daemon=True).start()
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and is_running() and not _failed.is_set():
            if _ready.wait(.2):
                return True, 'OpenVPN подключён'
        message = _failure or 'OpenVPN не подключился. Проверь доступность сервера, профиль и драйвер.'
        stop()
        return False, message
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        stop()
        return False, 'Не удалось прочитать профиль или запустить OpenVPN.'


def stop() -> None:
    global _process, _event, _runtime
    kernel = None
    if _event and sys.platform == 'win32':
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.SetEvent.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.SetEvent(_event)
    proc = _process
    if proc is not None and proc.poll() is None:
        if sys.platform != 'win32':
            proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    if kernel is not None:
        kernel.CloseHandle(_event)
        _event = None
    _process = None
    _ready.clear()
    if _runtime is not None:
        _runtime.unlink(missing_ok=True)
        _runtime = None
