# -*- coding: utf-8 -*-
"""GitHub Releases auto-updater for OBHOD with progress, SHA-256 verification, and auto-restart."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

import obhod_core as core

DEFAULT_REPO = "krammyy/obhod-vps"
MAX_API_BYTES = 512 * 1024
MAX_INSTALLER_BYTES = 500 * 1024 * 1024

ProgressCallback = Callable[[int, int], None]


def parse_semver(tag: str) -> tuple[int, int, int]:
    """Parse 'v3.0.1' or '3.0.1-beta-1' into (3, 0, 1)."""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_beta_version(tag: str) -> bool:
    """Return True if a version string denotes a beta build (e.g. '3.1.3-beta-1')."""
    s = str(tag or "").strip().lower()
    return bool(re.search(r"(?:^|[-_.+])beta(?:[-_.]?\d+)?(?:$)", s))


def _beta_number(tag: str) -> int:
    s = str(tag or "").strip().lower()
    m = re.search(r"(?:^|[-_.+])beta[-_.]?(\d+)(?:$)", s)
    return int(m.group(1)) if m else 0


def is_newer_version(candidate: str, current: str) -> bool:
    """Return True if candidate should be offered as an update over current.

    Rule: any beta build is treated as lagging behind ANY non-beta release,
    even when the release's numeric version is older or equal.
    """
    cur_beta = is_beta_version(current)
    cand_beta = is_beta_version(candidate)
    if cur_beta and not cand_beta:
        return True
    if not cur_beta and cand_beta:
        return False
    cand_ver = parse_semver(candidate)
    cur_ver = parse_semver(current)
    if cand_ver != cur_ver:
        return cand_ver > cur_ver
    if cur_beta and cand_beta:
        return _beta_number(candidate) > _beta_number(current)
    return False


def _pick_asset(assets: list[dict], platform: str | None = None) -> tuple[str, str, str, int, str]:
    """Return (asset_name, download_url, checksums_url, size, api_sha256) for current OS."""
    plat = platform or sys.platform
    checksums_url = ""
    candidates: list[tuple[int, str, str, int, str]] = []
    for asset in assets or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not name or not url.startswith("https://"):
            continue
        low = name.lower()
        if any(k in low for k in ("sha256", "checksum")):
            checksums_url = url
            continue
        size = 0
        try:
            size = int(asset.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        raw_digest = str(asset.get("digest") or "").strip()
        api_sha256 = ""
        if raw_digest.lower().startswith("sha256:"):
            h = raw_digest.split(":", 1)[1].strip().lower()
            if re.fullmatch(r"[a-f0-9]{64}", h):
                api_sha256 = h
        if plat == "win32":
            if low.endswith(".exe") and "setup" in low:
                candidates.append((1, name, url, size, api_sha256))
            elif low.endswith(".exe"):
                candidates.append((2, name, url, size, api_sha256))
        else:
            if low.endswith(".deb"):
                candidates.append((1, name, url, size, api_sha256))
            elif low.endswith(".appimage") or low.endswith(".tar.gz"):
                candidates.append((2, name, url, size, api_sha256))
    candidates.sort(key=lambda item: item[0])
    if candidates:
        _, name, url, size, api_sha256 = candidates[0]
        return name, url, checksums_url, size, api_sha256
    return "", "", checksums_url, 0, ""


def _fetch_checksum(checksums_url: str, asset_name: str) -> str:
    if not checksums_url or not asset_name:
        return ""
    try:
        req = urllib.request.Request(checksums_url, headers={"User-Agent": f"{core.APP_NAME}/{core.APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            text = resp.read(64 * 1024).decode("utf-8", "replace")
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == asset_name and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0]):
                return parts[0].lower()
    except Exception:
        pass
    return ""


def _read_os_release() -> dict[str, str]:
    info: dict[str, str] = {}
    p = Path("/etc/os-release")
    if not p.is_file():
        return info
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip().strip('"').strip("'").lower()
    except OSError:
        pass
    return info


def detect_install_plan(platform: str | None = None, asset_name: str = "") -> dict:
    """Determine how updates should be applied on the current platform."""
    plat = platform or sys.platform
    low = (asset_name or "").lower()
    if plat == "win32":
        if low.endswith(".exe") and "setup" in low:
            return {"mode": "windows_setup", "auto_install": True, "reason": ""}
        if low.endswith(".exe") and getattr(sys, "frozen", False):
            return {"mode": "windows_portable", "auto_install": True, "reason": ""}
        if not low:
            return {"mode": "manual", "auto_install": False, "reason": "В релизе нет подходящего установщика"}
        return {"mode": "windows_setup", "auto_install": True, "reason": ""}

    os_rel = _read_os_release()
    if os_rel.get("ID") == "nixos":
        return {
            "mode": "manual",
            "auto_install": False,
            "reason": "На NixOS автоустановка .deb недоступна — обновите пакет через конфигурацию или скачайте релиз.",
        }
    family = [os_rel.get("ID", "")] + os_rel.get("ID_LIKE", "").split()
    if "debian" in family or "ubuntu" in family:
        if low.endswith(".deb") and shutil.which("pkexec") and (shutil.which("apt") or shutil.which("dpkg")):
            return {"mode": "linux_deb", "auto_install": True, "reason": ""}
        if not low.endswith(".deb"):
            return {"mode": "manual", "auto_install": False, "reason": "В релизе нет .deb-пакета для Debian/Ubuntu"}
        return {
            "mode": "manual",
            "auto_install": False,
            "reason": "Для автоустановки .deb нужны pkexec и apt/dpkg.",
        }
    return {
        "mode": "manual",
        "auto_install": False,
        "reason": "Автоустановка поддерживается на Windows и Debian/Ubuntu. Откройте страницу релиза.",
    }


def check_for_update(
    *,
    current_version: str | None = None,
    repo: str = DEFAULT_REPO,
    platform: str | None = None,
) -> dict:
    """Query GitHub Releases API for the latest OBHOD release."""
    cur = str(current_version or core.APP_VERSION)
    cur_is_beta = is_beta_version(cur)
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": f"{core.APP_NAME}/{cur}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read(MAX_API_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"available": False, "current": cur, "latest": cur, "is_beta": cur_is_beta, "error": "Релизы пока не опубликованы"}
        return {"available": False, "current": cur, "latest": cur, "is_beta": cur_is_beta, "error": f"GitHub HTTP {exc.code}"}
    except Exception as exc:
        return {"available": False, "current": cur, "latest": cur, "is_beta": cur_is_beta, "error": f"Нет связи с GitHub: {exc}"}

    if len(raw) > MAX_API_BYTES:
        return {"available": False, "current": cur, "latest": cur, "is_beta": cur_is_beta, "error": "Ответ GitHub слишком большой"}
    data = json.loads(raw.decode("utf-8", "replace"))
    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("vV") or cur
    available = is_newer_version(latest, cur)
    asset_name, asset_url, checksums_url, asset_size, api_sha256 = _pick_asset(data.get("assets") or [], platform=platform)
    sha256 = api_sha256
    if available and not sha256 and checksums_url:
        sha256 = _fetch_checksum(checksums_url, asset_name)
    plan = detect_install_plan(platform=platform, asset_name=asset_name)
    return {
        "available": available,
        "current": cur,
        "latest": latest,
        "tag": tag,
        "is_beta": cur_is_beta,
        "url": str(data.get("html_url") or f"https://github.com/{repo}/releases"),
        "asset_name": asset_name,
        "asset_url": asset_url,
        "asset_size": asset_size,
        "sha256": sha256,
        "auto_install": bool(asset_url and plan.get("auto_install")),
        "install_mode": plan.get("mode", "manual"),
        "manual_reason": plan.get("reason", ""),
        "notes": str(data.get("body") or "")[:600],
        "error": "",
    }


def download_update(
    asset_url: str,
    dest_dir: Path,
    *,
    filename: str = "",
    expected_sha256: str = "",
    expected_size: int = 0,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """Download release asset over HTTPS with progress reporting and SHA-256 check."""
    if not asset_url.startswith("https://"):
        raise ValueError("Обновление должно загружаться только по HTTPS")
    if expected_size and expected_size > MAX_INSTALLER_BYTES:
        raise ValueError("Размер установщика превышает допустимый лимит")
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = Path(filename or asset_url.rsplit("/", 1)[-1] or "obhod-update.bin").name
    target = dest_dir / name
    tmp = dest_dir / (name + ".part")
    digest = hashlib.sha256()
    req = urllib.request.Request(asset_url, headers={"User-Agent": f"{core.APP_NAME}/{core.APP_VERSION}"})
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out:
            header_len = 0
            headers = getattr(resp, "headers", None)
            if headers is not None:
                try:
                    header_len = int(headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    header_len = 0
            total = expected_size or header_len
            if on_progress:
                on_progress(0, total)
            while chunk := resp.read(64 * 1024):
                downloaded += len(chunk)
                if downloaded > MAX_INSTALLER_BYTES:
                    raise ValueError("Загружаемый файл превышает допустимый лимит")
                digest.update(chunk)
                out.write(chunk)
                if on_progress:
                    on_progress(downloaded, total)
        if expected_sha256 and digest.hexdigest().lower() != expected_sha256.lower():
            tmp.unlink(missing_ok=True)
            raise ValueError("Контрольная сумма SHA-256 обновления не совпала")
        tmp.replace(target)
        return target
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _ps_literal(path: Path | str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _clean_pyinstaller_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a copy of env without PyInstaller parent bootstrap variables."""
    cleaned = dict(os.environ if env is None else env)
    cleaned.pop("_MEIPASS2", None)
    for key in [k for k in cleaned if k.upper().startswith("_PYI_")]:
        cleaned.pop(key, None)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mei_norm = os.path.normcase(os.path.normpath(str(meipass)))
        for path_key in ("PATH", "Path", "LD_LIBRARY_PATH"):
            raw = cleaned.get(path_key)
            if not raw:
                continue
            parts = [
                p for p in raw.split(os.pathsep)
                if p and os.path.normcase(os.path.normpath(p)) != mei_norm
            ]
            cleaned[path_key] = os.pathsep.join(parts)
    return cleaned


def windows_update_script(
    installer_path: Path,
    app_pid: int,
    app_exe: Path,
    log_file: Path,
    *,
    is_setup: bool = True,
) -> str:
    """Generate a detached PowerShell updater script that waits, installs, and relaunches OBHOD."""
    inst = _ps_literal(installer_path.resolve())
    exe = _ps_literal(app_exe.resolve())
    log = _ps_literal(log_file.resolve())
    if is_setup:
        install_block = f"""
    $arguments = @(
        '/VERYSILENT',
        '/SUPPRESSMSGBOXES',
        '/NORESTART',
        '/SP-',
        '/FORCECLOSEAPPLICATIONS',
        ('/LOG="' + $logPath + '"')
    )
    $setup = Start-Process -FilePath $installerPath -ArgumentList $arguments -Wait -PassThru
    if ($setup.ExitCode -ne 0) {{
        throw "OBHOD installer exited with code $($setup.ExitCode)"
    }}
""".strip()
    else:
        install_block = """
    Copy-Item -LiteralPath $installerPath -Destination $applicationPath -Force
""".strip()

    return f"""$ErrorActionPreference = 'Stop'
$installerPath = {inst}
$applicationPath = {exe}
$logPath = {log}

# Clear inherited PyInstaller bootstrap env vars so the updated onefile EXE
# unpacks into its own _MEI folder instead of the exiting parent's deleted one.
Remove-Item Env:_MEIPASS2 -ErrorAction SilentlyContinue
Get-ChildItem Env: -ErrorAction SilentlyContinue |
    Where-Object {{ $_.Name -like '_PYI_*' }} |
    Remove-Item -ErrorAction SilentlyContinue
if ($env:PATH) {{
    $env:PATH = (($env:PATH -split ';') | Where-Object {{ $_ -and $_ -notmatch '_MEI\\d+' }}) -join ';'
}}

try {{
    Wait-Process -Id {int(app_pid)} -Timeout 120 -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
    {install_block}
    if (-not (Test-Path -LiteralPath $applicationPath -PathType Leaf)) {{
        throw "Updated OBHOD executable was not found: $applicationPath"
    }}
    Start-Process -FilePath $applicationPath
    Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
}} catch {{
    Add-Content -LiteralPath $logPath -Value ("`r`nOBHOD updater error: " + $_.Exception.Message)
    if (Test-Path -LiteralPath $applicationPath -PathType Leaf) {{
        Start-Process -FilePath $applicationPath
    }}
}}
"""


def linux_update_script(package_path: Path, app_pid: int, relaunch_cmd: list[str]) -> str:
    """Generate a detached shell script that waits, installs the .deb via pkexec, and relaunches OBHOD."""
    import shlex
    pkg = shlex.quote(str(package_path.resolve()))
    cmd = " ".join(shlex.quote(part) for part in relaunch_cmd)
    if shutil.which("apt"):
        installer = f"pkexec apt install -y {pkg}"
    else:
        installer = f"pkexec dpkg -i {pkg}"
    return f"""#!/bin/sh
set -u
PID={int(app_pid)}
i=0
while kill -0 "$PID" 2>/dev/null && [ "$i" -lt 120 ]; do
    sleep 0.5
    i=$((i + 1))
done
{installer}
RC=$?
if [ "$RC" -eq 0 ]; then
    rm -f {pkg}
fi
unset _MEIPASS2
nohup {cmd} >/dev/null 2>&1 &
exit "$RC"
"""


def install_and_restart(
    installer_path: Path,
    *,
    is_setup: bool | None = None,
    platform: str | None = None,
    app_pid: int | None = None,
    app_exe: Path | None = None,
) -> tuple[bool, str]:
    """Spawn a detached platform updater helper that installs the update and restarts OBHOD."""
    plat = platform or sys.platform
    pid = int(app_pid or os.getpid())
    low = installer_path.name.lower()
    if is_setup is None:
        is_setup = "setup" in low or not getattr(sys, "frozen", False)

    if plat == "win32":
        exe = app_exe or Path(sys.executable)
        tmp_dir = Path(tempfile.gettempdir())
        helper = tmp_dir / f"obhod-update-helper-{pid}.ps1"
        log_file = tmp_dir / "OBHOD-update.log"
        helper.write_text(
            windows_update_script(installer_path, pid, exe, log_file, is_setup=is_setup),
            encoding="utf-8",
        )
        escaped = str(helper.resolve()).replace("'", "''")
        ps_cmd = (
            "Start-Process -FilePath 'powershell.exe' "
            f"-ArgumentList @('-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File','{escaped}') "
            "-Verb RunAs -WindowStyle Hidden"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        clean_env = _clean_pyinstaller_env()
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=creationflags,
                env=clean_env,
            )
        except Exception as exc:
            return False, f"Не удалось запустить установщик: {exc}"
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return False, f"Не удалось запустить обновление: {err or proc.returncode}"
        return True, "Установщик запущен — OBHOD перезапустится автоматически"

    if plat.startswith("linux"):
        if not low.endswith(".deb"):
            return False, "Автоустановка поддерживает только .deb-пакеты"
        plan = detect_install_plan(platform=plat, asset_name=installer_path.name)
        if not plan.get("auto_install"):
            return False, plan.get("reason") or "Автоустановка недоступна в этой системе"
        relaunch = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, *sys.argv]
        tmp_dir = Path(tempfile.gettempdir())
        helper = tmp_dir / f"obhod-update-helper-{pid}.sh"
        helper.write_text(linux_update_script(installer_path, pid, relaunch), encoding="utf-8")
        helper.chmod(0o700)
        subprocess.Popen(
            ["/bin/sh", str(helper)],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_clean_pyinstaller_env(),
        )
        return True, "Установка запущена — OBHOD перезапустится автоматически"

    return False, "Автоустановка не поддерживается на этой платформе"
