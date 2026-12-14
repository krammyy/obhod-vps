# -*- coding: utf-8 -*-
"""Structured diagnostic file logger for OBHOD with levels and secret redaction."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

LOG_LEVELS: dict[str, str] = {
    "minimal": "Базовый (ошибки и подключения)",
    "standard": "Стандартный (события + автодиагностика)",
    "diagnostic": "Диагностика (подробный + ядро debug)",
}

_LEVEL_WEIGHT = {
    "ERROR": 40,
    "DIAG": 35,
    "WARN": 30,
    "OK": 25,
    "CMD": 20,
    "INFO": 15,
    "NET": 10,
    "CORE": 10,
    "DEBUG": 5,
}

_MODE_MIN_WEIGHT = {
    "minimal": 25,     # ERROR, DIAG, WARN, OK
    "standard": 15,    # + CMD, INFO
    "diagnostic": 0,   # + NET, CORE, DEBUG
}

_MAX_FILE_BYTES = 10 * 1024 * 1024
_LOCK = threading.Lock()

# Redact obvious credentials if they ever appear in third-party output.
_SECRET_PATTERNS = (
    (re.compile(r"(password[\"']?\s*[:=]\s*[\"']?)([^\s,\"'}\]]+)", re.I), r"\1***"),
    (re.compile(r"([a-z0-9+.-]+://[^:\s/@]+:)([^@\s/]+)(@)", re.I), r"\1***\3"),
    (re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----).*?(-----END [A-Z ]*PRIVATE KEY-----)", re.S),
     r"\1 [REDACTED] \2"),
)


def sanitize(text: str) -> str:
    clean = re.sub(r"\x1b\[[0-9;]*m", "", str(text)).replace("\r", " ").strip()
    for pattern, repl in _SECRET_PATTERNS:
        clean = pattern.sub(repl, clean)
    return clean


def default_log_dir(app_dir: Path) -> Path:
    return app_dir / "logs"


def resolve_log_dir(configured: str, app_dir: Path) -> Path:
    raw = (configured or "").strip()
    if raw:
        return Path(raw)
    return default_log_dir(app_dir)


def current_log_file(log_dir: Path) -> Path:
    return log_dir / f"obhod-{time.strftime('%Y-%m-%d')}.log"


def should_record(event_level: str, mode: str) -> bool:
    weight = _LEVEL_WEIGHT.get(event_level.upper(), 15)
    min_weight = _MODE_MIN_WEIGHT.get(mode, 15)
    return weight >= min_weight


def write_entry(log_dir: Path, event_level: str, message: str, *, mode: str = "standard", enabled: bool = True) -> None:
    if not enabled:
        return
    lvl = event_level.upper()
    if not should_record(lvl, mode):
        return
    clean = sanitize(message)
    if not clean:
        return
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] [{lvl:<5}] {clean}\n"
    with _LOCK:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            path = current_log_file(log_dir)
            if path.is_file() and path.stat().st_size >= _MAX_FILE_BYTES:
                rotated = path.with_suffix(".prev.log")
                try:
                    rotated.unlink(missing_ok=True)
                    path.rename(rotated)
                except OSError:
                    pass
            with path.open("a", encoding="utf-8", errors="replace") as stream:
                stream.write(line)
        except OSError:
            pass
