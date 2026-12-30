# -*- coding: utf-8 -*-
"""Import standard VPN links into OBHOD server records (no network in parse_profiles)."""
from __future__ import annotations

import base64
import hashlib
import json
import platform
import re
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import parse_qsl, unquote, urlsplit

import obhod_core as core

MAX_PROFILE_BYTES = 2 * 1024 * 1024
_MAX_PROFILES = 2000
_MAX_LINK_LENGTH = 16 * 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_COMMON_TLS = {"sni", "alpn", "insecure", "allowInsecure"}
_V2RAY = _COMMON_TLS | {
    "type", "security", "fp", "pbk", "sid", "spx", "headerType",
    "host", "path", "packetEncoding", "serviceName", "mode",
    "fm", "extra", "authority",
}
_ZERO_UUID = "00000000-0000-0000-0000-000000000000"


def unwrap_profile_link(text: str) -> str:
    """Strip one plain INCY add/import wrapper; leave its inner URL untouched."""
    text = text.strip().removeprefix("\ufeff").strip()
    for prefix in ("incy://add/", "incy://import/"):
        if text.lower().startswith(prefix):
            return text[len(prefix):]
    return text


def _base64_text(text: str) -> str:
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True).decode("utf-8-sig")


def _unquote(text: str) -> str:
    return unquote(text, encoding="utf-8", errors="strict")


def _params(query: str, allowed: set[str]) -> dict[str, str]:
    pairs = parse_qsl(query, keep_blank_values=True, max_num_fields=40, errors="strict")
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("В ссылке есть повторяющиеся параметры")
    if result.keys() - allowed:
        raise ValueError("Ссылка содержит неподдерживаемые параметры")
    return result


def _tls(q: dict[str, str], host: str, security: str) -> dict:
    # Never turn off certificate verification for an imported profile.
    if any(q.get(key, "").lower() not in ("", "0", "false") for key in ("insecure", "allowInsecure")):
        raise ValueError("Отключение проверки TLS не поддерживается")
    tls = {"enabled": True, "server_name": q.get("sni") or host}
    if q.get("alpn"):
        tls["alpn"] = q["alpn"].split(",")
    if q.get("fp") or security == "reality":
        tls["utls"] = {"enabled": True, "fingerprint": q.get("fp") or "chrome"}
    if security == "reality":
        if not q.get("sni") or not q.get("pbk"):
            raise ValueError("Reality требует SNI и публичный ключ")
        tls["reality"] = {"enabled": True, "public_key": q["pbk"], "short_id": q.get("sid", "")}
    return tls


def _build_xhttp_transport(
    *,
    mode: str = "auto",
    host: str = "",
    path: str = "/",
    extra: object = None,
) -> dict:
    tr: dict = {"type": "xhttp"}
    m = (mode or "auto").strip().lower()
    if m in ("auto", "packet-up", "stream-up", "stream-one"):
        tr["mode"] = m
    else:
        tr["mode"] = "auto"
    if host:
        tr["host"] = str(host).strip()
    if path:
        p = str(path).strip()
        tr["path"] = p if p.startswith("/") else "/" + p
    ex: dict | None = None
    if isinstance(extra, dict):
        ex = extra
    elif isinstance(extra, str) and extra.strip():
        try:
            parsed_ex = json.loads(extra.strip())
            if isinstance(parsed_ex, dict):
                ex = parsed_ex
        except Exception:
            ex = None
    if ex:
        if ex.get("xPaddingBytes"):
            tr["x_padding_bytes"] = str(ex["xPaddingBytes"])
        if ex.get("noGRPCHeader") is True:
            tr["no_grpc_header"] = True
        if ex.get("scMaxEachPostBytes"):
            tr["sc_max_each_post_bytes"] = str(ex["scMaxEachPostBytes"])
        if ex.get("scMinPostsIntervalMs"):
            tr["sc_min_posts_interval_ms"] = str(ex["scMinPostsIntervalMs"])
        if isinstance(ex.get("headers"), dict) and ex["headers"]:
            tr["headers"] = {str(k): str(v) for k, v in ex["headers"].items()}
        raw_xmux = ex.get("xmux")
        if isinstance(raw_xmux, dict):
            xmux_map = {
                "maxConnections": "max_connections",
                "maxConcurrency": "max_concurrency",
                "cMaxReuseTimes": "c_max_reuse_times",
                "hMaxRequestTimes": "h_max_request_times",
                "hMaxReusableSecs": "h_max_reusable_secs",
                "hKeepAlivePeriod": "h_keep_alive_period",
            }
            xmux: dict = {}
            for src_k, dst_k in xmux_map.items():
                val = raw_xmux.get(src_k)
                if val is None or val == "" or val == 0 or val == "0":
                    continue
                xmux[dst_k] = str(val) if dst_k != "h_keep_alive_period" else int(val)
            if xmux:
                tr["xmux"] = xmux
    return tr


def _v2ray(q: dict[str, str], scheme: str, host: str, credential: str) -> dict:
    transport = q.get("type", "tcp").lower()
    if transport == "splithttp":
        transport = "xhttp"
    if transport not in ("tcp", "raw", "ws", "grpc", "httpupgrade", "xhttp") or q.get("headerType", "none") not in ("none", ""):
        raise ValueError("Поддерживаются только TCP, XHTTP, WebSocket, gRPC и HTTPUpgrade")
    security = q.get("security", "tls" if scheme == "trojan" else "none").lower()
    if security not in ({"tls", "reality"} if scheme == "trojan" else {"none", "tls", "reality"}):
        raise ValueError("Неподдерживаемый режим защиты ссылки")
    if security != "reality" and any(q.get(key) for key in ("pbk", "sid", "spx")):
        raise ValueError("Параметры Reality требуют security=reality")
    # Xray's optional spx (spider path on failed verification) isn't used by sing-box.
    if security == "none" and any(q.get(key) for key in _COMMON_TLS | {"fp"}):
        raise ValueError("Параметры TLS требуют TLS или Reality")
    outbound: dict = {"uuid" if scheme == "vless" else "password": credential}
    if security != "none":
        outbound["tls"] = _tls(q, host, security)
    if transport == "ws":
        path = q.get("path") or "/"
        ws: dict = {"type": "ws", "path": path}
        if q.get("host"):
            ws["headers"] = {"Host": q["host"]}
        outbound["transport"] = ws
    elif transport == "grpc":
        svc = (q.get("serviceName") or q.get("path") or "").lstrip("/")
        if not svc:
            raise ValueError("gRPC требует параметр serviceName")
        outbound["transport"] = {"type": "grpc", "service_name": svc}
    elif transport == "httpupgrade":
        path = q.get("path") or "/"
        hu: dict = {"type": "httpupgrade", "path": path}
        if q.get("host"):
            hu["host"] = q["host"]
        outbound["transport"] = hu
    elif transport == "xhttp":
        outbound["transport"] = _build_xhttp_transport(
            mode=q.get("mode") or "auto",
            host=q.get("host") or "",
            path=q.get("path") or "/",
            extra=q.get("extra"),
        )
    elif q.get("host") or q.get("path") or q.get("serviceName"):
        raise ValueError("Host/path/serviceName поддерживаются только для WS, gRPC, HTTPUpgrade или XHTTP")
    if scheme == "vless":
        enc = q.get("encryption", "none").strip()
        if enc and enc != "none":
            outbound["encryption"] = enc
        if q.get("flow") and transport in ("tcp", "raw"):
            outbound["flow"] = q["flow"]
    return outbound


def _parse_vmess(text: str) -> dict:
    payload_b64 = text[len("vmess://"):].strip()
    try:
        data = json.loads(_base64_text(payload_b64))
    except Exception:
        raise ValueError("Некорректная ссылка VMess") from None
    if not isinstance(data, dict):
        raise ValueError("Некорректная ссылка VMess")
    host = str(data.get("add") or "").strip()
    try:
        port = int(data.get("port") or 0)
    except (TypeError, ValueError):
        raise ValueError("Некорректный порт VMess") from None
    if not host or not (core._is_ip(host) or core._DOMAIN_RE.fullmatch(host.lower())) or not 1 <= port <= 65535:
        raise ValueError("Некорректный адрес или порт VMess")
    uid = str(data.get("id") or "").strip()
    sec = str(data.get("scy") or data.get("security") or "auto").strip().lower()
    try:
        aid = int(data.get("aid") or 0)
    except (TypeError, ValueError):
        aid = 0
    outbound: dict = {
        "type": "vmess",
        "server": host,
        "server_port": port,
        "uuid": uid,
        "security": sec,
        "alter_id": aid,
    }
    net_type = str(data.get("net") or "tcp").strip().lower()
    if net_type == "ws":
        ws: dict = {"type": "ws", "path": str(data.get("path") or "/")}
        if data.get("host"):
            ws["headers"] = {"Host": str(data["host"]).strip()}
        outbound["transport"] = ws
    elif net_type == "grpc":
        svc = str(data.get("path") or "").lstrip("/")
        if svc:
            outbound["transport"] = {"type": "grpc", "service_name": svc}
    elif net_type == "httpupgrade":
        hu: dict = {"type": "httpupgrade", "path": str(data.get("path") or "/")}
        if data.get("host"):
            hu["host"] = str(data["host"]).strip()
        outbound["transport"] = hu
    elif net_type not in ("tcp", "raw", ""):
        raise ValueError("Неподдерживаемый транспорт VMess")
    if str(data.get("tls") or "").lower() == "tls":
        q = {}
        if data.get("sni"):
            q["sni"] = str(data["sni"]).strip()
        elif data.get("host"):
            q["sni"] = str(data["host"]).strip()
        if data.get("alpn"):
            q["alpn"] = str(data["alpn"]).strip()
        if data.get("fp"):
            q["fp"] = str(data["fp"]).strip()
        outbound["tls"] = _tls(q, host, "tls")
    name = str(data.get("ps") or host).strip() or host
    return core.validate_server({
        "id": core.new_server_id(),
        "name": name,
        "host": host,
        "added": time.strftime("%Y-%m-%d"),
        "outbound": outbound,
    })


def _parse_link(text: str) -> dict:
    text = unwrap_profile_link(text)
    if len(text) > _MAX_LINK_LENGTH or _CONTROL.search(text) or _BAD_ESCAPE.search(text):
        raise ValueError("Некорректный формат ссылки")
    if text.lower().startswith("vmess://"):
        return _parse_vmess(text)
    try:
        url = urlsplit(text)
        host, port = url.hostname, url.port
    except ValueError:
        raise ValueError("Некорректный адрес или порт в ссылке") from None
    scheme = {"hy2": "hysteria2", "ss": "shadowsocks", "wg": "wireguard"}.get(url.scheme.lower(), url.scheme.lower())
    if scheme not in core.PROFILE_PROTOCOL_LABELS:
        raise ValueError("Неподдерживаемый формат VPN-ссылки")
    userinfo, at, authority = url.netloc.rpartition("@")
    if not host or not at or not userinfo or "@" in userinfo or url.path not in ("", "/"):
        raise ValueError("Некорректный адрес или учётные данные в ссылке")
    if port is None:
        if scheme not in ("hysteria2", "tuic") or authority.endswith(":"):
            raise ValueError("В ссылке отсутствует порт")
        port = 443
    if not (core._is_ip(host) or core._DOMAIN_RE.fullmatch(host)):
        raise ValueError("Некорректное имя сервера в ссылке")
    outbound: dict
    if scheme in ("vless", "trojan"):
        q = _params(url.query, _V2RAY | ({"encryption", "flow"} if scheme == "vless" else set()))
        outbound = _v2ray(q, scheme, host, _unquote(userinfo))
    elif scheme == "hysteria2":
        q = _params(url.query, _COMMON_TLS | {"obfs", "obfs-password"})
        outbound = {"password": _unquote(userinfo), "tls": _tls(q, host, "tls")}
        if q.get("obfs") or q.get("obfs-password"):
            outbound["obfs"] = {"type": q.get("obfs"), "password": q.get("obfs-password")}
    elif scheme == "tuic":
        q = _params(url.query, _COMMON_TLS | {"congestion_control", "udp_relay_mode", "disable_sni"})
        uid, sep, pwd = userinfo.partition(":")
        outbound = {
            "uuid": _unquote(uid),
            "tls": _tls(q, host, "tls"),
        }
        if sep and pwd:
            outbound["password"] = _unquote(pwd)
        if q.get("congestion_control"):
            outbound["congestion_control"] = q["congestion_control"].lower()
        if q.get("udp_relay_mode"):
            outbound["udp_relay_mode"] = q["udp_relay_mode"].lower()
    elif scheme == "wireguard":
        q = _params(url.query, {"publickey", "presharedkey", "address", "mtu", "reserved"})
        addrs = [a.strip() for a in (q.get("address") or "10.0.0.2/32").split(",") if a.strip()]
        outbound = {
            "private_key": _unquote(userinfo),
            "peer_public_key": q.get("publickey", ""),
            "local_address": addrs,
        }
        if q.get("presharedkey"):
            outbound["pre_shared_key"] = q["presharedkey"]
        if q.get("mtu"):
            outbound["mtu"] = int(q["mtu"])
        if q.get("reserved"):
            try:
                outbound["reserved"] = [int(x.strip()) for x in q["reserved"].split(",")]
            except ValueError:
                raise ValueError("Некорректный reserved WireGuard") from None
    else:
        _params(url.query, set())  # No SIP003 plugins or dial overrides.
        if ":" in userinfo:
            method, password = map(_unquote, userinfo.split(":", 1))
        else:
            method, sep, password = _base64_text(_unquote(userinfo)).partition(":")
            if not sep or method.startswith("2022-"):
                raise ValueError("Некорректные данные Shadowsocks SIP002")
        outbound = {"method": method, "password": password}
    outbound.update(type=scheme, server=host, server_port=port)
    return core.validate_server({"id": core.new_server_id(), "name": _unquote(url.fragment) or host,
                                 "host": host, "added": time.strftime("%Y-%m-%d"), "outbound": outbound})


def _is_notice_server(server: dict) -> bool:
    ob = server.get("outbound") or {}
    return (
        ob.get("server") in ("0.0.0.0", "127.0.0.1")
        and ob.get("server_port") == 1
        and ob.get("uuid") == _ZERO_UUID
    )


def _parse_xray_json_configs(text: str) -> list[dict]:
    """Extract supported sing-box outbounds from an Xray JSON config or JSON array of configs."""
    data = json.loads(text)
    items = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
    servers: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        remark = str(item.get("remarks") or "").strip()
        for ob in item.get("outbounds") or []:
            if not isinstance(ob, dict):
                continue
            proto = str(ob.get("protocol") or "").lower()
            if proto not in ("vless", "trojan", "vmess", "shadowsocks"):
                continue
            stream = ob.get("streamSettings") or {}
            net = str(stream.get("network") or "tcp").lower()
            if net == "splithttp":
                net = "xhttp"
            if net not in ("tcp", "raw", "ws", "grpc", "httpupgrade", "xhttp", ""):
                continue
            settings = ob.get("settings") or {}
            host = ""
            port = 443
            outbound: dict | None = None
            if proto == "vless":
                vnext = (settings.get("vnext") or [{}])[0]
                user = (vnext.get("users") or [{}])[0]
                host = str(vnext.get("address") or "").strip()
                port = int(vnext.get("port") or 443)
                uid = str(user.get("id") or "").strip()
                if not host or not uid:
                    continue
                outbound = {"type": "vless", "server": host, "server_port": port, "uuid": uid}
                flow = str(user.get("flow") or "").strip()
                if flow:
                    outbound["flow"] = flow
            elif proto == "trojan":
                srv = (settings.get("servers") or [{}])[0]
                host = str(srv.get("address") or "").strip()
                port = int(srv.get("port") or 443)
                pwd = str(srv.get("password") or "").strip()
                if not host or not pwd:
                    continue
                outbound = {"type": "trojan", "server": host, "server_port": port, "password": pwd}
            elif proto == "shadowsocks":
                srv = (settings.get("servers") or [{}])[0]
                host = str(srv.get("address") or "").strip()
                port = int(srv.get("port") or 8388)
                method = str(srv.get("method") or "").strip()
                pwd = str(srv.get("password") or "").strip()
                if not host or not method or not pwd:
                    continue
                outbound = {"type": "shadowsocks", "server": host, "server_port": port, "method": method, "password": pwd}
            if outbound is None:
                continue
            sec = str(stream.get("security") or "none").lower()
            if sec in ("tls", "reality"):
                sec_cfg = stream.get("realitySettings" if sec == "reality" else "tlsSettings") or {}
                sni = str(sec_cfg.get("serverName") or host).strip()
                fp = str(sec_cfg.get("fingerprint") or "chrome").strip()
                tls: dict = {"enabled": True, "server_name": sni, "utls": {"enabled": True, "fingerprint": fp}}
                if sec == "reality":
                    pbk = str(sec_cfg.get("publicKey") or "").strip()
                    sid = str(sec_cfg.get("shortId") or "").strip()
                    if not pbk:
                        continue
                    tls["reality"] = {"enabled": True, "public_key": pbk, "short_id": sid}
                outbound["tls"] = tls
            if net == "ws":
                ws = stream.get("wsSettings") or {}
                tr: dict = {"type": "ws", "path": str(ws.get("path") or "/")}
                hdrs = ws.get("headers") or {}
                if hdrs.get("Host"):
                    tr["headers"] = {"Host": str(hdrs["Host"])}
                outbound["transport"] = tr
            elif net == "grpc":
                gr = stream.get("grpcSettings") or {}
                outbound["transport"] = {"type": "grpc", "service_name": str(gr.get("serviceName") or "")}
            elif net == "httpupgrade":
                hu = stream.get("httpupgradeSettings") or {}
                tr = {"type": "httpupgrade", "path": str(hu.get("path") or "/")}
                if hu.get("host"):
                    tr["host"] = str(hu["host"])
                outbound["transport"] = tr
            elif net == "xhttp":
                xh = stream.get("xhttpSettings") or stream.get("splithttpSettings") or {}
                outbound["transport"] = _build_xhttp_transport(
                    mode=str(xh.get("mode") or "auto"),
                    host=str(xh.get("host") or ""),
                    path=str(xh.get("path") or "/"),
                    extra=xh.get("extra"),
                )
                outbound.pop("flow", None)
            try:
                name = remark or host
                rec = core.validate_server({
                    "id": core.new_server_id(),
                    "name": name[:40],
                    "host": host,
                    "added": time.strftime("%Y-%m-%d"),
                    "outbound": outbound,
                })
                if not _is_notice_server(rec):
                    servers.append(rec)
            except ValueError:
                continue
            if len(servers) > _MAX_PROFILES:
                raise ValueError("Слишком много VPN-профилей в списке")
    return servers


def parse_wireguard_conf(text: str, name: str = "") -> dict:
    """Parse a plain WireGuard .conf into a sing-box WireGuard server record."""
    import obhod_awg

    obhod_awg.validate_config(text)
    if obhod_awg.is_amneziawg_obfuscated(text):
        raise ValueError("AmneziaWG obfuscation requires native engine")

    cleaned = text.removeprefix("\ufeff").replace("\r\n", "\n")
    interface: dict[str, str] = {}
    peer: dict[str, str] = {}
    fields = None
    for raw_line in cleaned.split("\n"):
        line = raw_line.partition("#")[0].strip()
        if not line:
            continue
        low = line.lower()
        if low == "[interface]":
            fields = interface
        elif low == "[peer]":
            fields = peer
        elif fields is not None and "=" in line:
            key, _, val = line.partition("=")
            fields[key.strip().lower()] = val.strip()

    ep_host, _, ep_port = peer["endpoint"].rpartition(":")
    host = ep_host[1:-1] if (ep_host.startswith("[") and ep_host.endswith("]")) else ep_host
    port = int(ep_port)
    local_address = [item.strip() for item in interface["address"].split(",") if item.strip()]

    outbound: dict = {
        "type": "wireguard",
        "server": host,
        "server_port": port,
        "private_key": interface["privatekey"],
        "peer_public_key": peer["publickey"],
        "local_address": local_address,
    }
    if "presharedkey" in peer:
        outbound["pre_shared_key"] = peer["presharedkey"]
    if "mtu" in interface:
        outbound["mtu"] = int(interface["mtu"])

    rec = core.validate_server({
        "id": core.new_server_id(),
        "name": name.strip()[:40] or host or "WireGuard",
        "host": host,
        "added": time.strftime("%Y-%m-%d"),
        "outbound": outbound,
        "raw_config": text,
    })
    rec["raw_config"] = text
    allowed_raw = peer.get("allowedips", "")
    if allowed_raw and not obhod_awg._is_full_tunnel_allowed_ips(text):
        allowed_cidrs = [
            item.strip() for item in allowed_raw.split(",")
            if item.strip() and item.strip() not in ("0.0.0.0/0", "::/0")
        ]
        if allowed_cidrs:
            rec["vpn_mode"] = "only"
            rec["vpn_rules"] = allowed_cidrs
    return rec


def _extract_awg_host(text: str) -> str:
    for line in text.splitlines():
        clean = line.partition("#")[0].strip()
        if clean.lower().startswith("endpoint"):
            _, sep, val = clean.partition("=")
            if sep and val.strip():
                ep = val.strip()
                host, _, _ = ep.rpartition(":")
                return (host.strip("[]") or "AmneziaWG")[:64]
    return "AmneziaWG"


def _extract_ovpn_host(text: str) -> str:
    for line in text.splitlines():
        clean = line.strip()
        if not clean or clean.startswith(("#", ";")):
            continue
        parts = clean.split()
        if len(parts) >= 2 and parts[0] == "remote":
            return parts[1][:64]
    return "OpenVPN"


def _decode_bundle_config(item: dict) -> str:
    if isinstance(item.get("config"), str) and item["config"].strip():
        return item["config"]
    if isinstance(item.get("config_b64"), str) and item["config_b64"].strip():
        try:
            raw = base64.b64decode("".join(item["config_b64"].split()), validate=True)
            return raw.decode("utf-8-sig")
        except Exception:
            raise ValueError("Некорректный base64 в конфиге профиля") from None
    raise ValueError("В профиле отсутствует поле config")


def _parse_obhod_bundle(doc: dict) -> tuple[list[dict], dict]:
    """Parse OBHOD Bundle v1 JSON (multi-protocol: URI, sing-box, AmneziaWG, OpenVPN)."""
    meta: dict = {}
    if isinstance(doc.get("title"), str) and doc["title"].strip():
        meta["title"] = doc["title"].strip()[:64]
    if doc.get("update_interval") is not None:
        try:
            iv = int(doc["update_interval"])
            if 1 <= iv <= 720:
                meta["update_interval"] = iv
        except (TypeError, ValueError):
            pass
    if doc.get("update_interval_minutes") is not None:
        try:
            ivm = int(doc["update_interval_minutes"])
            if 5 <= ivm <= 43200:
                meta["update_interval_minutes"] = ivm
        except (TypeError, ValueError):
            pass
    if isinstance(doc.get("fallback_urls"), list):
        fallbacks: list[str] = []
        for u in doc["fallback_urls"][:8]:
            if isinstance(u, str) and u.strip():
                try:
                    fallbacks.append(_https_url(u.strip()))
                except ValueError:
                    continue
        if fallbacks:
            meta["fallback_urls"] = fallbacks
    if isinstance(doc.get("defaults"), dict):
        d = doc["defaults"]
        defaults: dict = {}
        if d.get("vpn_mode") in ("all", "ru_direct", "vpn_rules", "bypass_rules"):
            defaults["vpn_mode"] = d["vpn_mode"]
        if isinstance(d.get("vpn_rules"), list):
            defaults["vpn_rules"] = [str(r).strip() for r in d["vpn_rules"] if str(r).strip()][:500]
        if isinstance(d.get("auto_select"), bool):
            defaults["auto_select"] = d["auto_select"]
        if defaults:
            meta["defaults"] = defaults

    raw_profiles = doc.get("profiles")
    if not isinstance(raw_profiles, list):
        raise ValueError("OBHOD Bundle должен содержать список profiles")

    servers: list[dict] = []
    first_error = ""
    for item in raw_profiles:
        if len(servers) >= _MAX_PROFILES:
            raise ValueError("Слишком много VPN-профилей в списке")
        try:
            if isinstance(item, str):
                rec = _parse_link(item.strip())
                if not _is_notice_server(rec):
                    servers.append(rec)
                continue
            if not isinstance(item, dict):
                continue
            if item.get("enabled") is False:
                continue

            kind = str(item.get("type") or "").strip().lower()
            custom_name = str(item.get("name") or "").strip()[:40]
            bundle_key = str(item.get("id") or "").strip()[:64]

            if kind in ("", "uri") and isinstance(item.get("uri"), str) and item["uri"].strip():
                rec = _parse_link(item["uri"].strip())
                if custom_name:
                    rec["name"] = custom_name
            elif kind in ("", "singbox", "outbound") and isinstance(item.get("outbound"), dict):
                ob = dict(item["outbound"])
                host = str(item.get("host") or ob.get("server") or "").strip()
                rec = core.validate_server({
                    "id": core.new_server_id(),
                    "name": custom_name or host or "VPN",
                    "host": host,
                    "added": time.strftime("%Y-%m-%d"),
                    "outbound": ob,
                })
            elif kind in ("amneziawg", "awg", "wireguard", "wg"):
                import obhod_awg
                cfg_text = _decode_bundle_config(item)
                obhod_awg.validate_config(cfg_text)
                host = str(item.get("host") or "").strip() or _extract_awg_host(cfg_text)
                if not obhod_awg.is_amneziawg_obfuscated(cfg_text):
                    rec = parse_wireguard_conf(cfg_text, name=custom_name or host or "WireGuard")
                else:
                    rec = {
                        "id": core.new_server_id(),
                        "name": custom_name or host or "AmneziaWG",
                        "host": host,
                        "added": time.strftime("%Y-%m-%d"),
                        "_native_protocol": "amneziawg",
                        "_native_config": cfg_text,
                    }
            elif kind in ("openvpn", "ovpn"):
                import obhod_openvpn
                cfg_text = _decode_bundle_config(item)
                cfg_text = obhod_openvpn.validate_config(cfg_text)
                host = str(item.get("host") or "").strip() or _extract_ovpn_host(cfg_text)
                rec = {
                    "id": core.new_server_id(),
                    "name": custom_name or host or "OpenVPN",
                    "host": host,
                    "added": time.strftime("%Y-%m-%d"),
                    "_native_protocol": "openvpn",
                    "_native_config": cfg_text,
                }
            else:
                continue

            if _is_notice_server(rec):
                continue

            opts = dict(rec.get("profile_options") or {})
            if bundle_key:
                opts["bundle_key"] = bundle_key
            if item.get("priority") is not None:
                try:
                    opts["priority"] = int(item["priority"])
                except (TypeError, ValueError):
                    pass
            for opt_k in ("sni", "doh_server"):
                if isinstance(item.get(opt_k), str) and item[opt_k].strip():
                    opts[opt_k] = item[opt_k].strip()
            if item.get("mtu") is not None:
                try:
                    mtu = int(item["mtu"])
                    if 576 <= mtu <= 9000:
                        opts["mtu"] = mtu
                except (TypeError, ValueError):
                    pass
            if opts:
                rec["profile_options"] = opts
            servers.append(rec)
        except (ValueError, UnicodeError) as exc:
            first_error = first_error or str(exc)

    if not servers:
        raise ValueError(first_error or "OBHOD Bundle не содержит поддерживаемых VPN-профилей")
    return servers, meta


def parse_profiles_with_meta(text: str) -> tuple[list[dict], dict]:
    """Read OBHOD Bundle JSON, VPN URI lines, base64-encoded list, or Xray JSON array."""
    if len(text) > MAX_PROFILE_BYTES or len(text.encode("utf-8", errors="replace")) > MAX_PROFILE_BYTES:
        raise ValueError("Список VPN превышает допустимый размер")
    text = text.strip().removeprefix("\ufeff").strip()
    if text.startswith("{"):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError:
            doc = None
        if isinstance(doc, dict) and str(doc.get("obhod_bundle") or "") == "1":
            return _parse_obhod_bundle(doc)
    if text.startswith(("[", "{")):
        try:
            json_servers = _parse_xray_json_configs(text)
            if json_servers:
                return json_servers, {}
        except ValueError:
            pass
    if "://" not in text and text:
        try:
            text = _base64_text("".join(text.split()))
        except ValueError:
            raise ValueError("Ожидаются VPN-ссылки или список ссылок в base64") from None
        if text.strip().startswith("{"):
            try:
                doc = json.loads(text.strip())
            except json.JSONDecodeError:
                doc = None
            if isinstance(doc, dict) and str(doc.get("obhod_bundle") or "") == "1":
                return _parse_obhod_bundle(doc)
        if text.strip().startswith(("[", "{")):
            try:
                json_servers = _parse_xray_json_configs(text)
                if json_servers:
                    return json_servers, {}
            except ValueError:
                pass
    servers = []
    notices = []
    first_error = ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parsed = _parse_link(line)
            if _is_notice_server(parsed):
                notices.append(parsed.get("name", ""))
            else:
                servers.append(parsed)
        except UnicodeError:
            first_error = first_error or "Некорректная кодировка VPN-ссылки"
        except ValueError as exc:
            # Parser errors are written without including input URLs or credentials.
            first_error = first_error or str(exc)
        if len(servers) > _MAX_PROFILES:
            raise ValueError("Слишком много VPN-профилей в списке")
    if not servers:
        if notices:
            msg = " ".join(n.strip() for n in notices if n.strip())[:320]
            raise ValueError(f"Подписка вернула уведомление: {msg}")
        raise ValueError(first_error or "Список не содержит поддерживаемых VPN-ссылок")
    return servers, {}


def parse_profiles(text: str) -> list[dict]:
    """Read VPN URI lines, base64-encoded list, Xray JSON array, or OBHOD Bundle. Never fetch URLs."""
    servers, _ = parse_profiles_with_meta(text)
    return servers


def _device_hwid() -> str:
    """Stable device identifier for HWID-based VPN subscriptions."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except OSError:
            pass
    return hashlib.sha256(f"{uuid.getnode():012x}".encode("ascii")).hexdigest()[:32]


def _subscription_headers() -> dict[str, str]:
    os_name = "Windows" if sys.platform == "win32" else platform.system() or "Desktop"
    os_ver = platform.version() or platform.release() or "10.0"
    model = re.sub(r"[^\x20-\x7e]", "", socket.gethostname() or "PC")[:64] or "PC"
    return {
        "User-Agent": core.NEUTRAL_USER_AGENT,
        "Accept": "text/plain, application/octet-stream, application/json, */*",
        "x-hwid": _device_hwid(),
        "x-device-os": os_name,
        "x-ver-os": os_ver[:64],
        "x-device-model": model,
    }


def _https_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        if (len(url) <= _MAX_LINK_LENGTH and url.isascii() and not any(ch.isspace() for ch in url)
                and not _CONTROL.search(url) and not _BAD_ESCAPE.search(url)
                and "\\" not in url and "#" not in url and parts.scheme == "https"
                and parts.hostname and "@" not in parts.netloc and not parts.netloc.endswith(":")
                and (parts.port is None or 1 <= parts.port <= 65535)):
            return url
    except ValueError:
        pass
    raise ValueError("Ожидается HTTPS-адрес подписки без логина, пароля и фрагмента")


class _HTTPSRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, _https_url(newurl))


def _parse_userinfo_header(value: str) -> dict:
    meta: dict = {}
    for part in str(value or "").split(";"):
        k, sep, v = part.strip().partition("=")
        if not sep:
            continue
        k = k.strip().lower()
        if k in ("upload", "download", "total", "expire"):
            try:
                meta[k] = int(v.strip())
            except ValueError:
                pass
    return meta


def _fetch_single_subscription(url: str) -> tuple[list[dict], dict]:
    url = _https_url(unwrap_profile_link(url))
    request = urllib.request.Request(url, headers=_subscription_headers())
    opener = urllib.request.build_opener(_HTTPSRedirects())
    meta: dict = {}
    try:
        with opener.open(request, timeout=15) as response:
            headers = getattr(response, "headers", None)
            if headers is not None:
                ui = headers.get("Subscription-Userinfo") or headers.get("subscription-userinfo")
                if ui:
                    meta.update(_parse_userinfo_header(ui))
                title = headers.get("Profile-Title") or headers.get("profile-title")
                if title:
                    title = str(title).strip()
                    if title.lower().startswith("base64:"):
                        try:
                            title = _base64_text(title[7:].strip())
                        except Exception:
                            pass
                    meta["title"] = title[:64]
                upd = headers.get("Profile-Update-Interval") or headers.get("profile-update-interval")
                if upd:
                    try:
                        iv = int(str(upd).strip())
                        if 1 <= iv <= 720:
                            meta["update_interval"] = iv
                    except ValueError:
                        pass
                for hdr_key, meta_key in (
                    ("support-url", "support_url"),
                    ("announce-url", "announce_url"),
                    ("profile-web-page-url", "web_url"),
                ):
                    hv = headers.get(hdr_key) or headers.get(hdr_key.title())
                    if hv and str(hv).strip().startswith("https://"):
                        meta[meta_key] = str(hv).strip()[:512]
            body = response.read(MAX_PROFILE_BYTES + 1)
    except (OSError, ValueError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            raise ValueError(f"Не удалось загрузить подписку (HTTP {exc.code})") from None
        raise ValueError("Не удалось загрузить подписку по HTTPS") from None
    if len(body) > MAX_PROFILE_BYTES:
        raise ValueError("Подписка превышает допустимый размер")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("Подписка должна быть в кодировке UTF-8") from None
    servers, bundle_meta = parse_profiles_with_meta(text)
    if bundle_meta:
        meta.update(bundle_meta)
    return servers, meta


def fetch_subscription(url: str, *, fallback_urls: list[str] | None = None) -> tuple[list[dict], dict]:
    """Fetch HTTPS subscription (with optional fallback mirrors) and return (servers, metadata_dict)."""
    candidates = [url]
    if fallback_urls:
        for fb in fallback_urls:
            if isinstance(fb, str) and fb.strip() and fb.strip() not in candidates:
                candidates.append(fb.strip())
    last_exc: Exception | None = None
    for candidate in candidates:
        try:
            return _fetch_single_subscription(candidate)
        except ValueError as exc:
            last_exc = exc
            continue
    assert last_exc is not None
    raise last_exc


def fetch_profiles(url: str) -> list[dict]:
    """Fetch one HTTPS subscription with HWID headers, normal TLS checks and bounded input."""
    servers, _ = fetch_subscription(url)
    return servers
