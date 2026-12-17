import hashlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import obhod_core as core
import obhod_failover as failover
import obhod_profiles as profiles
import obhod_updater as updater

UUID = "490fdb02-1bc4-4a14-99eb-8966b148eda0"


class OBHODv3MultiTests(unittest.TestCase):
    def test_multi_vpn_priority_only_overrides_all_and_office_subnet(self):
        with TemporaryDirectory() as tmp:
            stub_plat = SimpleNamespace(app_dir=lambda: Path(tmp), protect_file=lambda _p: None)
            with patch.object(core, "plat", stub_plat):
                v_all = profiles.parse_profiles(f"vless://{UUID}@192.0.2.1:443?security=tls&sni=nl.example.com#NL")[0]
                v_office = profiles.parse_profiles(f"trojan://pass@192.0.2.2:443?sni=office.example.com#Office")[0]
                v_us = profiles.parse_profiles(f"hy2://pass@192.0.2.3:2080?sni=us.example.com#US")[0]
                core.add_server(v_all)
                core.add_server(v_office)
                core.add_server(v_us)

                core.update_vpn(v_all["id"], enabled=True, vpn_mode="all")
                core.update_vpn(v_office["id"], enabled=True, vpn_mode="only", vpn_rules=["git.office.local", "10.20.0.0/16"])
                core.update_vpn(v_us["id"], enabled=True, vpn_mode="only", vpn_rules=["youtube.com", "discord.exe"])

                cfg = core.build_multi_config()
                rules = cfg["route"]["rules"]
                priv_idx = next(i for i, r in enumerate(rules) if r.get("ip_is_private") is True)
                office_cidr_idx = next(i for i, r in enumerate(rules) if r.get("ip_cidr") == ["10.20.0.0/16"])
                yt_rule = next(r for r in rules if r.get("domain_suffix") == ["youtube.com"])
                app_rule = next(r for r in rules if r.get("process_name") == ["discord.exe"])

                # Office private subnet must be routed BEFORE ip_is_private direct rule
                self.assertLess(office_cidr_idx, priv_idx)
                # YouTube and Office go to distinct outbounds, NOT the 'all' final outbound
                self.assertNotEqual(yt_rule["outbound"], cfg["route"]["final"])
                self.assertEqual(yt_rule["outbound"], app_rule["outbound"])
                self.assertNotEqual(rules[office_cidr_idx]["outbound"], yt_rule["outbound"])
                # Office 10.20.0.0/16 must be subtracted from TUN route_exclude_address
                self.assertNotIn("10.0.0.0/8", cfg["inbounds"][0]["route_exclude_address"])

    def test_per_vpn_failover_and_auto_return(self):
        now = [100.0]
        mgr = failover.PerVpnFailoverManager(threshold=2, recover_threshold=2, cooldown_sec=10, auto_return=True, clock=lambda: now[0])
        self.assertEqual(mgr.record("v1", None, backup_id="b1"), (False, None))
        self.assertEqual(mgr.record("v1", None, backup_id="b1"), (True, "b1"))
        self.assertEqual(mgr.overrides(), {"v1": "b1"})

        # Primary recovers after cooldown
        now[0] += 15.0
        self.assertEqual(mgr.record("v1", 25, backup_id="b1"), (False, "b1"))
        self.assertEqual(mgr.record("v1", 24, backup_id="b1"), (True, None))
        self.assertEqual(mgr.overrides(), {})

    def test_updater_semver_and_check_for_update(self):
        self.assertGreater(updater.parse_semver("v3.1.0"), updater.parse_semver("3.0.0"))
        self.assertEqual(updater.parse_semver("3.2"), (3, 2, 0))

        payload = json.dumps({
            "tag_name": "v3.1.0",
            "html_url": "https://github.com/krammyy/obhod-vps/releases/tag/v3.1.0",
            "body": "Release notes",
            "assets": [
                {"name": "OBHOD.exe", "browser_download_url": "https://github.com/krammyy/obhod-vps/releases/download/v3.1.0/OBHOD.exe"},
                {"name": "obhod-vps_3.1.0_amd64.deb", "browser_download_url": "https://github.com/krammyy/obhod-vps/releases/download/v3.1.0/obhod-vps_3.1.0_amd64.deb"},
            ],
        }).encode()

        with patch.object(updater.urllib.request, "urlopen", return_value=io.BytesIO(payload)):
            res_win = updater.check_for_update(current_version="3.0.0", platform="win32")
            self.assertTrue(res_win["available"])
            self.assertEqual(res_win["latest"], "3.1.0")
            self.assertEqual(res_win["asset_name"], "OBHOD.exe")

        with patch.object(updater.urllib.request, "urlopen", return_value=io.BytesIO(payload)):
            res_lin = updater.check_for_update(current_version="3.0.0", platform="linux")
            self.assertEqual(res_lin["asset_name"], "obhod-vps_3.1.0_amd64.deb")

    def test_updater_download_verifies_sha256(self):
        body = b"obhod-binary-bytes"
        good_hash = hashlib.sha256(body).hexdigest()
        with TemporaryDirectory() as tmp:
            with patch.object(updater.urllib.request, "urlopen", return_value=io.BytesIO(body)):
                out = updater.download_update("https://example.com/OBHOD.exe", Path(tmp), expected_sha256=good_hash)
                self.assertEqual(out.read_bytes(), body)
            with patch.object(updater.urllib.request, "urlopen", return_value=io.BytesIO(body)):
                with self.assertRaises(ValueError):
                    updater.download_update("https://example.com/OBHOD.exe", Path(tmp), expected_sha256="0" * 64)

    def test_system_apps_extractor_and_listing(self):
        self.assertEqual(
            core._extract_exe_from_win_value(r'"C:\Program Files\Google\Chrome\Application\chrome.exe",0'),
            "chrome.exe",
        )
        self.assertEqual(core._extract_exe_from_win_value(r"C:\App\unins000.exe"), "")
        apps = core.list_system_apps()
        self.assertIsInstance(apps, list)
        for item in apps[:10]:
            self.assertIn("process", item)
            self.assertIn("name", item)
            self.assertIn("running", item)
            self.assertIn("kind", item)

    def test_failover_measure_server_latency_uses_timeout_ms(self):
        srv = {
            "id": "s1",
            "name": "Primary",
            "host": "1.1.1.1",
            "outbound": {"type": "vless", "server": "1.1.1.1", "server_port": 443},
        }
        seen = {}

        def fake_tcp_ping(host, port=443, timeout_ms=2000, *, bypass_tun=False):
            seen["host"] = host
            seen["port"] = port
            seen["timeout_ms"] = timeout_ms
            seen["bypass_tun"] = bypass_tun
            return 42

        with patch.object(failover.net, "tcp_ping", side_effect=fake_tcp_ping):
            rtt = failover.measure_server_latency(srv, timeout=1.5)
        self.assertEqual(rtt, 42)
        self.assertEqual(seen, {"host": "1.1.1.1", "port": 443, "timeout_ms": 1500, "bypass_tun": True})

    def test_webview_bridge_tick_and_settings_skips_unchanged_autostart(self):
        import obhod_webview as wv

        with TemporaryDirectory() as tmp:
            autostart_calls = []

            class DummyPlat:
                def app_dir(self):
                    return Path(tmp)

                def protect_file(self, path):
                    pass

                def set_autostart(self, enabled):
                    autostart_calls.append(enabled)

            old_plat = core.plat
            core.set_platform(DummyPlat())
            try:
                bridge = wv.ObhodBridge()
                t1 = bridge.get_live_tick()
                self.assertIn("log_seq", t1)
                self.assertIn("logs", t1)
                self.assertIn("latencies", t1)
                t2 = bridge.get_live_tick(t1["log_seq"])
                self.assertNotIn("logs", t2)

                res = bridge.save_settings({
                    "kill_switch": False,
                    "auto_return": True,
                    "autostart": False,
                    "diagnostic": True,
                    "auto_update": True,
                    "log_dir": "",
                    "doh_server": "1.1.1.1",
                    "mtu": "1400",
                    "failover_threshold": "3",
                })
                self.assertTrue(res["ok"])
                self.assertEqual(res["options"]["log_level"], "diagnostic")
                self.assertEqual(autostart_calls, [])
            finally:
                core.set_platform(old_plat)
