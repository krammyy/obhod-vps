# -*- coding: utf-8 -*-
"""Behavioral contract tests for plain WireGuard via sing-box 1.13+ endpoints."""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import obhod_core as core
import obhod_profiles as profiles

# Synthetic keys and RFC 5737 / RFC 3849 documentation addresses only.
PRIV_KEY = base64.b64encode(bytes(range(1, 33))).decode("ascii")
PUB_KEY = base64.b64encode(bytes(range(33, 65))).decode("ascii")
PSK = base64.b64encode(bytes(range(65, 97))).decode("ascii")

PLAIN_WG_CONF = f"""[Interface]
PrivateKey = {PRIV_KEY}
Address = 10.66.66.2/32, 2001:db8:66::2/128
DNS = 1.1.1.1
MTU = 1380

[Peer]
PublicKey = {PUB_KEY}
PresharedKey = {PSK}
Endpoint = 198.51.100.1:51820
AllowedIPs = 10.20.0.0/24, 0.0.0.0/0, ::/0
PersistentKeepalive = 25
"""

PLAIN_WG_IPV6_CONF = f"""[Interface]
PrivateKey = {PRIV_KEY}
Address = 10.66.66.3/32

[Peer]
PublicKey = {PUB_KEY}
Endpoint = [2001:db8::1]:51820
AllowedIPs = 0.0.0.0/0, ::/0
"""

AWG_OBFUSCATED_CONF = f"""[Interface]
PrivateKey = {PRIV_KEY}
Address = 10.66.66.4/32
MTU = 1280
Jc = 4
Jmin = 40
Jmax = 70
S1 = 10
S2 = 20
H1 = 1000000000
H2 = 1000000001
H3 = 3000000002
H4 = 4000000003

[Peer]
PublicKey = {PUB_KEY}
Endpoint = 198.51.100.2:51820
AllowedIPs = 0.0.0.0/0, ::/0
"""

SINGBOX_BIN = ROOT / "vendor" / "linux" / "sing-box"


def _make_wg_server(
    *,
    enabled: bool = True,
    vpn_mode: str = "only",
    vpn_rules: list[str] | None = None,
    kill_switch: bool = False,
    kill_switch_scope: str = "vpn_rules",
    kill_switch_strict_when_off: bool = False,
    kill_switch_rules: list[str] | None = None,
    with_psk: bool = True,
    mtu: int | None = 1380,
) -> dict:
    outbound: dict = {
        "type": "wireguard",
        "server": "198.51.100.1",
        "server_port": 51820,
        "private_key": PRIV_KEY,
        "peer_public_key": PUB_KEY,
        "local_address": ["10.66.66.2/32", "2001:db8:66::2/128"],
    }
    if with_psk:
        outbound["pre_shared_key"] = PSK
    if mtu is not None:
        outbound["mtu"] = mtu
    return {
        "id": "wg-office-1",
        "name": "Office WG",
        "host": "198.51.100.1",
        "enabled": enabled,
        "vpn_mode": vpn_mode,
        "vpn_rules": list(vpn_rules if vpn_rules is not None else ["10.20.0.0/24", "ExampleApp.exe", "app.example.test"]),
        "kill_switch": kill_switch,
        "kill_switch_scope": kill_switch_scope,
        "kill_switch_strict_when_off": kill_switch_strict_when_off,
        "kill_switch_rules": list(kill_switch_rules or []),
        "outbound": outbound,
    }


def _route_rule_index(rules: list[dict], predicate) -> int:
    for idx, rule in enumerate(rules):
        if predicate(rule):
            return idx
    return -1


class ParseWireGuardConfTests(unittest.TestCase):
    def test_parses_plain_wireguard_conf_with_bom_crlf_comments(self) -> None:
        raw = "\ufeff# Office WireGuard profile\r\n" + PLAIN_WG_CONF.replace("\n", "\r\n")
        rec = profiles.parse_wireguard_conf(raw, name="Office WG")

        self.assertEqual(rec["name"], "Office WG")
        self.assertNotIn("awg_id", rec)
        self.assertNotIn("_native_protocol", rec)
        self.assertEqual(rec["raw_config"], raw)

        ob = rec["outbound"]
        self.assertEqual(ob["type"], "wireguard")
        self.assertEqual(ob["server"], "198.51.100.1")
        self.assertEqual(ob["server_port"], 51820)
        self.assertEqual(ob["private_key"], PRIV_KEY)
        self.assertEqual(ob["peer_public_key"], PUB_KEY)
        self.assertEqual(ob["pre_shared_key"], PSK)
        self.assertEqual(ob["mtu"], 1380)
        self.assertEqual(ob["local_address"], ["10.66.66.2/32", "2001:db8:66::2/128"])

        self.assertEqual(core.native_protocol(rec), "")
        self.assertEqual(core.vpn_protocol_label(rec), "WireGuard")

    def test_parses_ipv6_endpoint(self) -> None:
        rec = profiles.parse_wireguard_conf(PLAIN_WG_IPV6_CONF, name="IPv6 WG")
        ob = rec["outbound"]
        self.assertEqual(ob["type"], "wireguard")
        self.assertEqual(ob["server"], "2001:db8::1")
        self.assertEqual(ob["server_port"], 51820)
        self.assertEqual(ob["private_key"], PRIV_KEY)
        self.assertEqual(ob["peer_public_key"], PUB_KEY)
        self.assertEqual(ob["local_address"], ["10.66.66.3/32"])
        self.assertNotIn("pre_shared_key", ob)
        self.assertNotIn("mtu", ob)

    def test_rejects_amneziawg_obfuscated_conf(self) -> None:
        with self.assertRaises(ValueError):
            profiles.parse_wireguard_conf(AWG_OBFUSCATED_CONF, name="AWG")

    def test_rejects_invalid_wireguard_configs(self) -> None:
        invalid_cases = [
            "",
            "[Interface]\nAddress = 10.0.0.2/32\n",
            PLAIN_WG_CONF.replace(PRIV_KEY, "not-a-valid-key", 1),
            PLAIN_WG_CONF.replace("198.51.100.1:51820", "198.51.100.1:0"),
            PLAIN_WG_CONF.replace("[Peer]", "[Peer]\n[Peer]"),
            PLAIN_WG_CONF.replace("MTU = 1380", "MTU = 575"),
            PLAIN_WG_CONF.replace("DNS = 1.1.1.1", "PostUp = echo oops"),
        ]
        for bad in invalid_cases:
            with self.subTest(bad=bad[:40]):
                with self.assertRaises(ValueError):
                    profiles.parse_wireguard_conf(bad)


class SingBoxWireGuardEndpointsTests(unittest.TestCase):
    def _build_multi(self, vpns: list[dict]) -> dict:
        with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            return core.build_multi_config(vpns, target="desktop")

    def _build_single(self, server: dict, mode: str = "vpn") -> dict:
        with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            return core.build_config(mode=mode, server=server, target="desktop")

    def test_build_multi_config_uses_endpoints_and_routes_only_rules(self) -> None:
        wg = _make_wg_server(
            enabled=True,
            vpn_mode="only",
            vpn_rules=["10.20.0.0/24", "ExampleApp.exe", "app.example.test"],
        )
        cfg = self._build_multi([wg])

        # Endpoints must hold the single WireGuard endpoint.
        endpoints = cfg.get("endpoints")
        self.assertIsInstance(endpoints, list)
        self.assertEqual(len(endpoints), 1)
        ep = endpoints[0]
        self.assertEqual(ep["type"], "wireguard")
        wg_tag = ep["tag"]
        self.assertTrue(wg_tag)
        self.assertEqual(ep["address"], ["10.66.66.2/32", "2001:db8:66::2/128"])
        self.assertEqual(ep["private_key"], PRIV_KEY)
        self.assertEqual(ep["mtu"], 1380)

        peers = ep.get("peers")
        self.assertIsInstance(peers, list)
        self.assertEqual(len(peers), 1)
        peer = peers[0]
        self.assertEqual(peer["address"], "198.51.100.1")
        self.assertEqual(peer["port"], 51820)
        self.assertEqual(peer["public_key"], PUB_KEY)
        self.assertEqual(peer["pre_shared_key"], PSK)
        self.assertIsInstance(peer.get("allowed_ips"), list)
        self.assertTrue(peer["allowed_ips"])

        # No legacy outbound of type wireguard.
        self.assertFalse(any(ob.get("type") == "wireguard" for ob in cfg.get("outbounds", [])))

        # Routing rules check.
        route = cfg["route"]
        rules = route["rules"]
        self.assertEqual(route["final"], "direct")

        cidr_idx = _route_rule_index(
            rules,
            lambda r: r.get("ip_cidr") == ["10.20.0.0/24"] and r.get("outbound") == wg_tag,
        )
        proc_idx = _route_rule_index(
            rules,
            lambda r: r.get("process_name") == ["ExampleApp.exe"] and r.get("outbound") == wg_tag,
        )
        dom_idx = _route_rule_index(
            rules,
            lambda r: r.get("domain_suffix") == ["app.example.test"] and r.get("outbound") == wg_tag,
        )
        private_idx = _route_rule_index(rules, lambda r: r.get("ip_is_private") is True)

        self.assertNotEqual(cidr_idx, -1, f"Missing CIDR route to {wg_tag}: {rules}")
        self.assertNotEqual(proc_idx, -1, f"Missing process_name route to {wg_tag}: {rules}")
        self.assertNotEqual(dom_idx, -1, f"Missing domain_suffix route to {wg_tag}: {rules}")
        self.assertNotEqual(private_idx, -1, f"Missing ip_is_private rule: {rules}")
        self.assertLess(cidr_idx, private_idx, "Office subnet 10.20.0.0/24 must route BEFORE ip_is_private")

    def test_build_config_converts_wireguard_outbound_to_endpoint(self) -> None:
        wg = _make_wg_server(enabled=True, vpn_mode="all", vpn_rules=[])
        cfg = self._build_single(wg, mode="vpn")

        endpoints = cfg.get("endpoints")
        self.assertIsInstance(endpoints, list)
        self.assertEqual(len(endpoints), 1)
        ep = endpoints[0]
        self.assertEqual(ep["type"], "wireguard")
        self.assertEqual(ep["address"], ["10.66.66.2/32", "2001:db8:66::2/128"])
        self.assertEqual(ep["private_key"], PRIV_KEY)
        self.assertEqual(ep["peers"][0]["address"], "198.51.100.1")
        self.assertEqual(ep["peers"][0]["port"], 51820)
        self.assertEqual(ep["peers"][0]["public_key"], PUB_KEY)
        self.assertFalse(any(ob.get("type") == "wireguard" for ob in cfg.get("outbounds", [])))

    def test_kill_switch_only_strict_when_off_rejects_app(self) -> None:
        wg = _make_wg_server(
            enabled=False,
            vpn_mode="only",
            vpn_rules=["ExampleApp.exe"],
            kill_switch=True,
            kill_switch_scope="only",
            kill_switch_strict_when_off=True,
            kill_switch_rules=["ExampleApp.exe"],
        )
        cfg = self._build_multi([wg])
        rules = cfg["route"]["rules"]
        self.assertIn({"process_name": ["ExampleApp.exe"], "action": "reject"}, rules)

    def test_non_wireguard_servers_do_not_add_endpoints(self) -> None:
        ss = {
            "id": "ss-1",
            "name": "SS Server",
            "host": "198.51.100.10",
            "enabled": True,
            "vpn_mode": "all",
            "vpn_rules": [],
            "ss": {
                "port": 8388,
                "method": "2022-blake3-aes-128-gcm",
                "password": PRIV_KEY,
            },
        }
        hy2 = {
            "id": "hy2-1",
            "name": "HY2 Server",
            "host": "198.51.100.11",
            "enabled": True,
            "vpn_mode": "only",
            "vpn_rules": ["example.com"],
            "outbound": {
                "type": "hysteria2",
                "server": "198.51.100.11",
                "server_port": 443,
                "password": "synthetic-password",
                "tls": {"enabled": True, "server_name": "example.com"},
            },
        }
        cfg_multi = self._build_multi([ss, hy2])
        self.assertNotIn("endpoints", cfg_multi)

        cfg_single = self._build_single(ss, mode="vpn")
        self.assertNotIn("endpoints", cfg_single)

    @unittest.skipUnless(SINGBOX_BIN.is_file(), "vendor/linux/sing-box not present")
    def test_singbox_check_accepts_generated_wireguard_multi_config(self) -> None:
        wg = _make_wg_server(
            enabled=True,
            vpn_mode="only",
            vpn_rules=["10.20.0.0/24", "ExampleApp.exe", "app.example.test"],
        )
        cfg = self._build_multi([wg])
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            proc = subprocess.run(
                [str(SINGBOX_BIN), "check", "-c", str(cfg_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"sing-box check failed (rc={proc.returncode}):\nstdout: {proc.stdout}\nstderr: {proc.stderr}",
            )


class WireGuardUiContractTests(unittest.TestCase):
    def test_native_proto_check_excludes_wireguard_and_keeps_awg_openvpn(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        match = re.search(r"function\s+_isNativeProtoSelected\s*\([^)]*\)\s*\{([^}]*)\}", html)
        self.assertIsNotNone(match, "_isNativeProtoSelected() not found in ui/index.html")
        body = match.group(1)
        self.assertNotIn("wireguard", body.lower())
        self.assertIn("amneziawg", body.lower())
        self.assertIn("openvpn", body.lower())

    def test_ed_native_hint_mentions_awg_openvpn_not_wireguard(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        match = re.search(r'id="edNativeHint"[^>]*>(.*?)</div>', html, flags=re.DOTALL)
        self.assertIsNotNone(match, "#edNativeHint not found in ui/index.html")
        hint_text = match.group(1)
        self.assertIn("AmneziaWG", hint_text)
        self.assertIn("OpenVPN", hint_text)
        self.assertNotIn("WireGuard", hint_text)


class WireGuardBundleParsingTests(unittest.TestCase):
    def test_bundle_amneziawg_without_obfuscation_imports_as_singbox_wireguard(self) -> None:
        bundle = {
            "obhod_bundle": "1",
            "profiles": [
                {
                    "type": "amneziawg",
                    "name": "Plain WG in Bundle",
                    "config": PLAIN_WG_CONF,
                }
            ],
        }
        servers, _ = profiles.parse_profiles_with_meta(json.dumps(bundle))
        self.assertEqual(len(servers), 1)
        rec = servers[0]
        self.assertNotIn("_native_protocol", rec)
        self.assertNotIn("awg_id", rec)
        self.assertEqual(rec["outbound"]["type"], "wireguard")
        self.assertEqual(rec["outbound"]["server"], "198.51.100.1")
        self.assertEqual(rec["outbound"]["server_port"], 51820)
        self.assertEqual(rec["outbound"]["private_key"], PRIV_KEY)
        self.assertEqual(rec["outbound"]["peer_public_key"], PUB_KEY)

    def test_bundle_amneziawg_with_obfuscation_stays_native(self) -> None:
        bundle = {
            "obhod_bundle": "1",
            "profiles": [
                {
                    "type": "amneziawg",
                    "name": "Obfuscated AWG",
                    "config": AWG_OBFUSCATED_CONF,
                }
            ],
        }
        servers, _ = profiles.parse_profiles_with_meta(json.dumps(bundle))
        self.assertEqual(len(servers), 1)
        rec = servers[0]
        self.assertEqual(rec.get("_native_protocol"), "amneziawg")
        self.assertNotIn("outbound", rec)


class WireGuardReviewRegressionTests(unittest.TestCase):
    def test_parse_wireguard_conf_split_tunnel_defaults_only_mode(self) -> None:
        split_conf = PLAIN_WG_CONF.replace(
            "AllowedIPs = 10.20.0.0/24, 0.0.0.0/0, ::/0",
            "AllowedIPs = 10.20.0.0/24, 10.21.0.0/24",
        )
        rec = profiles.parse_wireguard_conf(split_conf, name="Office Split")
        self.assertEqual(rec.get("vpn_mode"), "only")
        self.assertEqual(rec.get("vpn_rules"), ["10.20.0.0/24", "10.21.0.0/24"])

        full_rec = profiles.parse_wireguard_conf(PLAIN_WG_CONF, name="Full Tunnel")
        self.assertNotEqual(full_rec.get("vpn_mode"), "only")

    def test_split_wireguard_endpoints_allowed_ips_for_ipv4_and_ipv6(self) -> None:
        dual_ob = {
            "type": "wireguard",
            "tag": "wg-dual",
            "server": "198.51.100.1",
            "server_port": 51820,
            "private_key": PRIV_KEY,
            "peer_public_key": PUB_KEY,
            "local_address": ["10.66.66.2/32", "2001:db8:66::2/128"],
        }
        v4_ob = {
            "type": "wireguard",
            "tag": "wg-v4",
            "server": "198.51.100.2",
            "server_port": 51820,
            "private_key": PRIV_KEY,
            "peer_public_key": PUB_KEY,
            "local_address": ["10.66.66.3/32"],
        }
        remaining, endpoints = core._split_wireguard_endpoints([dual_ob, v4_ob])
        self.assertEqual(remaining, [])
        self.assertEqual(len(endpoints), 2)
        by_tag = {ep["tag"]: ep for ep in endpoints}
        self.assertIn("0.0.0.0/0", by_tag["wg-dual"]["peers"][0]["allowed_ips"])
        self.assertIn("::/0", by_tag["wg-dual"]["peers"][0]["allowed_ips"])
        self.assertEqual(by_tag["wg-v4"]["peers"][0]["allowed_ips"], ["0.0.0.0/0"])

    @unittest.skipUnless(SINGBOX_BIN.is_file(), "vendor/linux/sing-box not present")
    def test_singbox_check_accepts_hostname_endpoint_with_resolver_and_reserved(self) -> None:
        wg = _make_wg_server(
            enabled=True,
            vpn_mode="only",
            vpn_rules=["10.20.0.0/24"],
        )
        wg["host"] = "wg.example.test"
        wg["outbound"]["server"] = "wg.example.test"
        wg["outbound"]["reserved"] = [1, 2, 3]

        with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            cfg = core.build_multi_config([wg], target="desktop")

        ep = cfg["endpoints"][0]
        self.assertEqual(ep["peers"][0]["address"], "wg.example.test")
        self.assertEqual(ep["peers"][0]["reserved"], [1, 2, 3])
        self.assertEqual(ep.get("domain_resolver"), "dns-local")

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            proc = subprocess.run(
                [str(SINGBOX_BIN), "check", "-c", str(cfg_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"sing-box check failed (rc={proc.returncode}):\nstdout: {proc.stdout}\nstderr: {proc.stderr}",
            )

    def test_bundle_wireguard_and_wg_types_import_plain_conf(self) -> None:
        for kind in ("wireguard", "wg"):
            with self.subTest(kind=kind):
                bundle = {
                    "obhod_bundle": "1",
                    "profiles": [
                        {
                            "type": kind,
                            "name": f"Plain {kind}",
                            "config": PLAIN_WG_CONF,
                        }
                    ],
                }
                servers, _ = profiles.parse_profiles_with_meta(json.dumps(bundle))
                self.assertEqual(len(servers), 1)
                rec = servers[0]
                self.assertNotIn("_native_protocol", rec)
                self.assertNotIn("awg_id", rec)
                self.assertEqual(rec["outbound"]["type"], "wireguard")
                self.assertEqual(rec["outbound"]["server"], "198.51.100.1")
                self.assertEqual(rec["outbound"]["server_port"], 51820)


class SaveVpnWireGuardMigrationTests(unittest.TestCase):
    def _make_bridge(self):
        import obhod_webview
        return obhod_webview.ObhodBridge()

    def _with_temp_app_dir(self, tmp: str):
        fake_plat = mock.MagicMock()
        fake_plat.app_dir.return_value = Path(tmp)
        fake_plat.protect_file.return_value = None
        return mock.patch.object(core, "plat", fake_plat)

    def test_save_vpn_migrates_awg_id_to_outbound_with_modified_config(self) -> None:
        awg_id = "a" * 32
        modified_conf = PLAIN_WG_CONF.replace("198.51.100.1:51820", "198.51.100.99:51821")
        with tempfile.TemporaryDirectory() as tmp, self._with_temp_app_dir(tmp):
            conf_dir = Path(tmp) / "obhod-amnezia"
            conf_dir.mkdir(parents=True)
            conf_file = conf_dir / f"{awg_id}.conf"
            conf_file.write_text(PLAIN_WG_CONF, encoding="utf-8")
            core.save_servers({
                "active": "wg-old",
                "servers": [{
                    "id": "wg-old",
                    "name": "Legacy WG",
                    "host": "198.51.100.1",
                    "added": "2026-12-01",
                    "awg_id": awg_id,
                    "enabled": False,
                }],
            })
            bridge = self._make_bridge()
            res = bridge.save_vpn({
                "id": "wg-old",
                "name": "Migrated WG",
                "config": modified_conf,
                "mode": "only",
                "rules": "10.20.0.0/24",
            })
            self.assertTrue(res.get("ok"), res)
            saved = next(s for s in core.list_servers() if s["id"] == "wg-old")
            self.assertNotIn("awg_id", saved)
            self.assertEqual(saved["outbound"]["type"], "wireguard")
            self.assertEqual(saved["outbound"]["server"], "198.51.100.99")
            self.assertEqual(saved["outbound"]["server_port"], 51821)
            self.assertEqual(saved["host"], "198.51.100.99")
            self.assertFalse(conf_file.exists())

    def test_save_vpn_migrates_awg_id_to_outbound_with_empty_raw_cfg(self) -> None:
        awg_id = "b" * 32
        with tempfile.TemporaryDirectory() as tmp, self._with_temp_app_dir(tmp):
            conf_dir = Path(tmp) / "obhod-amnezia"
            conf_dir.mkdir(parents=True)
            conf_file = conf_dir / f"{awg_id}.conf"
            conf_file.write_text(PLAIN_WG_CONF, encoding="utf-8")
            core.save_servers({
                "active": "wg-old2",
                "servers": [{
                    "id": "wg-old2",
                    "name": "Legacy WG 2",
                    "host": "198.51.100.1",
                    "added": "2026-12-01",
                    "awg_id": awg_id,
                    "enabled": False,
                }],
            })
            bridge = self._make_bridge()
            res = bridge.save_vpn({
                "id": "wg-old2",
                "name": "Migrated WG 2",
                "config": "",
                "mode": "all",
                "rules": "",
            })
            self.assertTrue(res.get("ok"), res)
            saved = next(s for s in core.list_servers() if s["id"] == "wg-old2")
            self.assertNotIn("awg_id", saved)
            self.assertEqual(saved["outbound"]["type"], "wireguard")
            self.assertEqual(saved["outbound"]["server"], "198.51.100.1")
            self.assertFalse(conf_file.exists())

    def test_save_vpn_invalid_mode_keeps_awg_id_and_conf_file(self) -> None:
        awg_id = "c" * 32
        with tempfile.TemporaryDirectory() as tmp, self._with_temp_app_dir(tmp):
            conf_dir = Path(tmp) / "obhod-amnezia"
            conf_dir.mkdir(parents=True)
            conf_file = conf_dir / f"{awg_id}.conf"
            conf_file.write_text(PLAIN_WG_CONF, encoding="utf-8")
            core.save_servers({
                "active": "wg-invalid-mode",
                "servers": [{
                    "id": "wg-invalid-mode",
                    "name": "Keep Me",
                    "host": "198.51.100.1",
                    "added": "2026-12-01",
                    "awg_id": awg_id,
                    "enabled": False,
                }],
            })
            bridge = self._make_bridge()
            res = bridge.save_vpn({
                "id": "wg-invalid-mode",
                "name": "Keep Me",
                "config": PLAIN_WG_CONF,
                "mode": "bogus_mode",
                "rules": "",
            })
            self.assertFalse(res.get("ok"))
            saved = next(s for s in core.list_servers() if s["id"] == "wg-invalid-mode")
            self.assertEqual(saved.get("awg_id"), awg_id)
            self.assertTrue(conf_file.exists())

    def test_save_vpn_editing_migrated_wireguard_updates_outbound_and_host(self) -> None:
        updated_conf = PLAIN_WG_CONF.replace("198.51.100.1:51820", "198.51.100.77:51825")
        with tempfile.TemporaryDirectory() as tmp, self._with_temp_app_dir(tmp):
            initial = profiles.parse_wireguard_conf(PLAIN_WG_CONF, name="Editable WG")
            initial["enabled"] = False
            core.save_servers({"active": initial["id"], "servers": [initial]})

            bridge = self._make_bridge()
            res = bridge.save_vpn({
                "id": initial["id"],
                "name": "Editable WG",
                "config": updated_conf,
                "mode": "only",
                "rules": "10.20.0.0/24",
            })
            self.assertTrue(res.get("ok"), res)
            saved = next(s for s in core.list_servers() if s["id"] == initial["id"])
            self.assertNotIn("awg_id", saved)
            self.assertEqual(saved["host"], "198.51.100.77")
            self.assertEqual(saved["outbound"]["server"], "198.51.100.77")
            self.assertEqual(saved["outbound"]["server_port"], 51825)

    def test_save_vpn_add_plain_wg_creates_singbox_and_obfuscated_keeps_awg_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, self._with_temp_app_dir(tmp):
            core.save_servers({"active": "", "servers": []})
            bridge = self._make_bridge()
            with mock.patch.object(core, "start_multi_obhod", return_value=(True, "ok")):
                res_wg = bridge.save_vpn({
                    "name": "New Plain WG",
                    "config": PLAIN_WG_CONF,
                    "mode": "only",
                    "rules": "10.20.0.0/24",
                })
                res_awg = bridge.save_vpn({
                    "name": "New Obfuscated AWG",
                    "config": AWG_OBFUSCATED_CONF,
                    "mode": "all",
                    "rules": "",
                })
            self.assertTrue(res_wg.get("ok"), res_wg)
            self.assertTrue(res_awg.get("ok"), res_awg)
            by_name = {s["name"]: s for s in core.list_servers()}
            self.assertNotIn("awg_id", by_name["New Plain WG"])
            self.assertEqual(by_name["New Plain WG"]["outbound"]["type"], "wireguard")
            self.assertIn("awg_id", by_name["New Obfuscated AWG"])
            self.assertNotIn("outbound", by_name["New Obfuscated AWG"])


if __name__ == "__main__":
    unittest.main()
