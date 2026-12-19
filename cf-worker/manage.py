#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CLI helper for managing OBHOD office subscriptions on the Cloudflare Worker.

Set env vars (or create .env.local next to this script):
  OBHOD_SUBS_URL=https://obhod-subs.<subdomain>.workers.dev
  OBHOD_ADMIN_TOKEN=<secret>

Examples:
  python3 manage.py users
  python3 manage.py add-user "Иван"
  python3 manage.py add-profile --shared --id temp-hy2 --name "Временный Hy2" --uri "hysteria2://..."
  python3 manage.py add-profile --user <token> --id user-awg --name "Офис AWG" --awg ./user.conf
  python3 manage.py add-profile --user <token> --id office-ovpn --name "Офис OpenVPN" --ovpn ./office.ovpn
  python3 manage.py rm-profile --shared --id temp-hy2
  python3 manage.py revoke-user <token>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _load_env() -> tuple[str, str]:
    env_file = Path(__file__).resolve().parent / ".env.local"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    base_url = os.environ.get("OBHOD_SUBS_URL", "").rstrip("/")
    token = os.environ.get("OBHOD_ADMIN_TOKEN", "")
    if not base_url or not token:
        sys.exit("Set OBHOD_SUBS_URL and OBHOD_ADMIN_TOKEN (or put them in cf-worker/.env.local)")
    return base_url, token


def _api(method: str, path: str, body: dict | None = None) -> dict:
    base_url, token = _load_env()
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base_url + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "obhod-manage/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", "replace")
        sys.exit(f"HTTP {exc.code}: {err_body}")


def main() -> None:
    p = argparse.ArgumentParser(description="Manage OBHOD office subscriptions")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("users", help="List all employee subscription links")
    sub.add_parser("shared", help="Show shared pool config")

    au = sub.add_parser("add-user", help="Create a new employee subscription link")
    au.add_argument("name", help="Employee display name")
    au.add_argument("--no-shared", action="store_true", help="Do not include shared office profiles")

    ru = sub.add_parser("revoke-user", help="Delete/revoke an employee link")
    ru.add_argument("token", help="Employee token")

    ap = sub.add_parser("add-profile", help="Add/update a VPN profile (shared or per-user)")
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--shared", action="store_true")
    target.add_argument("--user", help="Employee token")
    ap.add_argument("--id", required=True, help="Stable profile ID (e.g. office-hy2, user-awg)")
    ap.add_argument("--name", required=True, help="Display name in OBHOD")
    ap.add_argument("--priority", type=int, default=100)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--uri", help="VPN URI (vless://, hysteria2://, ss://, trojan://)")
    src.add_argument("--awg", help="Path to AmneziaWG/WireGuard .conf file")
    src.add_argument("--ovpn", help="Path to OpenVPN .ovpn file")

    rp = sub.add_parser("rm-profile", help="Remove a VPN profile by ID")
    rtarget = rp.add_mutually_exclusive_group(required=True)
    rtarget.add_argument("--shared", action="store_true")
    rtarget.add_argument("--user", help="Employee token")
    rp.add_argument("--id", required=True)

    args = p.parse_args()

    if args.cmd == "users":
        print(json.dumps(_api("GET", "/admin/users"), ensure_ascii=False, indent=2))
    elif args.cmd == "shared":
        print(json.dumps(_api("GET", "/admin/shared"), ensure_ascii=False, indent=2))
    elif args.cmd == "add-user":
        res = _api("POST", "/admin/users", {"name": args.name, "include_shared": not args.no_shared})
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "revoke-user":
        print(json.dumps(_api("DELETE", f"/admin/users/{args.token}"), ensure_ascii=False, indent=2))
    elif args.cmd == "add-profile":
        profile: dict = {"id": args.id, "name": args.name, "priority": args.priority}
        if args.uri:
            profile.update({"type": "uri", "uri": args.uri})
        elif args.awg:
            profile.update({"type": "amneziawg", "config": Path(args.awg).read_text(encoding="utf-8-sig")})
        elif args.ovpn:
            profile.update({"type": "openvpn", "config": Path(args.ovpn).read_text(encoding="utf-8-sig")})

        if args.shared:
            cur = _api("GET", "/admin/shared")
            profs = [x for x in (cur.get("profiles") or []) if not (isinstance(x, dict) and x.get("id") == args.id)]
            profs.append(profile)
            cur["profiles"] = profs
            print(json.dumps(_api("PUT", "/admin/shared", cur), ensure_ascii=False, indent=2))
        else:
            cur = _api("GET", f"/admin/users/{args.user}")["user"]
            profs = [x for x in (cur.get("profiles") or []) if not (isinstance(x, dict) and x.get("id") == args.id)]
            profs.append(profile)
            cur["profiles"] = profs
            print(json.dumps(_api("PUT", f"/admin/users/{args.user}", cur), ensure_ascii=False, indent=2))
    elif args.cmd == "rm-profile":
        if args.shared:
            cur = _api("GET", "/admin/shared")
            cur["profiles"] = [x for x in (cur.get("profiles") or []) if not (isinstance(x, dict) and x.get("id") == args.id)]
            print(json.dumps(_api("PUT", "/admin/shared", cur), ensure_ascii=False, indent=2))
        else:
            cur = _api("GET", f"/admin/users/{args.user}")["user"]
            cur["profiles"] = [x for x in (cur.get("profiles") or []) if not (isinstance(x, dict) and x.get("id") == args.id)]
            print(json.dumps(_api("PUT", f"/admin/users/{args.user}", cur), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
