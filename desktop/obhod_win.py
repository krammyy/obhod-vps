# -*- coding: utf-8 -*-
"""Windows layer: sing-box process, Wintun cleanup, browser privacy policies."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
try:
    import winreg
except ImportError:
    winreg = None  # type: ignore[assignment]
try:
    from ctypes import wintypes
except ImportError:
    wintypes = None  # type: ignore[assignment]
from pathlib import Path

import obhod_core as core

SINGBOX_EXE = "sing-box.exe"
SINGBOX_SHA256 = "C2885B15698DE614373C0A9E5BEF1C8DB5190125E339F462950134A082A6D98C"
APP_MUTEX_NAME = "Local\\OBHOD-VPS-GUI"
FONT = "Segoe UI"
FONT_MONO = "Consolas"
PRIVACY_EXTRA = " · WebRTC ограничен"
_APP_MUTEX_HANDLE = None
_SHA256_CACHE: dict[str, tuple[int, int, str]] = {}
_KS_ENABLED_BY_US: bool | None = None

_REG_DWORD = winreg.REG_DWORD if winreg else 4
_REG_SZ = winreg.REG_SZ if winreg else 1

# Browser policies are enabled only while Privacy mode is active and are restored
# to their exact previous values when the tunnel is stopped or the mode changes.
PRIVACY_POLICY_SPECS = (
    (r"SOFTWARE\Policies\Google\Chrome", "DefaultGeolocationSetting", _REG_DWORD, 2),
    (r"SOFTWARE\Policies\Google\Chrome", "WebRtcIPHandling", _REG_SZ, "disable_non_proxied_udp"),
    (r"SOFTWARE\Policies\Google\Chrome", "DnsOverHttpsMode", _REG_SZ, "off"),
    (r"SOFTWARE\Policies\Microsoft\Edge", "DefaultGeolocationSetting", _REG_DWORD, 2),
    (r"SOFTWARE\Policies\Microsoft\Edge", "WebRtcIPHandlingUrl", _REG_SZ,
     '[{"handling":"disable_non_proxied_udp","url":"*"}]'),
    (r"SOFTWARE\Policies\Microsoft\Edge", "DnsOverHttpsMode", _REG_SZ, "off"),
    (r"SOFTWARE\Policies\BraveSoftware\Brave", "DefaultGeolocationSetting", _REG_DWORD, 2),
    (r"SOFTWARE\Policies\BraveSoftware\Brave", "WebRtcIPHandling", _REG_SZ, "disable_non_proxied_udp"),
    (r"SOFTWARE\Policies\BraveSoftware\Brave", "DnsOverHttpsMode", _REG_SZ, "off"),
    (r"SOFTWARE\Policies\YandexBrowser", "DefaultGeolocationSetting", _REG_SZ, "2"),
    (r"SOFTWARE\Policies\YandexBrowser", "WebRtcIPHandling", _REG_SZ, "disable_non_proxied_udp"),
    (r"SOFTWARE\Policies\YandexBrowser", "DnsOverHttpsMode", _REG_SZ, "off"),
    (r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS", "Enabled", _REG_DWORD, 0),
    (r"SOFTWARE\Policies\Mozilla\Firefox\Permissions\Location", "BlockNewRequests", _REG_DWORD, 1),
)


def app_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OBHOD-VPS"
    base.mkdir(parents=True, exist_ok=True)
    return base


def protect_file(path: Path) -> None:
    # %LOCALAPPDATA% is already private to the user.
    pass


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


def sha256_file(path: Path) -> str:
    key = str(path)
    try:
        st = path.stat()
        cached = _SHA256_CACHE.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    except OSError:
        st = None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    result = digest.hexdigest().upper()
    if st is not None:
        _SHA256_CACHE[key] = (st.st_mtime_ns, st.st_size, result)
    return result


def bundled_singbox() -> Path | None:
    here = Path(__file__).resolve().parent
    cands = [core.resource_dir() / SINGBOX_EXE, here / "vendor" / SINGBOX_EXE, here / SINGBOX_EXE]
    for p in cands:
        if p.is_file() and p.stat().st_size > 1_000_000 and sha256_file(p) == SINGBOX_SHA256:
            return p
    return None


def ensure_singbox() -> Path:
    dest = app_dir() / SINGBOX_EXE
    old_stale = app_dir() / "sing-box.old.exe"
    if old_stale.is_file():
        try:
            old_stale.unlink()
        except OSError:
            pass
    if dest.is_file() and sha256_file(dest) == SINGBOX_SHA256:
        return dest
    src = bundled_singbox()
    if src is None:
        raise FileNotFoundError("sing-box.exe не найден в сборке")
    if dest.is_file():
        try:
            stop_singbox()
        except Exception:
            pass
        for _ in range(15):
            try:
                shutil.copy2(src, dest)
                break
            except OSError:
                time.sleep(0.15)
        else:
            # Windows allows renaming a running executable even when overwrite fails with WinError 32.
            try:
                if old_stale.is_file():
                    old_stale.unlink()
            except OSError:
                old_stale = app_dir() / f"sing-box.old.{int(time.time())}.exe"
            dest.rename(old_stale)
            shutil.copy2(src, dest)
    else:
        shutil.copy2(src, dest)
    if sha256_file(dest) != SINGBOX_SHA256:
        raise RuntimeError("Проверка целостности sing-box.exe не пройдена")
    return dest


def pid_path() -> Path:
    return app_dir() / "_obhod.pid"


def log_path() -> Path:
    return app_dir() / "_obhod.log"


def core_log_tail() -> str:
    if not log_path().is_file():
        return ""
    tail = log_path().read_text(encoding="utf-8", errors="replace")[-800:]
    return re.sub(r"\x1b\[[0-9;]*m", "", tail)


# ─── elevation / single instance ──────────────────────────────


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> None:
    exe = sys.executable
    if is_frozen():
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        params = subprocess.list2cmdline([str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    if rc <= 32:
        ctypes.windll.user32.MessageBoxW(0, f"Нужны права администратора (UAC).\nКод: {rc}", core.APP_NAME, 0x10)
        sys.exit(1)
    sys.exit(0)


def prepare_privileges() -> bool:
    """Returns False if the process was handed over to an elevated copy."""
    if not is_admin():
        relaunch_as_admin()
        return False
    return True


def acquire_single_instance() -> bool:
    global _APP_MUTEX_HANDLE
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    _APP_MUTEX_HANDLE = kernel32.CreateMutexW(None, False, APP_MUTEX_NAME)
    return kernel32.GetLastError() != 183


def fatal_box(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, text[:800], core.APP_NAME, 0x10)


# ─── processes ────────────────────────────────────────────────


def _hidden_kwargs() -> dict:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {"startupinfo": si, "creationflags": flags}


def run_hidden(args: list[str], timeout: float | None = 30) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, **_hidden_kwargs())


def system_exe(name: str) -> str:
    path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name
    if not path.is_file():
        raise FileNotFoundError(path)
    return str(path)


def process_path(pid: int) -> Path | None:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return Path(buffer.value).resolve()
    finally:
        kernel32.CloseHandle(handle)


def pid_alive(pid: int) -> bool:
    return process_path(pid) is not None


def is_our_process(pid: int) -> bool:
    try:
        expected = (app_dir() / SINGBOX_EXE).resolve()
        actual = process_path(pid)
        return bool(actual and actual == expected)
    except Exception:
        return False


def terminate_process(pid: int) -> bool:
    if not is_our_process(pid):
        return False
    PROCESS_TERMINATE = 0x0001
    SYNCHRONIZE = 0x00100000
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, pid)
    if not handle:
        return not pid_alive(pid)
    try:
        ok = bool(kernel32.TerminateProcess(handle, 0))
        if ok:
            kernel32.WaitForSingleObject(handle, 1200)
        return ok or not pid_alive(pid)
    finally:
        kernel32.CloseHandle(handle)


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_char * 260),
    ]


def find_pids_by_name(exe_name: str) -> list[int]:
    """Find PIDs without spawning tasklist/cmd."""
    TH32CS_SNAPPROCESS = 0x00000002
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
    kernel32.Process32First.restype = wintypes.BOOL
    kernel32.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
    kernel32.Process32Next.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, wintypes.HANDLE(-1).value):
        return []
    pe = PROCESSENTRY32()
    pe.dwSize = ctypes.sizeof(PROCESSENTRY32)
    pids: list[int] = []
    target = exe_name.lower().encode("ascii", "ignore")
    try:
        more = kernel32.Process32First(snap, ctypes.byref(pe))
        while more:
            if pe.szExeFile.split(b"\0", 1)[0].lower() == target:
                pids.append(int(pe.th32ProcessID))
            more = kernel32.Process32Next(snap, ctypes.byref(pe))
    finally:
        kernel32.CloseHandle(snap)
    return pids


def clear_leftovers() -> None:
    if not tun_up():
        return
    for name in (core.TUN_NAME, "obh", "obhod-tun"):
        run_hidden([system_exe("netsh.exe"), "interface", "set", "interface", f"name={name}", "admin=disabled"],
                   timeout=5)
        run_hidden([system_exe("netsh.exe"), "interface", "delete", "interface", f"name={name}"], timeout=5)


def find_running_pid() -> int | None:
    p = pid_path()
    if p.is_file():
        raw = p.read_text(encoding="ascii", errors="ignore").strip()
        if raw.isdigit():
            pid = int(raw)
            if pid_alive(pid) and is_our_process(pid):
                return pid
    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass
    return None


def _tun_up_iphlpapi() -> bool | None:
    """Fast (<1ms) Win32 IPv4 address table check via iphlpapi.GetIpAddrTable."""
    if sys.platform != "win32":
        return None
    try:
        import socket
        import struct

        target = struct.unpack("<I", socket.inet_aton(core.TUN_ADDR))[0]
        iphlpapi = ctypes.WinDLL("iphlpapi")
        iphlpapi.GetIpAddrTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.BOOL]
        iphlpapi.GetIpAddrTable.restype = wintypes.DWORD
        size = wintypes.ULONG(0)
        rc = iphlpapi.GetIpAddrTable(None, ctypes.byref(size), False)
        if rc != 122 or size.value < 4:  # ERROR_INSUFFICIENT_BUFFER
            return None
        buf = ctypes.create_string_buffer(size.value)
        rc = iphlpapi.GetIpAddrTable(buf, ctypes.byref(size), False)
        if rc != 0:
            return None
        raw = buf.raw
        count = struct.unpack_from("<I", raw, 0)[0]
        for idx in range(count):
            offset = 4 + idx * 24
            if offset + 4 > len(raw):
                break
            if struct.unpack_from("<I", raw, offset)[0] == target:
                return True
        return False
    except Exception:
        return None


def tun_up() -> bool:
    fast = _tun_up_iphlpapi()
    if fast is not None:
        return fast
    r = run_hidden([system_exe("netsh.exe"), "interface", "ip", "show", "address"], timeout=8)
    return core.TUN_ADDR in (r.stdout or "") + (r.stderr or "")


def stop_singbox() -> None:
    candidates = set(find_pids_by_name(SINGBOX_EXE))
    pid = find_running_pid()
    if pid:
        candidates.add(pid)
    if not candidates:
        try:
            pid_path().unlink(missing_ok=True)
        except Exception:
            pass
        return
    core.emit_log(f"Остановка sing-box · PID {', '.join(map(str, sorted(candidates)))}", "CMD")
    for candidate in candidates:
        terminate_process(candidate)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if not [c for c in find_pids_by_name(SINGBOX_EXE) if is_our_process(c)]:
            break
        time.sleep(0.03)
    try:
        pid_path().unlink(missing_ok=True)
    except Exception:
        pass


def launch_singbox(cfg: Path) -> bool:
    sb = ensure_singbox()
    try:
        log_path().unlink(missing_ok=True)
    except Exception:
        pass
    err = open(log_path(), "w", encoding="utf-8", errors="replace")
    try:
        proc = subprocess.Popen([str(sb), "run", "-c", str(cfg)], stdout=subprocess.DEVNULL, stderr=err,
                                **_hidden_kwargs())
    finally:
        err.close()
    pid_path().write_text(str(proc.pid), encoding="ascii")
    core.emit_log(f"sing-box запущен · PID {proc.pid}", "INFO")
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        time.sleep(0.04)
        if proc.poll() is not None:
            return False
        if tun_up() and is_our_process(proc.pid):
            core.emit_log(f"TUN {core.TUN_NAME} готов · {core.TUN_ADDR}", "OK")
            return True
    return proc.poll() is None and tun_up() and is_our_process(proc.pid)


# ─── privacy policies ─────────────────────────────────────────


def _policy_id(path: str, name: str) -> str:
    return f"{path}|{name}"


def _read_policy(path: str, name: str) -> dict:
    access = winreg.KEY_QUERY_VALUE | getattr(winreg, "KEY_WOW64_64KEY", 0)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, access) as key:
            value, value_type = winreg.QueryValueEx(key, name)
        return {"exists": True, "value": value, "type": value_type}
    except FileNotFoundError:
        return {"exists": False}


def _write_policy(path: str, name: str, value_type: int, value: object) -> None:
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | getattr(winreg, "KEY_WOW64_64KEY", 0)
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, access) as key:
        winreg.SetValueEx(key, name, 0, value_type, value)


def apply_privacy_policies() -> None:
    settings = core.load_settings()
    if settings.get("privacy_policies_active"):
        for path, name, value_type, value in PRIVACY_POLICY_SPECS:
            _write_policy(path, name, value_type, value)
        return
    backup = {_policy_id(path, name): _read_policy(path, name) for path, name, _t, _v in PRIVACY_POLICY_SPECS}
    # Persist the rollback data before touching the registry so even an
    # interrupted start can be recovered on the next launch.
    settings["privacy_policy_backup"] = backup
    settings["privacy_policies_active"] = True
    core.save_settings(settings)
    try:
        for path, name, value_type, value in PRIVACY_POLICY_SPECS:
            _write_policy(path, name, value_type, value)
    except Exception:
        restore_privacy_policies()
        raise


def restore_privacy_policies() -> None:
    settings = core.load_settings()
    if not settings.get("privacy_policies_active"):
        return
    backup = settings.get("privacy_policy_backup") or {}
    errors: list[str] = []
    for path, name, value_type, applied_value in PRIVACY_POLICY_SPECS:
        previous = backup.get(_policy_id(path, name), {"exists": False})
        try:
            current = _read_policy(path, name)
            # Do not overwrite a policy changed by an administrator while the
            # privacy mode was running.
            if current.get("exists") and (current.get("value") != applied_value or current.get("type") != value_type):
                continue
            access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | getattr(winreg, "KEY_WOW64_64KEY", 0)
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, access) as key:
                if previous.get("exists"):
                    winreg.SetValueEx(key, name, 0, int(previous["type"]), previous.get("value"))
                else:
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    if errors:
        raise RuntimeError("Не удалось восстановить политики браузера: " + "; ".join(errors))
    settings["privacy_policies_active"] = False
    settings.pop("privacy_policy_backup", None)
    core.save_settings(settings)


def privacy_policies_ok() -> bool:
    return all(
        (current := _read_policy(path, name)).get("exists")
        and current.get("type") == value_type
        and current.get("value") == value
        for path, name, value_type, value in PRIVACY_POLICY_SPECS
    )


# ─── misc ─────────────────────────────────────────────────────


def legacy_config_present() -> bool:
    """True when a pre-2.x config (direct-detour DNS, system stack, …) is on disk."""
    p = core.config_file()
    if not p.is_file():
        return False
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return True
    if "gstatic.com/generate_204" in json.dumps(old):
        return True
    servers = (old.get("dns") or {}).get("servers") or []
    has_doh = any(item.get("tag") == "doh" for item in servers)
    resolver = (old.get("route") or {}).get("default_domain_resolver")
    tun = next((i for i in (old.get("inbounds") or []) if i.get("type") == "tun"), {})
    return (not has_doh or resolver != "doh" or not str(tun.get("interface_name") or "").startswith(("vnic", "obh"))
            or tun.get("stack") == "system" or core.TUN_ADDR not in json.dumps(tun))


def ensure_icon_file() -> Path | None:
    dest = app_dir() / "obhod.ico"
    here = Path(__file__).resolve().parent
    for src in (core.resource_dir() / "obhod.ico", here / "obhod.ico"):
        if src.is_file() and src.stat().st_size > 1000:
            if not dest.is_file() or dest.read_bytes() != src.read_bytes():
                shutil.copy2(src, dest)
            return dest
    return dest if dest.is_file() else None


def set_window_icon(root) -> None:
    ico = ensure_icon_file()
    if not ico:
        return
    try:
        root.iconbitmap(default=str(ico))
    except Exception:
        try:
            root.iconbitmap(str(ico))
        except Exception:
            pass


def set_taskbar_identity() -> None:
    fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    fn.argtypes = [wintypes.LPCWSTR]
    fn("OBHOD.Client")


def ssh_key_dir() -> Path:
    path = app_dir() / "keys"
    path.mkdir(exist_ok=True)
    return path


# ─── autostart ────────────────────────────────────────────────

_AUTOSTART_TASK = "OBHOD-Autostart"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "OBHOD"


def _autostart_command() -> str:
    if is_frozen():
        return f'"{Path(sys.executable).resolve()}"'
    script = Path(sys.argv[0]).resolve()
    return f'"{Path(sys.executable).resolve()}" "{script}"'


def get_autostart() -> bool:
    try:
        res = run_hidden([system_exe("schtasks.exe"), "/Query", "/TN", _AUTOSTART_TASK], timeout=6)
        if res.returncode == 0:
            return True
    except Exception:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as key:
            val, _ = winreg.QueryValueEx(key, _RUN_VALUE)
            return bool(val)
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    if enabled:
        cmd = _autostart_command()
        if is_admin():
            res = run_hidden([
                system_exe("schtasks.exe"), "/Create", "/F",
                "/TN", _AUTOSTART_TASK,
                "/SC", "ONLOGON",
                "/RL", "HIGHEST",
                "/TR", cmd,
            ], timeout=10)
            if res.returncode == 0:
                return
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, cmd)
    else:
        try:
            run_hidden([system_exe("schtasks.exe"), "/Delete", "/F", "/TN", _AUTOSTART_TASK], timeout=8)
        except Exception:
            pass
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, _RUN_VALUE)
        except OSError:
            pass


# ─── kill switch ──────────────────────────────────────────────

_KS_RULE = "OBHOD-KillSwitch"
_KS_RULE_V6 = "OBHOD-KillSwitch-v6"
_KS_V6_RULES_ACTIVE: list[str] = []
_KS_EXEMPT_NETS = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "224.0.0.0/4",
    "240.0.0.0/4",
)


def _normalize_ks_ips(server_ip: str | list[str] | None) -> list[str]:
    if not server_ip:
        return []
    if isinstance(server_ip, str):
        val = server_ip.strip()
        return [val] if val else []
    result: list[str] = []
    for item in server_ip:
        val = str(item or "").strip()
        if val and val not in result:
            result.append(val)
    return result


def compute_kill_switch_ranges(server_ip: str | list[str] | None = None) -> list[str]:
    """Return IPv4 CIDRs covering all public internet except LAN/loopback/TUN and server_ip(s)."""
    import ipaddress

    exempt = [ipaddress.IPv4Network(cidr) for cidr in _KS_EXEMPT_NETS]
    for raw in _normalize_ks_ips(server_ip):
        try:
            addr = ipaddress.ip_address(raw)
            if isinstance(addr, ipaddress.IPv4Address):
                exempt.append(ipaddress.IPv4Network(f"{addr}/32"))
        except ValueError:
            pass
    remaining = [ipaddress.IPv4Network("0.0.0.0/0")]
    for ex in exempt:
        next_rem = []
        for net in remaining:
            if net.overlaps(ex):
                if ex.subnet_of(net):
                    next_rem.extend(net.address_exclude(ex))
            else:
                next_rem.append(net)
        remaining = next_rem
    return [str(n) for n in ipaddress.collapse_addresses(remaining)]


def compute_kill_switch_ranges_v6(server_ip: str | list[str] | None = None) -> list[str]:
    """Return IPv6 CIDRs covering public unicast (2000::/3) minus any IPv6 VPN server IPs."""
    import ipaddress

    exempt: list[ipaddress.IPv6Network] = []
    for raw in _normalize_ks_ips(server_ip):
        try:
            addr = ipaddress.ip_address(raw)
            if isinstance(addr, ipaddress.IPv6Address):
                exempt.append(ipaddress.IPv6Network(f"{addr}/128"))
        except ValueError:
            pass
    remaining = [ipaddress.IPv6Network("2000::/3")]
    for ex in exempt:
        next_rem = []
        for net in remaining:
            if net.overlaps(ex):
                if ex.subnet_of(net):
                    next_rem.extend(net.address_exclude(ex))
            else:
                next_rem.append(net)
        remaining = next_rem
    return [str(n) for n in ipaddress.collapse_addresses(remaining)]


def _chunk_cidrs(cidrs: list[str], *, max_items: int = 120, max_chars: int = 3500) -> list[list[str]]:
    """Split CIDR list into chunks that stay well below the Windows netsh.exe command-line limit."""
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_len = 0
    for cidr in cidrs:
        added_len = len(cidr) + (1 if cur else 0)
        if cur and (len(cur) >= max_items or cur_len + added_len > max_chars):
            chunks.append(cur)
            cur = [cidr]
            cur_len = len(cidr)
        else:
            cur.append(cidr)
            cur_len += added_len
    if cur:
        chunks.append(cur)
    return chunks


def _physical_ipv4_addrs() -> list[str]:
    import socket

    addrs: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith(("127.", "169.254.", "198.18.")) or ip in addrs:
                continue
            addrs.append(ip)
    except OSError:
        pass
    return addrs


def _physical_ipv6_addrs() -> list[str]:
    import ipaddress
    import socket

    addrs: list[str] = []
    tun_v6_net = ipaddress.IPv6Network("fdfe:dcba:9876::/48")
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            raw = str(info[4][0]).split("%", 1)[0]
            try:
                addr = ipaddress.IPv6Address(raw)
            except ValueError:
                continue
            if (
                addr.is_loopback
                or addr.is_link_local
                or addr.is_private
                or addr.is_multicast
                or addr.is_unspecified
                or addr in tun_v6_net
            ):
                continue
            s = str(addr)
            if s not in addrs:
                addrs.append(s)
    except OSError:
        pass
    return addrs


def kill_switch_active() -> bool:
    try:
        res = run_hidden([system_exe("netsh.exe"), "advfirewall", "firewall", "show", "rule", f"name={_KS_RULE}"], timeout=6)
        return res.returncode == 0 and _KS_RULE in (res.stdout or "")
    except Exception:
        return False


def disable_kill_switch() -> None:
    global _KS_ENABLED_BY_US
    if _KS_ENABLED_BY_US is False and not core.get_options().get("kill_switch"):
        return
    try:
        had_tracked = bool(_KS_V6_RULES_ACTIVE)
        rules_to_delete = [_KS_RULE, _KS_RULE_V6]
        for rule_name in _KS_V6_RULES_ACTIVE:
            if rule_name not in rules_to_delete:
                rules_to_delete.append(rule_name)
        for rule_name in rules_to_delete:
            run_hidden([system_exe("netsh.exe"), "advfirewall", "firewall", "delete", "rule", f"name={rule_name}"], timeout=8)
        if not had_tracked:
            for idx in range(2, 65):
                res = run_hidden(
                    [system_exe("netsh.exe"), "advfirewall", "firewall", "delete", "rule", f"name={_KS_RULE_V6}-{idx}"],
                    timeout=8,
                )
                if res.returncode != 0 or not (res.stdout or "").strip():
                    break
        _KS_V6_RULES_ACTIVE.clear()
        _KS_ENABLED_BY_US = False
    except Exception:
        pass


def enable_kill_switch(server_ip: str | list[str] | None = None) -> None:
    global _KS_ENABLED_BY_US
    if not is_admin():
        raise RuntimeError("Kill Switch требует прав администратора")
    _KS_ENABLED_BY_US = None
    disable_kill_switch()
    local_ips = _physical_ipv4_addrs()
    if not local_ips:
        raise RuntimeError("Не удалось определить локальный сетевой интерфейс для Kill Switch")
    remote_ranges = compute_kill_switch_ranges(server_ip)
    res = run_hidden([
        system_exe("netsh.exe"), "advfirewall", "firewall", "add", "rule",
        f"name={_KS_RULE}",
        "dir=out",
        "action=block",
        "profile=any",
        "enable=yes",
        f"localip={','.join(local_ips)}",
        f"remoteip={','.join(remote_ranges)}",
    ], timeout=12)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or "Ошибка Windows Firewall").strip()[:300])
    v6_ranges = compute_kill_switch_ranges_v6(server_ip)
    if v6_ranges:
        local_v6 = _physical_ipv6_addrs()
        chunks = _chunk_cidrs(v6_ranges, max_items=120, max_chars=3500)
        created_v6: list[str] = []
        for idx, chunk in enumerate(chunks):
            rule_name = _KS_RULE_V6 if idx == 0 else f"{_KS_RULE_V6}-{idx + 1}"
            cmd = [
                system_exe("netsh.exe"), "advfirewall", "firewall", "add", "rule",
                f"name={rule_name}",
                "dir=out",
                "action=block",
                "profile=any",
                "enable=yes",
            ]
            if local_v6:
                cmd.append(f"localip={','.join(local_v6)}")
            cmd.append(f"remoteip={','.join(chunk)}")
            res_v6 = run_hidden(cmd, timeout=12)
            if res_v6.returncode != 0:
                _KS_V6_RULES_ACTIVE[:] = created_v6
                _KS_ENABLED_BY_US = None
                disable_kill_switch()
                raise RuntimeError((res_v6.stderr or res_v6.stdout or "Ошибка Windows Firewall (IPv6)").strip()[:300])
            created_v6.append(rule_name)
        _KS_V6_RULES_ACTIVE[:] = created_v6
    _KS_ENABLED_BY_US = True


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.startfile(str(path))
