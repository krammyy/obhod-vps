import base64
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import obhod_core as core
import obhod_failover as failover
import obhod_linux as linux
import obhod_profiles as profiles

UUID = "490fdb02-1bc4-4a14-99eb-8966b148eda0"
WG_KEY_A = "cGFzc3dvcmQxMjM0NTY3ODkwMTIzNDU2Nzg5MDEyMzQ="
WG_KEY_B = "YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXoxMjM0NTY="


class OBHODv3Tests(unittest.TestCase):
    def test_new_protocols_vmess_tuic_wireguard_grpc_httpupgrade(self):
        vmess_payload = base64.b64encode(json.dumps({
            "v": "2", "ps": "VMess-DE", "add": "192.0.2.10", "port": "443",
            "id": UUID, "aid": "0", "scy": "auto", "net": "ws",
            "host": "cdn.example.com", "path": "/ws", "tls": "tls", "sni": "cdn.example.com",
        }).encode()).decode()
        vmess = profiles.parse_profiles(f"vmess://{vmess_payload}")[0]
        self.assertEqual(vmess["outbound"]["type"], "vmess")
        self.assertEqual(vmess["outbound"]["transport"]["type"], "ws")
        self.assertEqual(vmess["name"], "VMess-DE")

        tuic = profiles.parse_profiles(
            f"tuic://{UUID}:secretpass@192.0.2.11:8443?sni=tuic.example.com&congestion_control=bbr&udp_relay_mode=native#TUIC-NL"
        )[0]
        self.assertEqual(tuic["outbound"]["type"], "tuic")
        self.assertEqual(tuic["outbound"]["congestion_control"], "bbr")
        self.assertEqual(tuic["name"], "TUIC-NL")

        wg = profiles.parse_profiles(
            f"wireguard://{WG_KEY_A}@192.0.2.12:51820?publickey={WG_KEY_B}&address=10.0.0.2/32&mtu=1280&reserved=1,2,3#WG-FI"
        )[0]
        self.assertEqual(wg["outbound"]["type"], "wireguard")
        self.assertEqual(wg["outbound"]["reserved"], [1, 2, 3])
        self.assertEqual(wg["outbound"]["mtu"], 1280)

        vless_grpc = profiles.parse_profiles(
            f"vless://{UUID}@192.0.2.13:443?type=grpc&security=tls&sni=grpc.example.com&serviceName=mygrpc#VLESS-gRPC"
        )[0]
        self.assertEqual(vless_grpc["outbound"]["transport"], {"type": "grpc", "service_name": "mygrpc"})

        trojan_hu = profiles.parse_profiles(
            "trojan://topsecret@192.0.2.14:443?type=httpupgrade&security=tls&sni=hu.example.com&host=hu.example.com&path=/up#Trojan-HU"
        )[0]
        self.assertEqual(
            trojan_hu["outbound"]["transport"],
            {"type": "httpupgrade", "path": "/up", "host": "hu.example.com"},
        )

    def test_subscription_userinfo_and_title_parsing(self):
        class FakeResp(io.BytesIO):
            headers = {
                "Subscription-Userinfo": "upload=1024; download=2048; total=1048576; expire=1900000000",
                "Profile-Title": "base64:" + base64.b64encode("Моя Подписка".encode()).decode(),
            }

        raw = f"vless://{UUID}@192.0.2.20:443?security=tls&sni=a.example.com#Node1\n"
        with patch.object(profiles.urllib.request, "build_opener") as make_opener:
            make_opener.return_value.open.return_value = FakeResp(base64.b64encode(raw.encode()))
            srvs, meta = profiles.fetch_subscription("https://sub.example.com/tok")
        self.assertEqual(len(srvs), 1)
        self.assertEqual(meta["upload"], 1024)
        self.assertEqual(meta["download"], 2048)
        self.assertEqual(meta["total"], 1048576)
        self.assertEqual(meta["expire"], 1900000000)
        self.assertEqual(meta["title"], "Моя Подписка")

    def test_profile_options_and_multi_server_auto_switching_config(self):
        with TemporaryDirectory() as tmp:
            stub_plat = SimpleNamespace(app_dir=lambda: Path(tmp), protect_file=lambda _p: None)
            with patch.object(core, "plat", stub_plat):
                s1 = profiles.parse_profiles(f"vless://{UUID}@192.0.2.30:443?security=tls&sni=s1.example.com#S1")[0]
                s2 = profiles.parse_profiles(f"trojan://pass@192.0.2.31:443?sni=s2.example.com#S2")[0]
                core.add_server(s1, make_active=True)
                core.add_server(s2)
                core.update_profile_options(s1["id"], doh_server="9.9.9.9", mtu=1320, sni="custom.example.com", priority=10)
                core.update_profile_options(s2["id"], priority=5)

                # Manual mode uses per-profile overrides
                cfg_manual = core.build_config("vpn_minus", core.active_server())
                self.assertEqual(cfg_manual["inbounds"][0]["mtu"], 1320)
                doh = next(d for d in cfg_manual["dns"]["servers"] if d["tag"] == "doh")
                self.assertEqual(doh["server"], "9.9.9.9")
                prof_ob = next(o for o in cfg_manual["outbounds"] if o["tag"] == "profile")
                self.assertEqual(prof_ob["tls"]["server_name"], "custom.example.com")
                # Port 53 hijack comes before sniff
                self.assertEqual(cfg_manual["route"]["rules"][0], {"port": 53, "action": "hijack-dns"})

                # Auto-fastest mode creates obhod-auto urltest group across both servers
                opts = core.get_options()
                opts["server_selection"] = "auto_fastest"
                core.save_lists_and_options(core.get_lists(), opts)
                cfg_auto = core.build_config("vpn", core.active_server())
                auto_ob = next(o for o in cfg_auto["outbounds"] if o["tag"] == "obhod-auto")
                self.assertEqual(auto_ob["type"], "urltest")
                self.assertEqual(len(auto_ob["outbounds"]), 2)
                self.assertEqual(cfg_auto["route"]["final"], "obhod-auto")

    def test_failover_watchdog_threshold_cooldown_and_priority(self):
        servers = [
            {"id": "a", "name": "A", "host": "192.0.2.1", "profile_options": {"priority": 10}},
            {"id": "b", "name": "B", "host": "192.0.2.2", "profile_options": {"priority": 5}},
            {"id": "c", "name": "C", "host": "192.0.2.3", "profile_options": {"priority": 20}},
        ]
        now = [100.0]
        switched = []
        wd = failover.FailoverWatchdog(
            threshold=2, cooldown_sec=30, mode="auto_fastest",
            on_switch=switched.append, clock=lambda: now[0],
        )
        # First failure: below threshold
        self.assertIsNone(wd.record_sample(None, current_id="a", servers=servers, latencies={"a": None, "b": 40, "c": 15}))
        # Second failure: switches to fastest ('c', 15ms)
        chosen = wd.record_sample(None, current_id="a", servers=servers, latencies={"a": None, "b": 40, "c": 15})
        self.assertEqual(chosen["id"], "c")
        self.assertEqual(len(switched), 1)
        # Cooldown blocks immediate re-switch
        now[0] += 10.0
        wd.record_sample(None, current_id="c", servers=servers, latencies={"a": 20, "b": 40, "c": None})
        self.assertIsNone(wd.record_sample(None, current_id="c", servers=servers, latencies={"a": 20, "b": 40, "c": None}))
        # After cooldown with failover priority mode, picks lowest priority number ('b', priority 5)
        now[0] += 30.0
        wd.mode = "failover"
        chosen2 = wd.record_sample(None, current_id="c", servers=servers, latencies={"a": 20, "b": 40, "c": None})
        self.assertEqual(chosen2["id"], "b")

    def test_linux_autostart_desktop_file(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                self.assertFalse(linux.get_autostart())
                linux.set_autostart(True)
                self.assertTrue(linux.get_autostart())
                content = (Path(tmp) / "autostart" / "obhod.desktop").read_text(encoding="utf-8")
                self.assertIn("Name=OBHOD", content)
                linux.set_autostart(False)
                self.assertFalse(linux.get_autostart())
