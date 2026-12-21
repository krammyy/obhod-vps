# -*- coding: utf-8 -*-
"""
Thin CLI client for OBHOD IPC ($XDG_RUNTIME_DIR/obhod.sock).

Used by the iRiS/Quickshell widget and shell scripts.
Falls back to read-only status from disk if the daemon is offline.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys

import obhod_core as core
import obhod_linux as platform_layer
import obhod_ipc as ipc

core.set_platform(platform_layer)


def _print_json(obj: object) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def _cmd_watch() -> int:
    sock_p = ipc.socket_path()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(str(sock_p))
            s.sendall(b'{"id":1,"cmd":"subscribe","args":{}}\n')
            with s.makefile("r", encoding="utf-8") as reader:
                for line in reader:
                    line = line.strip()
                    if not line:
                        continue
                    msg = json.loads(line)
                    if "data" in msg:
                        _print_json(msg["data"])
        return 0
    except OSError:
        _print_json(ipc.build_status(daemon_online=False))
        return 1


def _call(cmd: str, args: dict | None = None, *, allow_fallback: bool = False) -> int:
    try:
        resp = ipc.send_request(cmd, args or {})
        if not resp.get("ok"):
            print(resp.get("error") or "Ошибка OBHOD IPC", file=sys.stderr)
            return 1
        _print_json(resp.get("data"))
        return 0
    except OSError as exc:
        if allow_fallback and cmd == "status":
            _print_json(ipc.build_status(daemon_online=False))
            return 0
        print(f"OBHOD daemon недоступен: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="obhod-ctl")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("watch")
    sub.add_parser("profiles")

    p_toggle = sub.add_parser("toggle")
    p_toggle.add_argument("id")
    p_toggle.add_argument("--on", action="store_true")
    p_toggle.add_argument("--off", action="store_true")

    p_act = sub.add_parser("activate")
    p_act.add_argument("id")

    p_exc = sub.add_parser("exceptions")
    exc_sub = p_exc.add_subparsers(dest="exc_cmd", required=True)
    exc_sub.add_parser("list")
    p_ep = exc_sub.add_parser("pause")
    p_ep.add_argument("state", choices=("on", "off"))
    p_et = exc_sub.add_parser("toggle")
    p_et.add_argument("kind", choices=("apps", "sites"))
    p_et.add_argument("value")
    p_ea = exc_sub.add_parser("add")
    p_ea.add_argument("kind", choices=("apps", "sites"))
    p_ea.add_argument("value")
    p_ea.add_argument("--name", default="")
    p_er = exc_sub.add_parser("remove")
    p_er.add_argument("kind", choices=("apps", "sites"))
    p_er.add_argument("value")

    p_opt = sub.add_parser("option")
    p_opt.add_argument("key", choices=("kill_switch", "autostart"))
    p_opt.add_argument("value", choices=("on", "off"))

    ns = parser.parse_args()
    if ns.command == "status":
        return _call("status", allow_fallback=True)
    if ns.command == "watch":
        return _cmd_watch()
    if ns.command == "profiles":
        return _call("profile.list")
    if ns.command == "toggle":
        args = {"id": ns.id}
        if ns.on:
            args["enabled"] = True
        elif ns.off:
            args["enabled"] = False
        return _call("profile.toggle", args)
    if ns.command == "activate":
        return _call("profile.set_active", {"id": ns.id})
    if ns.command == "exceptions":
        if ns.exc_cmd == "list":
            return _call("exceptions.list")
        if ns.exc_cmd == "pause":
            return _call("exceptions.set_paused", {"paused": ns.state == "on"})
        if ns.exc_cmd == "toggle":
            return _call("exceptions.toggle", {"kind": ns.kind, "value": ns.value})
        if ns.exc_cmd == "add":
            return _call("exceptions.add", {"kind": ns.kind, "value": ns.value, "name": ns.name})
        if ns.exc_cmd == "remove":
            return _call("exceptions.remove", {"kind": ns.kind, "value": ns.value})
    if ns.command == "option":
        return _call("options.set", {"key": ns.key, "value": ns.value == "on"})
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
