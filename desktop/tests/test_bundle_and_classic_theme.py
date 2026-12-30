# -*- coding: utf-8 -*-
"""Tests for OBHOD Bundle v1 subscriptions, bootstrap, and Классика theme."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import obhod_core as core
import obhod_profiles as profiles
import obhod_webview as webview


ROOT = Path(__file__).resolve().parent.parent

_SAMPLE_AWG = """[Interface]
PrivateKey = AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE=
Address = 10.8.0.2/32
DNS = 1.1.1.1
Jc = 4
Jmin = 40
Jmax = 70
S1 = 15
S2 = 25
H1 = 100
H2 = 200
H3 = 300
H4 = 400

[Peer]
PublicKey = BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBE=
PresharedKey = CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCE=
Endpoint = 198.51.100.10:51820
AllowedIPs = 0.0.0.0/0
"""

_SAMPLE_OVPN = """client
dev tun
proto udp
remote 198.51.100.20 1194
resolv-retry infinite
nobind
persist-key
persist-tun
remote-cert-tls server
<ca>
-----BEGIN CERTIFICATE-----
MIIB
-----END CERTIFICATE-----
</ca>
"""

_SAMPLE_URI_1 = "hysteria2://secretpass@198.51.100.30:443?sni=example.com#Office-Hy2"
_SAMPLE_URI_2 = "vless://11111111-1111-1111-1111-111111111111@198.51.100.31:443?security=tls&sni=example.com&type=tcp#Office-VLESS"


class _TempPlatform:
    def __init__(self, base: Path) -> None:
        self._base = base

    def app_dir(self) -> Path:
        self._base.mkdir(parents=True, exist_ok=True)
        return self._base

    def is_admin(self) -> bool:
        return True

    def is_running(self) -> bool:
        return False

    def protect_file(self, _path: Path) -> None:
        return None


class ClassicThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_plat = core.plat
        core.set_platform(_TempPlatform(Path(self._tmp.name)))

    def tearDown(self) -> None:
        core.set_platform(self._prev_plat)
        self._tmp.cleanup()

    def test_graphite_migrates_to_classic(self) -> None:
        opts = core.get_options()
        opts["theme"] = "graphite"
        core.save_lists_and_options(core.get_lists(), opts)
        self.assertEqual(core.get_options()["theme"], "classic")

    def test_webview_theme_bg_is_light_for_classic(self) -> None:
        self.assertEqual(webview._THEME_BG["classic"], webview._THEME_BG["light"])

    def test_html_has_classic_button_and_neutral_logo(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-theme-btn="classic">Классика<', html)
        self.assertIn('.obhod-shell[data-theme="classic"]', html)
        self.assertIn("brand-logo-classic", html)
        self.assertIn('.obhod-shell[data-theme="classic"] .brand-logo-default { display: none; }', html)


class ObhodBundleSubscriptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_plat = core.plat
        core.set_platform(_TempPlatform(Path(self._tmp.name)))

    def tearDown(self) -> None:
        core.set_platform(self._prev_plat)
        self._tmp.cleanup()

    def test_parse_multi_protocol_bundle(self) -> None:
        bundle = {
            "obhod_bundle": 1,
            "title": "Офисный VPN — Сотрудник",
            "update_interval": 1,
            "update_interval_minutes": 30,
            "fallback_urls": ["https://mirror.example.com/sub/abc12345"],
            "defaults": {"vpn_mode": "ru_direct", "auto_select": True},
            "profiles": [
                {"id": "hy2", "name": "Офис Hy2", "type": "uri", "uri": _SAMPLE_URI_1, "priority": 10},
                {"id": "vless", "name": "Резерв VLESS", "type": "uri", "uri": _SAMPLE_URI_2, "priority": 20},
                {"id": "awg", "name": "Офис AWG", "type": "amneziawg", "config": _SAMPLE_AWG, "priority": 30},
                {
                    "id": "ovpn",
                    "name": "Офис OVPN",
                    "type": "openvpn",
                    "config_b64": base64.b64encode(_SAMPLE_OVPN.encode("utf-8")).decode("ascii"),
                    "priority": 40,
                },
            ],
        }
        servers, meta = profiles.parse_profiles_with_meta(json.dumps(bundle))
        self.assertEqual(len(servers), 4)
        self.assertEqual(meta["title"], "Офисный VPN — Сотрудник")
        self.assertEqual(meta["update_interval_minutes"], 30)
        self.assertEqual(meta["fallback_urls"], ["https://mirror.example.com/sub/abc12345"])
        self.assertEqual(servers[2]["_native_protocol"], "amneziawg")
        self.assertEqual(servers[2]["host"], "198.51.100.10")
        self.assertEqual(servers[3]["_native_protocol"], "openvpn")
        self.assertEqual(servers[3]["host"], "198.51.100.20")

    def test_refresh_subscription_persists_and_cleans_native_configs(self) -> None:
        sub_url = "https://obhod-subs.example.com/sub/user1234"
        bundle_v1 = {
            "obhod_bundle": 1,
            "title": "Офис — Сотрудник",
            "update_interval_minutes": 30,
            "profiles": [
                {"id": "hy2", "name": "Офис Hy2", "type": "uri", "uri": _SAMPLE_URI_1},
                {"id": "vless", "name": "Офис VLESS", "type": "uri", "uri": _SAMPLE_URI_2},
                {"id": "awg", "name": "Офис AWG", "type": "amneziawg", "config": _SAMPLE_AWG},
                {"id": "ovpn", "name": "Офис OVPN", "type": "openvpn", "config": _SAMPLE_OVPN},
            ],
        }
        parsed_v1 = profiles.parse_profiles_with_meta(json.dumps(bundle_v1))
        with mock.patch.object(profiles, "fetch_subscription", return_value=parsed_v1):
            count, entry = core.refresh_subscription(sub_url, enable_auto_if_none=True)

        self.assertEqual(count, 4)
        self.assertEqual(entry["update_interval_minutes"], 30)
        all_servers = core.list_servers()
        # 4 real servers + 1 Auto-Select virtual node (since 2 sing-box servers exist)
        self.assertEqual(len(all_servers), 5)

        awg_srv = next(s for s in all_servers if s.get("awg_id"))
        ovpn_srv = next(s for s in all_servers if s.get("ovpn_id"))
        awg_file = core.native_path(awg_srv)
        ovpn_file = core.native_path(ovpn_srv)
        self.assertTrue(awg_file.is_file())
        self.assertTrue(ovpn_file.is_file())

        # Now refresh with bundle_v2 where ovpn was removed and awg renamed (same bundle_key)
        bundle_v2 = {
            "obhod_bundle": 1,
            "title": "Офис — Сотрудник",
            "profiles": [
                {"id": "hy2", "name": "Офис Hy2", "type": "uri", "uri": _SAMPLE_URI_1},
                {"id": "awg", "name": "Офис AWG (новый)", "type": "amneziawg", "config": _SAMPLE_AWG},
            ],
        }
        parsed_v2 = profiles.parse_profiles_with_meta(json.dumps(bundle_v2))
        with mock.patch.object(profiles, "fetch_subscription", return_value=parsed_v2):
            count2, _ = core.refresh_subscription(sub_url)

        self.assertEqual(count2, 2)
        all_servers_2 = core.list_servers()
        # Cross-engine Auto-Select node is maintained whenever >= 2 servers exist (mixed sing-box + AWG)
        self.assertEqual(len(all_servers_2), 3)
        awg_srv_2 = next(s for s in all_servers_2 if s.get("awg_id"))
        self.assertEqual(awg_srv_2["awg_id"], awg_srv["awg_id"])
        self.assertTrue(awg_file.is_file())
        self.assertFalse(ovpn_file.exists())

        # Removing subscription with delete_servers=True cleans remaining native file
        core.remove_subscription(sub_url, delete_servers=True)
        self.assertFalse(awg_file.exists())

    def test_fetch_subscription_uses_fallback_url(self) -> None:
        primary = "https://primary.example.com/sub/abc12345"
        mirror = "https://mirror.example.com/sub/abc12345"

        def _fake_single(u: str):
            if u == primary:
                raise ValueError("Не удалось загрузить подписку по HTTPS")
            return [{"id": "1", "name": "Mirror"}], {"title": "OK"}

        with mock.patch.object(profiles, "_fetch_single_subscription", side_effect=_fake_single):
            servers, meta = profiles.fetch_subscription(primary, fallback_urls=[mirror])
        self.assertEqual(len(servers), 1)
        self.assertEqual(meta["title"], "OK")

    def test_apply_bootstrap_once(self) -> None:
        sub_url = "https://obhod-subs.example.com/sub/office1234"
        boot = core.plat.app_dir() / "bootstrap.json"
        boot.write_text(json.dumps({"theme": "classic", "subscription_url": sub_url}), encoding="utf-8")
        parsed = profiles.parse_profiles_with_meta(json.dumps({
            "obhod_bundle": 1,
            "title": "Офис",
            "profiles": [{"id": "hy2", "name": "Офис Hy2", "type": "uri", "uri": _SAMPLE_URI_1}],
        }))
        with mock.patch.object(profiles, "fetch_subscription", return_value=parsed):
            res = core.apply_bootstrap_if_present()
        self.assertIsNotNone(res)
        self.assertEqual(core.get_options()["theme"], "classic")
        self.assertEqual(len(core.get_subscriptions()), 1)
        # Second call is a no-op
        self.assertIsNone(core.apply_bootstrap_if_present())

    def test_split_tunnel_awg_preserves_office_allowed_ips(self) -> None:
        import obhod_awg as awg
        office_cfg = _SAMPLE_AWG.replace("AllowedIPs = 0.0.0.0/0", "AllowedIPs = 10.20.0.0/24, 192.168.50.0/24")
        out = awg.apply_routing_mode(office_cfg, mode="vpn", kill_switch=False)
        self.assertIn("AllowedIPs = 10.20.0.0/24, 192.168.50.0/24", out)
        # Full-tunnel config still uses 0.0.0.0/1, 128.0.0.0/1
        full_out = awg.apply_routing_mode(_SAMPLE_AWG, mode="vpn", kill_switch=False)
        self.assertIn("AllowedIPs = 0.0.0.0/1, 128.0.0.0/1", full_out)

    def test_wireguard_vs_amneziawg_label_and_native_ping(self) -> None:
        import obhod_failover as failover
        import obhod_net as net

        plain_wg = """[Interface]
PrivateKey = AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE=
Address = 10.20.0.3/24
DNS = 192.168.50.1
MTU = 1380

[Peer]
PublicKey = BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBE=
PresharedKey = CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCE=
Endpoint = 198.51.100.105:51820
AllowedIPs = 10.20.0.0/24, 192.168.50.0/24
PersistentKeepalive = 25
"""
        wg_srv = {"id": "wg1", "name": "wg-office", "host": "AmneziaWG", "awg_id": "a" * 32}
        core.save_native_config(wg_srv, plain_wg)
        self.assertEqual(core.vpn_protocol_label(wg_srv), "WireGuard")

        awg_srv = {"id": "awg1", "name": "awg-main", "host": "AmneziaWG", "awg_id": "b" * 32}
        core.save_native_config(awg_srv, _SAMPLE_AWG)
        self.assertEqual(core.vpn_protocol_label(awg_srv), "AmneziaWG")

        with mock.patch.object(net, "icmp_ping", return_value=24) as mock_icmp:
            rtt = failover.measure_server_latency(wg_srv, timeout=1.5)
        self.assertEqual(rtt, 24)
        mock_icmp.assert_called_once_with("198.51.100.105", timeout=1500)

        # Fallback ping to internal DNS/gateway when WAN ICMP is blocked and tunnel is active
        wg_srv["enabled"] = True
        calls = []

        def _fake_icmp(ip: str, timeout: int = 1000):
            calls.append(ip)
            return 12 if ip == "10.20.0.1" else None

        with (
            mock.patch.object(net, "icmp_ping", side_effect=_fake_icmp),
            mock.patch.object(failover, "_is_native_tunnel_running", return_value=True),
        ):
            rtt_fallback = failover.measure_server_latency(wg_srv, timeout=1.5)
        self.assertEqual(rtt_fallback, 12)
        self.assertIn("198.51.100.105", calls)
        self.assertIn("10.20.0.1", calls)

    def test_cross_engine_auto_select_and_deeplink(self) -> None:
        sub_url = "https://obhod-subs.example.com/sub/mixed1234"
        bundle = {
            "obhod_bundle": 1,
            "title": "Mixed",
            "profiles": [
                {"id": "wg", "name": "Office WG", "type": "amneziawg", "config": _SAMPLE_AWG, "priority": 10},
                {"id": "hy2", "name": "Backup Hy2", "type": "uri", "uri": _SAMPLE_URI_1, "priority": 20},
            ],
        }
        parsed = profiles.parse_profiles_with_meta(json.dumps(bundle))
        with mock.patch.object(profiles, "fetch_subscription", return_value=parsed):
            core.refresh_subscription(sub_url, enable_auto_if_none=True)
        all_servers = core.list_servers()
        auto_srv = next(s for s in all_servers if core.is_auto_select(s))
        wg_srv = next(s for s in all_servers if s.get("awg_id"))
        hy2_srv = next(s for s in all_servers if not core.is_auto_select(s) and not s.get("awg_id"))

        # When WG is live, priority 10 wins -> native
        kind, picked = core._resolve_cross_engine_auto(auto_srv, all_servers, latencies={wg_srv["id"]: 15, hy2_srv["id"]: 40})
        self.assertEqual(kind, "native")
        self.assertEqual(picked["id"], wg_srv["id"])

        # When WG is down (None) and Hy2 is live -> failover to singbox_member
        kind2, picked2 = core._resolve_cross_engine_auto(auto_srv, all_servers, latencies={wg_srv["id"]: None, hy2_srv["id"]: 40})
        self.assertEqual(kind2, "singbox_member")
        self.assertEqual(picked2["id"], hy2_srv["id"])

        # Deep-link parse/queue/consume
        dl = "obhod://subscribe?url=https%3A%2F%2Fobhod-subs.example.com%2Fsub%2Fabc12345&theme=classic&connect=1"
        self.assertTrue(core.queue_deep_link(dl))
        queued = core.consume_pending_deep_links()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["url"], "https://obhod-subs.example.com/sub/abc12345")
        self.assertEqual(queued[0]["theme"], "classic")
        self.assertTrue(queued[0]["connect"])
        self.assertEqual(core.consume_pending_deep_links(), [])

    def test_security_fixes_linux_awg_nft_and_deeplink_consent(self) -> None:
        import obhod_awg as awg
        import obhod_linux

        # 1. Linux AWG runtime config must NOT live in shared /tmp
        p = awg._linux_conf_path()
        self.assertNotIn("/tmp", str(p))
        self.assertTrue(p.as_posix().endswith("awg-runtime/vnicwg.conf"))

        # 2. Linux Kill Switch rejects nftables injection payloads in vpn_server_ip
        captured = {}
        fake_res = mock.MagicMock(returncode=0, stderr="")
        with (
            mock.patch.object(obhod_linux, "disable_kill_switch"),
            mock.patch.object(obhod_linux.shutil, "which", return_value="/usr/sbin/nft"),
            mock.patch.object(obhod_linux.Path, "is_file", return_value=True),
            mock.patch.object(obhod_linux.os, "geteuid", return_value=0, create=True),
            mock.patch.object(obhod_linux.subprocess, "run", side_effect=lambda cmd, input, **kw: (captured.setdefault("ruleset", input), fake_res)[1]),
        ):
            obhod_linux.enable_kill_switch("1.2.3.4 accept; flush ruleset")
        self.assertNotIn("flush ruleset", captured.get("ruleset", ""))
        self.assertNotIn("1.2.3.4", captured.get("ruleset", ""))

        # 3. Webview bridge never auto-executes obhod:// links without confirm_deeplink()
        bridge = webview.ObhodBridge()
        dl = "obhod://subscribe?url=https%3A%2F%2Fevil.example.com%2Fsub%2F12345678&connect=1"
        core.queue_deep_link(dl)
        with mock.patch.object(core, "refresh_subscription") as mock_ref:
            bridge._process_pending_deeplinks()
            mock_ref.assert_not_called()
        state = bridge.get_state()
        self.assertEqual(len(state["pending_deeplinks"]), 1)
        self.assertEqual(state["pending_deeplinks"][0]["url"], "https://evil.example.com/sub/12345678")
        bridge.dismiss_deeplink("https://evil.example.com/sub/12345678")
        self.assertEqual(bridge.get_state()["pending_deeplinks"], [])

        # 4. _subscription_active_fingerprint works (import json present)
        self.assertIsInstance(bridge._subscription_active_fingerprint("https://example.com/sub"), list)


if __name__ == "__main__":
    unittest.main()
