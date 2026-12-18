import base64
import io
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request

import obhod_core as core
import obhod_profiles as profiles

UUID = "490fdb02-1bc4-4a14-99eb-8966b148eda0"
VLESS = f"vless://{UUID}@192.0.2.1:443"
TROJAN = "trojan://fake%3Apass%2Bword@192.0.2.2:443"


class ProfileTests(unittest.TestCase):
    def test_vless_ws_tls_config_uses_profile_not_legacy_setting(self):
        [server] = profiles.parse_profiles(
            VLESS + "?type=ws&security=tls&sni=cert.example&host=front.example"
            "&path=%2Fgate%3Fx%3D1&alpn=http%2F1.1#Work%20VPN"
        )
        self.assertEqual(server["name"], "Work VPN")
        self.assertIn("VLESS", core.server_label(server))
        self.assertTrue(server["id"] and server["added"])
        self.assertNotIn("hy2", server)
        self.assertNotIn("ss", server)
        with patch.object(core, "get_lists", return_value=core.DEFAULT_LISTS), patch.object(
            core, "get_options", return_value=dict(core.DEFAULT_OPTIONS, transport="hy2")
        ):
            config = core.build_config(server=server)
        outbound, direct = config["outbounds"]
        self.assertEqual(outbound["uuid"], UUID)
        self.assertEqual(outbound["server_port"], 443)
        self.assertEqual(outbound["tls"]["server_name"], "cert.example")
        self.assertFalse(outbound["tls"].get("insecure", False))
        self.assertEqual(outbound["tls"]["alpn"], ["http/1.1"])
        self.assertEqual(outbound["transport"], {
            "type": "ws", "path": "/gate?x=1", "headers": {"Host": "front.example"},
        })
        self.assertEqual(direct["tag"], "direct")
        self.assertEqual(config["route"]["final"], outbound["tag"])
        self.assertEqual(config["dns"]["servers"][0]["detour"], outbound["tag"])
        self.assertEqual(config["route"]["default_domain_resolver"], "doh")

    def test_domain_profile_bootstraps_without_using_its_own_dns_detour(self):
        [server] = profiles.parse_profiles(f"vless://{UUID}@endpoint.example:443?security=tls")
        with patch.object(core, "get_lists", return_value=core.DEFAULT_LISTS), patch.object(
            core, "get_options", return_value=dict(core.DEFAULT_OPTIONS, doh_server="dns.example")
        ), patch.object(core, "server_ip", return_value="192.0.2.99"):
            config = core.build_config(server=server)
        outbound = config["outbounds"][0]
        self.assertEqual(outbound["domain_resolver"], "dns-local")
        self.assertEqual(outbound["server"], "endpoint.example")
        self.assertEqual(config["dns"]["servers"][0]["domain_resolver"], "dns-local")
        self.assertEqual(config["route"]["default_domain_resolver"], "doh")
        self.assertNotIn("domain_resolver", server["outbound"])

    def test_reality_tcp_keeps_key_short_id_and_flow(self):
        key = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
        [server] = profiles.parse_profiles(
            VLESS + "?type=raw&security=reality&sni=cert.example&fp=chrome"
            f"&pbk={key}&sid=01a2&flow=xtls-rprx-vision&encryption=none"
        )
        [outbound, _], _ = core.build_outbounds(server, "auto")
        self.assertNotIn("transport", outbound)
        self.assertEqual(outbound["flow"], "xtls-rprx-vision")
        self.assertEqual(outbound["tls"]["utls"]["fingerprint"], "chrome")
        self.assertEqual(
            outbound["tls"]["reality"],
            {"enabled": True, "public_key": key, "short_id": "01a2", "key_share": "classical"},
        )

    def test_subscription_formats_and_mixed_list(self):
        plain = "# Comment\r\n" + VLESS + "\r\nvmess://unsupported\r\n" + TROJAN + "#Trojan\r\n"
        for text in (plain, base64.b64encode(plain.encode()).decode(),
                     base64.urlsafe_b64encode(plain.encode()).decode().rstrip("=")):
            with self.subTest(format=type(text).__name__):
                servers = profiles.parse_profiles("\ufeff" + text)
                self.assertEqual([s["outbound"]["type"] for s in servers], ["vless", "trojan"])
                outbound = servers[1]["outbound"]
                self.assertEqual(outbound["password"], "fake:pass+word")
                self.assertTrue(outbound["tls"]["enabled"])

    def test_invalid_or_unsupported_profiles_raise_without_echoing_credentials(self):
        for text in ("", "vmess://private-example", VLESS + "?type=grpc", VLESS + "?security=reality",
                     VLESS + "?type=tcp&headerType=http", VLESS + "?security=tls&ech=unsupported",
                     VLESS + "?type=ws&path=%2Fa&path=%2Fb", "vless://private-example@192.0.2.1:443",
                     TROJAN + "?security=none", TROJAN + "?allowInsecure=1"):
            with self.subTest(case=text), self.assertRaises(ValueError) as ctx:
                profiles.parse_profiles(text)
            self.assertNotIn("private-example", str(ctx.exception))
            self.assertNotIn("fake", str(ctx.exception))

    def test_hysteria2_and_shadowsocks_use_direct_protocol_settings(self):
        [hy2, ss] = profiles.parse_profiles(
            "hy2://fake%3Apass@[2001:db8::1]/?sni=edge.example&obfs=salamander&obfs-password=fake-obfs#Edge\n"
            "ss://YWVzLTI1Ni1nY206ZmFrZS1wYXNz@192.0.2.3:8388#SS"
        )
        self.assertEqual(hy2["outbound"]["server_port"], 443)
        self.assertEqual(hy2["outbound"]["obfs"]["type"], "salamander")
        self.assertFalse(hy2["outbound"]["tls"].get("insecure", False))
        self.assertEqual(ss["outbound"]["method"], "aes-256-gcm")
        self.assertNotIn("udp_over_tcp", ss["outbound"])
        with patch.object(core, "get_lists", return_value=core.DEFAULT_LISTS), patch.object(
            core, "get_options", return_value=core.DEFAULT_OPTIONS
        ):
            cfg = core.build_config(server=hy2)
        self.assertIn("2001:db8::1/128", cfg["inbounds"][0]["route_exclude_address"])

    def test_https_fetch_accepts_base64_with_bounded_read(self):
        body = base64.b64encode(VLESS.encode())
        with patch.object(profiles.urllib.request, "build_opener") as make_opener:
            opener = make_opener.return_value
            opener.open.return_value = io.BytesIO(body)
            [server] = profiles.fetch_profiles("https://subscription.example/path?token=fake")
            request = opener.open.call_args.args[0]
            self.assertIsInstance(request, Request)
            self.assertEqual(request.type, "https")
            self.assertGreater(opener.open.call_args.kwargs["timeout"], 0)
        self.assertEqual(server["outbound"]["uuid"], UUID)

    def test_incy_wrappers_preserve_the_inner_uri(self):
        [server] = profiles.parse_profiles("incy://add/" + VLESS + "#Wrapped%20VPN")
        self.assertEqual(server["name"], "Wrapped VPN")
        url = "https://subscription.example/list?token=fake%2Btest"
        with patch.object(profiles.urllib.request, "build_opener") as make_opener:
            opener = make_opener.return_value
            opener.open.return_value = io.BytesIO(VLESS.encode())
            self.assertEqual(len(profiles.fetch_profiles("incy://import/" + url)), 1)
            self.assertEqual(opener.open.call_args.args[0].full_url, url)
        with self.assertRaises(ValueError):
            profiles.parse_profiles("incy://crypt1/example")

    def test_https_rejects_bad_urls_insecure_redirects_and_oversize_responses(self):
        with patch.object(profiles.urllib.request, "build_opener") as make_opener:
            for url in ("http://subscription.example", "https://user:pass@subscription.example",
                        "https://subscription.example:0", "https://subscription.example/"):
                with self.assertRaises(ValueError):
                    if url.endswith("/"):
                        make_opener.return_value.open.return_value = io.BytesIO(b"x" * (profiles.MAX_PROFILE_BYTES + 1))
                    profiles.fetch_profiles(url)
            self.assertEqual(make_opener.call_count, 1)
            redirect = make_opener.call_args.args[0]
            with self.assertRaises((ValueError, URLError)):
                redirect.redirect_request(Request("https://subscription.example/"), None, 302, "Found", {},
                                          "http://subscription.example/")

    def test_core_refuses_injected_outbound_fields(self):
        [server] = profiles.parse_profiles(TROJAN)
        server["outbound"]["tls"]["certificate_path"] = "some-file"
        with self.assertRaises(ValueError):
            core.build_outbounds(server, "ss")

    def test_legacy_obhod_profile_still_uses_selected_transport_and_round_trips(self):
        legacy = {"name": "Private", "host": "192.0.2.10",
                  "hy2": {"port": 2080, "password": "fake-hy2"},
                  "ss": {"port": 8388, "password": "fake-ss"}}
        restored = core.import_link(core.export_link(legacy))
        outbounds, final = core.build_outbounds(restored, "ss")
        self.assertEqual(final, "ss")
        self.assertEqual([o["tag"] for o in outbounds], ["ss", "direct"])
        self.assertTrue(outbounds[0]["udp_over_tcp"]["enabled"])
        self.assertEqual(core.server_label(restored), "Private  ·  192.0.2.10")
