# -*- coding: utf-8 -*-
"""Comprehensive v3.1.0 tests: sing-box-lx XHTTP, SHA256 sync, subscription groups, urltest."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import obhod_core as core
import obhod_failover as failover
import obhod_profiles as profiles
import obhod_win


ROOT = Path(__file__).resolve().parent.parent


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


class V31CoreAndBinaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_plat = core.plat
        core.set_platform(_TempPlatform(Path(self._tmp.name)))

    def tearDown(self) -> None:
        core.set_platform(self._prev_plat)
        self._tmp.cleanup()

    def test_windows_singbox_sha256_matches_vendor_binary(self) -> None:
        exe = ROOT / "vendor" / "sing-box.exe"
        if not exe.is_file():
            self.skipTest("windows sing-box binary not present")
        actual = hashlib.sha256(exe.read_bytes()).hexdigest().upper()
        self.assertEqual(
            obhod_win.SINGBOX_SHA256,
            actual,
            "obhod_win.SINGBOX_SHA256 is out of sync with desktop/vendor/sing-box.exe!",
        )

    def test_ensure_singbox_replaces_locked_old_binary(self) -> None:
        tmp_dir = Path(self._tmp.name)
        dest = tmp_dir / obhod_win.SINGBOX_EXE
        dest.write_bytes(b"old-singbox-binary")
        src = tmp_dir / "bundled-sing-box.exe"
        src.write_bytes(b"new-singbox-lx-binary")
        new_hash = hashlib.sha256(src.read_bytes()).hexdigest().upper()

        real_copy2 = obhod_win.shutil.copy2
        fail_if_exists = {"calls": 0}

        def _flaky_copy(s, d, *args, **kwargs):
            if Path(d).exists():
                fail_if_exists["calls"] += 1
                raise PermissionError(13, "WinError 32: file in use")
            return real_copy2(s, d, *args, **kwargs)

        with (
            mock.patch.object(obhod_win, "app_dir", return_value=tmp_dir),
            mock.patch.object(obhod_win, "bundled_singbox", return_value=src),
            mock.patch.object(obhod_win, "SINGBOX_SHA256", new_hash),
            mock.patch.object(obhod_win, "stop_singbox") as mock_stop,
            mock.patch.object(obhod_win.time, "sleep", return_value=None),
            mock.patch.object(obhod_win.shutil, "copy2", side_effect=_flaky_copy),
        ):
            out = obhod_win.ensure_singbox()
            self.assertEqual(out, dest)
            self.assertEqual(dest.read_bytes(), b"new-singbox-lx-binary")
            mock_stop.assert_called_once()
            self.assertTrue((tmp_dir / "sing-box.old.exe").is_file())

    def test_linux_singbox_binary_has_xhttp_tag(self) -> None:
        sb = ROOT / "vendor" / "linux" / "sing-box"
        if not sb.is_file():
            self.skipTest("linux sing-box binary not present")
        proc = subprocess.run([str(sb), "version"], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("with_xhttp", proc.stdout, "Linux sing-box binary must be built with with_xhttp")

    def test_parse_vless_xhttp_with_xmux_and_fm(self) -> None:
        extra = json.dumps({
            "xmux": {
                "cMaxReuseTimes": 0,
                "maxConcurrency": "16-32",
                "maxConnections": 0,
                "hKeepAlivePeriod": 0,
                "hMaxRequestTimes": "600-900",
                "hMaxReusableSecs": "1800-3000",
            },
            "noGRPCHeader": True,
        })
        from urllib.parse import quote
        link = (
            "vless://11111111-1111-1111-1111-111111111111@nl.example.com:443"
            "?encryption=none&type=xhttp&path=%2Fxhttp-path&mode=auto"
            f"&extra={quote(extra)}&security=reality&sni=example.com&fp=firefox"
            "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=12345678"
            "&flow=xtls-rprx-vision&fm=%7B%22tcp%22%3A%5B%5D%7D#NL%20XHTTP"
        )
        srvs = profiles.parse_profiles(link)
        self.assertEqual(len(srvs), 1)
        srv = srvs[0]
        self.assertEqual(srv["name"], "NL XHTTP")
        self.assertEqual(core.vpn_protocol_label(srv), "VLESS XHTTP")
        ob = srv["outbound"]
        self.assertNotIn("flow", ob, "Vision flow must be stripped for XHTTP transport")
        tr = ob["transport"]
        self.assertEqual(tr["type"], "xhttp")
        self.assertEqual(tr["mode"], "auto")
        self.assertEqual(tr["path"], "/xhttp-path")
        self.assertTrue(tr["no_grpc_header"])
        self.assertEqual(tr["xmux"]["max_concurrency"], "16-32")
        self.assertEqual(tr["xmux"]["h_max_request_times"], "600-900")
        self.assertNotIn("max_connections", tr["xmux"])

    def test_parse_vless_tcp_reality_vision_still_works(self) -> None:
        link = (
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.10:443"
            "?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.microsoft.com"
            "&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=abcdef01&type=tcp#Classic-VLESS"
        )
        srvs = profiles.parse_profiles(link)
        self.assertEqual(len(srvs), 1)
        srv = srvs[0]
        self.assertEqual(core.vpn_protocol_label(srv), "VLESS Reality")
        self.assertEqual(srv["outbound"]["flow"], "xtls-rprx-vision")
        self.assertNotIn("transport", srv["outbound"])
        obs, _ = core.build_outbounds(srv, "auto")
        self.assertEqual(obs[0]["tls"]["reality"]["key_share"], "classical")

    def test_subscription_group_refresh_preserves_routing_and_ks(self) -> None:
        sub_url = "https://sub.example.test/token123"
        sample_links = [
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.11:443?type=xhttp&mode=auto&path=%2Fx&security=reality&sni=example.com&fp=firefox&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Node-NL",
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.12:443?type=tcp&flow=xtls-rprx-vision&security=reality&sni=example.com&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Node-US",
        ]
        meta = {
            "title": "TestVPN",
            "upload": 1024,
            "download": 2048,
            "total": 1024 * 1024,
            "expire": 1999999999,
            "update_interval": 3,
            "support_url": "https://t.me/testsupport",
            "announce_url": "https://cabinet.example.test/",
        }

        def _fake_fetch(_url: str):
            return profiles.parse_profiles("\n".join(sample_links)), dict(meta)

        with mock.patch.object(profiles, "fetch_subscription", side_effect=_fake_fetch):
            count, entry = core.refresh_subscription(sub_url, enable_auto_if_none=True)
            self.assertEqual(count, 2)
            self.assertEqual(entry["name"], "TestVPN")
            self.assertEqual(entry["auto_update_hours"], 3)
            self.assertEqual(entry["support_url"], "https://t.me/testsupport")

            srvs = core.list_servers()
            self.assertEqual(len(srvs), 3)  # Auto-Select + 2 nodes
            auto_srv = next(s for s in srvs if core.is_auto_select(s))
            self.assertTrue(auto_srv["enabled"])

            # Customize routing and Kill Switch on Auto-Select
            core.update_vpn(
                auto_srv["id"],
                vpn_mode="only",
                vpn_rules=["claude.ai", "10.20.0.0/16"],
                kill_switch=True,
                kill_switch_scope="vpn_rules",
                kill_switch_strict_when_off=True,
            )

            # Refresh again and verify settings + ID + enabled state survive
            count2, _ = core.refresh_subscription(sub_url)
            self.assertEqual(count2, 2)
            srvs2 = core.list_servers()
            auto_after = next(s for s in srvs2 if core.is_auto_select(s))
            self.assertEqual(auto_after["id"], auto_srv["id"])
            self.assertTrue(auto_after["enabled"])
            self.assertEqual(auto_after["vpn_mode"], "only")
            self.assertEqual(auto_after["vpn_rules"], ["claude.ai", "10.20.0.0/16"])
            self.assertTrue(auto_after["kill_switch"])
            self.assertTrue(auto_after["kill_switch_strict_when_off"])

            # Verify failover measure_all_servers computes min RTT for Auto-Select
            rtts = failover.measure_all_servers(
                srvs2,
                probe_fn=lambda srv, _t: 42 if srv["name"] == "Node-NL" else (95 if srv["name"] == "Node-US" else None),
            )
            self.assertEqual(rtts[auto_after["id"]], 42)

            # Delete subscription removes all 3 records cleanly
            core.remove_subscription(sub_url, delete_servers=True)
            self.assertEqual(core.list_servers(), [])
            self.assertEqual(core.get_subscriptions(), [])

    def test_build_multi_config_xhttp_urltest_passes_singbox_check(self) -> None:
        sb = ROOT / "vendor" / "linux" / "sing-box"
        if not sb.is_file():
            self.skipTest("linux sing-box binary not present")
        sub_url = "https://sub.example.test/multi"
        classic = profiles.parse_profiles(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.10:443"
            "?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.microsoft.com"
            "&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=abcdef01&type=tcp#Main-VPS"
        )[0]
        classic["enabled"] = True
        classic["vpn_mode"] = "except"
        classic["vpn_rules"] = ["192.168.10.0/24"]

        node_xhttp = profiles.parse_profiles(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.11:443"
            "?type=xhttp&mode=auto&path=%2Fx&security=reality&sni=example.com&fp=firefox"
            "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Sub-XHTTP"
        )[0]
        node_xhttp["profile_options"] = {"subscription_url": sub_url, "group": "Sub"}

        node_tcp = profiles.parse_profiles(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.12:443"
            "?type=tcp&flow=xtls-rprx-vision&security=reality&sni=example.com&fp=chrome"
            "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Sub-TCP"
        )[0]
        node_tcp["profile_options"] = {"subscription_url": sub_url, "group": "Sub"}

        auto_node = {
            "id": "auto_test",
            "name": "Авто выбор",
            "host": "auto",
            "auto_select_group": sub_url,
            "enabled": True,
            "vpn_mode": "only",
            "vpn_rules": ["claude.ai"],
            "kill_switch": True,
            "kill_switch_scope": "vpn_rules",
            "profile_options": {"subscription_url": sub_url, "group": "Sub"},
        }

        cfg = core.build_multi_config([classic, auto_node, node_xhttp, node_tcp])
        types = [o.get("type") for o in cfg["outbounds"]]
        self.assertIn("urltest", types)
        self.assertIn("vless", types)

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(cfg, f)
            cfg_path = f.name
        try:
            proc = subprocess.run([str(sb), "check", "-c", cfg_path], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"sing-box check failed: {proc.stderr}")
        finally:
            os.unlink(cfg_path)

    def test_custom_group_lifecycle_and_urltest(self) -> None:
        s1 = core.add_server(profiles.parse_profiles(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.21:443"
            "?type=tcp&security=reality&sni=example.com&fp=chrome"
            "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Work-1"
        )[0])
        s2 = core.add_server(profiles.parse_profiles(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.22:443"
            "?type=tcp&security=reality&sni=example.com&fp=chrome"
            "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Work-2"
        )[0])
        grp = core.save_custom_group(None, "Офис", auto_select=True, member_ids=[s1["id"], s2["id"]])
        self.assertTrue(grp["id"].startswith("group:"))
        self.assertEqual(len(core.get_custom_groups()), 1)

        servers = core.list_servers()
        auto = next((s for s in servers if s.get("auto_select_group") == grp["id"]), None)
        self.assertIsNotNone(auto)
        core.update_vpn(auto["id"], enabled=True)

        cfg = core.build_multi_config(core.list_servers())
        urltests = [o for o in cfg["outbounds"] if o.get("type") == "urltest"]
        self.assertEqual(len(urltests), 1)
        self.assertEqual(len(urltests[0]["outbounds"]), 2)

        # Ungroup keeps member servers standalone and removes auto node
        core.delete_custom_group(grp["id"], delete_members=False)
        self.assertEqual(core.get_custom_groups(), [])
        after = core.list_servers()
        self.assertEqual(len(after), 2)
        self.assertTrue(all(not core.is_auto_select(s) for s in after))
        self.assertTrue(all(not (s.get("profile_options") or {}).get("subscription_url") for s in after))

    def test_dns_cache_avoids_repeat_lookups(self) -> None:
        calls = []

        def fake_gethostbyname(host: str) -> str:
            calls.append(host)
            return "203.0.113.55"

        core._DNS_CACHE.clear()
        with mock.patch("socket.gethostbyname", side_effect=fake_gethostbyname):
            self.assertEqual(core.server_ip({"host": "cached.example.test"}), "203.0.113.55")
            self.assertEqual(core.server_ip({"host": "cached.example.test"}), "203.0.113.55")
        self.assertEqual(len(calls), 1)

    def test_desktop_ui_dom_integrity(self) -> None:
        import re
        ui_html = (Path(__file__).resolve().parents[1] / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("mockState", ui_html)
        self.assertNotIn("data:image/png;base64,", ui_html)
        self.assertIn("obhod-icon.png", ui_html)
        ids = set(re.findall(r'id="([^"]+)"', ui_html))
        refs = set(re.findall(r'getElementById\("([^"]+)"\)', ui_html))
        self.assertEqual(refs - ids, set(), f"Missing DOM IDs: {refs - ids}")


if __name__ == "__main__":
    unittest.main()
