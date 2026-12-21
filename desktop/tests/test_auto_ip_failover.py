# -*- coding: utf-8 -*-
"""Tests for OBHOD multi-IP failover, automatic IP discovery, and connect-sound removal."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import obhod_core as core


class _DummyPlat:
    def __init__(self, tmp: Path) -> None:
        self._dir = tmp

    def app_dir(self) -> Path:
        return self._dir

    def protect_file(self, path: Path) -> None:
        pass


def _sample_vps(hosts: list[str] | None = None) -> dict:
    srv = {
        "id": "vps1",
        "name": "MyVPS",
        "host": "185.184.120.240",
        "enabled": True,
        "vpn_mode": "all",
        "hy2": {"port": 2080, "password": "hy2pass", "obfs": "obfspass", "sni": "obhod.fast", "cert": ""},
        "ss": {"port": 8388, "method": "aes-256-gcm", "password": "sspass"},
    }
    if hosts is not None:
        srv["hosts"] = hosts
    return srv


class AutoIpFailoverTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_plat = core.plat
        core.set_platform(_DummyPlat(Path(self._tmp.name)))

    def tearDown(self) -> None:
        core.set_platform(self._old_plat)
        self._tmp.cleanup()

    def test_build_outbounds_multi_ip_creates_urltest_across_all_hosts(self) -> None:
        srv = _sample_vps(["185.184.120.240", "185.184.120.241", "77.239.99.215"])
        obs, final = core.build_outbounds(srv, "auto")
        self.assertEqual(final, "auto")
        hy2_hosts = [o["server"] for o in obs if o.get("type") == "hysteria2"]
        ss_hosts = [o["server"] for o in obs if o.get("type") == "shadowsocks"]
        self.assertEqual(hy2_hosts, ["185.184.120.240", "185.184.120.241", "77.239.99.215"])
        self.assertEqual(ss_hosts, [])
        ut = next(o for o in obs if o.get("type") == "urltest")
        self.assertEqual(ut["interval"], "2m")
        self.assertEqual(len(ut["outbounds"]), 3)

        obs_ss, final_ss = core.build_outbounds(srv, "ss")
        self.assertEqual(final_ss, "auto")
        self.assertEqual(
            [o["server"] for o in obs_ss if o.get("type") == "shadowsocks"],
            ["185.184.120.240", "185.184.120.241", "77.239.99.215"],
        )

    def test_build_multi_config_excludes_all_hosts_and_routes_sync_vip(self) -> None:
        srv = _sample_vps(["185.184.120.240", "185.184.120.250", "77.239.99.215"])
        cfg = core.build_multi_config([srv])
        excludes = cfg["inbounds"][0]["route_exclude_address"]
        for ip in ("185.184.120.240/32", "185.184.120.250/32", "77.239.99.215/32"):
            self.assertIn(ip, excludes)
        rules = cfg["route"]["rules"]
        sync_idx = next(i for i, r in enumerate(rules) if r.get("ip_cidr") == [f"{core.SYNC_VIP}/32"])
        priv_idx = next(i for i, r in enumerate(rules) if r.get("ip_is_private") is True)
        self.assertLess(sync_idx, priv_idx)
        self.assertEqual(rules[sync_idx]["outbound"], "v0-auto")

    def test_merge_server_hosts_discovers_new_and_removes_old(self) -> None:
        srv = _sample_vps(["185.184.120.240", "185.184.120.241"])
        core.save_servers({"active": "vps1", "servers": [srv]})
        hosts, added, removed = core.merge_server_hosts(
            "vps1", ["185.184.120.240", "185.184.120.250", "77.239.99.215"]
        )
        self.assertEqual(added, ["185.184.120.250", "77.239.99.215"])
        self.assertEqual(removed, ["185.184.120.241"])
        self.assertEqual(hosts[0], "185.184.120.240")
        saved = core.list_servers()[0]
        self.assertEqual(saved["hosts"], hosts)

    def test_switch_server_host_picks_fastest_live_alternative(self) -> None:
        srv = _sample_vps(["185.184.120.239", "185.184.120.240", "185.184.120.250"])
        srv["host"] = "185.184.120.239"
        core.save_servers({"active": "vps1", "servers": [srv]})

        def fake_ping(host: str, port: int, timeout_ms: int = 1800, bypass_tun: bool = True):
            return {"185.184.120.239": None, "185.184.120.240": 95, "185.184.120.250": 42}.get(host)

        with mock.patch("obhod_net.tcp_ping", side_effect=fake_ping):
            new_host, rtt = core.switch_server_host("vps1", exclude_host="185.184.120.239")

        self.assertEqual(new_host, "185.184.120.250")
        self.assertEqual(rtt, 42)
        saved = core.list_servers()[0]
        self.assertEqual(saved["host"], "185.184.120.250")
        self.assertEqual(saved["hosts"][0], "185.184.120.250")

    def test_export_and_import_link_preserves_multi_hosts(self) -> None:
        srv = _sample_vps(["185.184.120.240", "185.184.120.250", "77.239.99.215"])
        link = core.export_link(srv)
        imported = core.import_link(link)
        self.assertEqual(core.server_hosts(imported), ["185.184.120.240", "185.184.120.250", "77.239.99.215"])

    def test_connect_sound_is_removed(self) -> None:
        self.assertFalse((ROOT / "connect.wav").exists())
        spec_text = (ROOT / "OBHOD.spec").read_text(encoding="utf-8")
        self.assertNotIn("connect.wav", spec_text)


if __name__ == "__main__":
    unittest.main()
