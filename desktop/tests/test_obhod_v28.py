import base64
import io
import ipaddress
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import obhod_core as core
import obhod_profiles as profiles
import obhod_win as win
import obhod_log
import obhod_net as net

UUID = "490fdb02-1bc4-4a14-99eb-8966b148eda0"
ZERO_UUID = "00000000-0000-0000-0000-000000000000"


class OBHODEnhancementsTest(unittest.TestCase):
    def test_net_analyze_metrics_and_statuses(self):
        empty = net.analyze([])
        self.assertEqual(empty.status, "Измерение…")
        self.assertIsNone(empty.current)

        stable = net.analyze([20, 22, 21, 23, 20])
        self.assertEqual(stable.current, 20)
        self.assertEqual(stable.avg, 21)
        self.assertEqual(stable.loss, 0)
        self.assertEqual(stable.status, "Стабильно")
        self.assertLessEqual(stable.jitter, 5)

        drop = net.analyze([20, 25, None, None])
        self.assertEqual(drop.status, "Обрыв связи")
        self.assertEqual(drop.loss, 50)

        offline = net.analyze([None, None, None])
        self.assertEqual(offline.status, "Нет сети")
        self.assertEqual(offline.loss, 100)

        high = net.analyze([260, 270, 265])
        self.assertEqual(high.status, "Высокий пинг")

    def test_subscription_sends_hwid_and_handles_notice_links(self):
        notice_list = (
            f"vless://{ZERO_UUID}@0.0.0.0:1?encryption=none&type=tcp&security=none#%D0%9B%D0%B8%D0%BC%D0%B8%D1%82\n"
        )
        with patch.object(profiles.urllib.request, "build_opener") as make_opener:
            make_opener.return_value.open.return_value = io.BytesIO(base64.b64encode(notice_list.encode()))
            with self.assertRaises(ValueError) as ctx:
                profiles.fetch_profiles("https://sub.example.com/testtoken")
            self.assertIn("Лимит", str(ctx.exception))
            req = make_opener.return_value.open.call_args.args[0]
            headers = {k.lower(): v for k, v in req.header_items()}
            self.assertIn("x-hwid", headers)
            self.assertIn("x-device-os", headers)
            self.assertIn("x-device-model", headers)

        mixed = notice_list + f"vless://{UUID}@192.0.2.5:443?security=tls&packetEncoding=xudp#RealNode\n"
        parsed = profiles.parse_profiles(mixed)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["name"], "RealNode")

    def test_log_levels_and_redaction(self):
        self.assertTrue(obhod_log.should_record("ERROR", "minimal"))
        self.assertTrue(obhod_log.should_record("DIAG", "minimal"))
        self.assertFalse(obhod_log.should_record("INFO", "minimal"))
        self.assertTrue(obhod_log.should_record("INFO", "standard"))
        self.assertFalse(obhod_log.should_record("NET", "standard"))
        self.assertTrue(obhod_log.should_record("NET", "diagnostic"))

        redacted = obhod_log.sanitize("trojan://user:supersecret@1.2.3.4:443 password=mysecret")
        self.assertNotIn("supersecret", redacted)
        self.assertNotIn("mysecret", redacted)

        with TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            obhod_log.write_entry(log_dir, "DIAG", "ВЕРДИКТ: ОК", mode="minimal", enabled=True)
            obhod_log.write_entry(log_dir, "NET", "RTT=20", mode="minimal", enabled=True)
            log_file = obhod_log.current_log_file(log_dir)
            text = log_file.read_text(encoding="utf-8")
            self.assertIn("ВЕРДИКТ: ОК", text)
            self.assertNotIn("RTT=20", text)

    def test_kill_switch_ranges_exclude_lan_and_vpn_server(self):
        ranges = [ipaddress.IPv4Network(c) for c in win.compute_kill_switch_ranges("203.0.113.10")]
        self.assertFalse(any(ipaddress.IPv4Address("192.168.1.5") in n for n in ranges))
        self.assertFalse(any(ipaddress.IPv4Address("10.0.0.1") in n for n in ranges))
        self.assertFalse(any(ipaddress.IPv4Address("127.0.0.1") in n for n in ranges))
        self.assertFalse(any(ipaddress.IPv4Address("203.0.113.10") in n for n in ranges))
        self.assertTrue(any(ipaddress.IPv4Address("1.1.1.1") in n for n in ranges))
        self.assertTrue(any(ipaddress.IPv4Address("8.8.8.8") in n for n in ranges))

    def test_core_build_config_respects_kill_switch_and_log_level(self):
        [server] = profiles.parse_profiles(f"vless://{UUID}@192.0.2.1:443?security=tls")
        opts = dict(core.DEFAULT_OPTIONS, kill_switch=True, log_level="diagnostic")
        with patch.object(core, "get_lists", return_value=core.DEFAULT_LISTS), patch.object(
            core, "get_options", return_value=opts
        ):
            cfg = core.build_config(mode="vpn_minus", server=server)
        self.assertTrue(cfg["inbounds"][0]["strict_route"])
        self.assertEqual(cfg["log"]["level"], "debug")

    def test_vpn_modes_and_mixed_address_parser(self):
        domains, cidrs = core.parse_mixed_addresses("corp.example.com\n10.20.0.0/24\n10.20.0.50\nhttps://example.org/path")
        self.assertEqual(domains, ["corp.example.com", "example.org"])
        self.assertEqual(cidrs, ["10.20.0.0/24", "10.20.0.50/32"])

        [server] = profiles.parse_profiles(f"vless://{UUID}@192.0.2.1:443?security=tls")
        lists = dict(core.DEFAULT_LISTS)
        lists["proxy_apps"] = ["mstsc.exe"]
        lists["proxy_domains"] = ["corp.example.com"]
        lists["proxy_cidr"] = ["10.20.0.0/24"]
        lists["direct_apps"] = ["bank-client.exe"]
        with patch.object(core, "get_lists", return_value=lists), patch.object(
            core, "get_options", return_value=core.DEFAULT_OPTIONS
        ):
            cfg_all = core.build_config(mode="vpn", server=server)
            cfg_minus = core.build_config(mode="vpn_minus", server=server)
            cfg_plus = core.build_config(mode="vpn_plus", server=server)

        # VPN: all traffic via profile, no exclusion lists
        self.assertEqual(cfg_all["route"]["final"], "profile")
        self.assertEqual(cfg_all["dns"]["final"], "doh")
        self.assertFalse(any(r.get("process_name") for r in cfg_all["route"]["rules"]))

        # VPN-: all via profile, direct_apps excluded
        self.assertEqual(cfg_minus["route"]["final"], "profile")
        self.assertIn({"process_name": ["bank-client.exe"], "outbound": "direct"}, cfg_minus["route"]["rules"])

        # VPN+: direct by default; proxy_apps, proxy_domains, and office subnet 10.20.0.0/24 go to profile
        self.assertEqual(cfg_plus["route"]["final"], "direct")
        self.assertEqual(cfg_plus["dns"]["final"], "dns-local")
        rules = cfg_plus["route"]["rules"]
        cidr_idx = next(i for i, r in enumerate(rules) if r.get("ip_cidr") == ["10.20.0.0/24"])
        priv_idx = next(i for i, r in enumerate(rules) if r.get("ip_is_private") is True)
        self.assertLess(cidr_idx, priv_idx)
        self.assertIn({"process_name": ["mstsc.exe"], "outbound": "profile"}, rules)
        self.assertIn({"domain_suffix": ["corp.example.com"], "outbound": "profile"}, rules)
        # 10.20.0.0/24 must be subtracted from route_exclude_address
        excludes = [ipaddress.IPv4Network(c) for c in cfg_plus["inbounds"][0]["route_exclude_address"]]
        self.assertFalse(any(ipaddress.IPv4Address("10.20.0.10") in n for n in excludes))
        self.assertTrue(any(ipaddress.IPv4Address("10.21.0.10") in n for n in excludes))

    def test_amneziawg_and_openvpn_apply_routing_modes(self):
        import obhod_awg as awg
        import obhod_openvpn as ovpn

        key = base64.b64encode(bytes(range(1, 33))).decode()
        awg_cfg = (
            f"[Interface]\nPrivateKey = {key}\nAddress = 10.8.0.2/32\n\n"
            f"[Peer]\nPublicKey = {key}\nEndpoint = 203.0.113.5:51820\nAllowedIPs = 0.0.0.0/0\n"
        )
        lists = {"proxy_cidr": ["192.168.2.0/24"], "proxy_domains": [], "always_direct_cidr": ["87.240.128.0/18"], "always_direct_domains": []}

        awg_all = awg.apply_routing_mode(awg_cfg, mode="vpn", lists=lists)
        self.assertIn("AllowedIPs = 0.0.0.0/1, 128.0.0.0/1", awg_all)

        awg_plus = awg.apply_routing_mode(awg_cfg, mode="vpn_plus", lists=lists)
        self.assertIn("AllowedIPs = 192.168.2.0/24", awg_plus)

        awg_minus = awg.apply_routing_mode(awg_cfg, mode="vpn_minus", lists=lists)
        self.assertNotIn("0.0.0.0/0", awg_minus)
        awg.validate_config(awg_minus)

        ovpn_cfg = (
            "client\ndev tun\nproto tcp\nremote 203.0.113.5 1194\nremote-cert-tls server\n"
            "route 192.168.10.0 255.255.255.0\n<ca>\n-----BEGIN CERTIFICATE-----\nZHVtbXk=\n-----END CERTIFICATE-----\n</ca>\n"
        )
        ovpn_all = ovpn.apply_routing_mode(ovpn_cfg, mode="vpn", lists=lists)
        self.assertIn("redirect-gateway def1 bypass-dhcp", ovpn_all)

        ovpn_plus = ovpn.apply_routing_mode(ovpn_cfg, mode="vpn_plus", lists=lists)
        self.assertIn("route-nopull", ovpn_plus)
        self.assertIn("route 192.168.2.0 255.255.255.0 vpn_gateway", ovpn_plus)
        self.assertNotIn("redirect-gateway", ovpn_plus)

        ovpn_minus = ovpn.apply_routing_mode(ovpn_cfg, mode="vpn_minus", lists=lists)
        self.assertIn("redirect-gateway def1 bypass-dhcp", ovpn_minus)
        self.assertIn("route 87.240.128.0 255.255.192.0 net_gateway", ovpn_minus)
