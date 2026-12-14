# -*- coding: utf-8 -*-
"""GitHub Releases auto-updater for OBHOD (with optional SHA-256 verification)."""
from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import obhod_core as core

DEFAULT_REPO = "krammyy/obhod-vps"
MAX_API_BYTES = 512 * 1024


def parse_semver(tag: str) -> tuple[int, int, int]:
    """Parse 'v3.0.1' or '3.0.1-beta' into (3, 0, 1)."""
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _pick_asset(assets: list[dict], platform: str | None = None) -> tuple[str, str, str]:
    """Return (asset_name, download_url, checksums_url) for current OS."""
    plat = platform or sys.platform
    checksums_url = ""
    candidates: list[tuple[int, str, str]] = []
    for asset in assets or []:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not name or not url.startswith("https://"):
            continue
        low = name.lower()
        if any(k in low for k in ("sha256", "checksum")):
            checksums_url = url
            continue
        if plat == "win32":
            if low.endswith(".exe") and "setup" in low:
                candidates.append((1, name, url))
            elif low.endswith(".exe"):
                candidates.append((2, name, url))
        else:
            if low.endswith(".deb"):
                candidates.append((1, name, url))
            elif low.endswith(".appimage") or low.endswith(".tar.gz"):
                candidates.append((2, name, url))
    candidates.sort(key=lambda item: item[0])
    if candidates:
        return candidates[0][1], candidates[0][2], checksums_url
    return "", "", checksums_url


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


def check_for_update(
    *,
    current_version: str | None = None,
    repo: str = DEFAULT_REPO,
    platform: str | None = None,
) -> dict:
    """Query GitHub Releases API for the latest OBHOD release."""
    cur = str(current_version or core.APP_VERSION)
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
            return {"available": False, "current": cur, "latest": cur, "error": "Релизы пока не опубликованы"}
        return {"available": False, "current": cur, "latest": cur, "error": f"GitHub HTTP {exc.code}"}
    except Exception as exc:
        return {"available": False, "current": cur, "latest": cur, "error": f"Нет связи с GitHub: {exc}"}

    if len(raw) > MAX_API_BYTES:
        return {"available": False, "current": cur, "latest": cur, "error": "Ответ GitHub слишком большой"}
    data = json.loads(raw.decode("utf-8", "replace"))
    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("vV") or cur
    available = parse_semver(latest) > parse_semver(cur)
    asset_name, asset_url, checksums_url = _pick_asset(data.get("assets") or [], platform=platform)
    sha256 = _fetch_checksum(checksums_url, asset_name) if available and checksums_url else ""
    return {
        "available": available,
        "current": cur,
        "latest": latest,
        "tag": tag,
        "url": str(data.get("html_url") or f"https://github.com/{repo}/releases"),
        "asset_name": asset_name,
        "asset_url": asset_url,
        "sha256": sha256,
        "notes": str(data.get("body") or "")[:600],
        "error": "",
    }


def download_update(asset_url: str, dest_dir: Path, *, filename: str = "", expected_sha256: str = "") -> Path:
    """Download release asset over HTTPS and verify SHA-256 if provided."""
    if not asset_url.startswith("https://"):
        raise ValueError("Обновление должно загружаться только по HTTPS")
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = Path(filename or asset_url.rsplit("/", 1)[-1] or "obhod-update.bin").name
    target = dest_dir / name
    tmp = dest_dir / (name + ".part")
    digest = hashlib.sha256()
    req = urllib.request.Request(asset_url, headers={"User-Agent": f"{core.APP_NAME}/{core.APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as out:
            while chunk := resp.read(64 * 1024):
                digest.update(chunk)
                out.write(chunk)
        if expected_sha256 and digest.hexdigest().lower() != expected_sha256.lower():
            tmp.unlink(missing_ok=True)
            raise ValueError("Контрольная сумма SHA-256 обновления не совпала")
        tmp.replace(target)
        return target
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
