# -*- coding: utf-8 -*-
"""Behavioral & contract tests for OBHOD security, anti-leak, and stealth guarantees."""
from __future__ import annotations

import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import obhod_awg as awg
import obhod_core as core
import obhod_failover as failover
import obhod_linux as linux
import obhod_net as net
import obhod_openvpn as openvpn
import obhod_profiles as profiles
import obhod_updater as updater
import obhod_webview as webview
import obhod_win as win


def _singbox_binary() -> Path | None:
    cand = ROOT / "vendor" / "linux" / "sing-box"
    return cand if cand.is_file() and os.access(cand, os.X_OK) else None


def _assert_singbox_accepts(tc: unittest.TestCase, cfg: dict) -> None:
    sb = _singbox_binary()
    if sb is None:
        tc.skipTest("vendor/linux/sing-box not available")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(cfg, fh)
        tmp_path = fh.name
    try:
        proc = subprocess.run([str(sb), "check", "-c", tmp_path], capture_output=True, text=True, timeout=15)
        tc.assertEqual(proc.returncode, 0, f"sing-box check failed:\n{proc.stdout}\n{proc.stderr}")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _make_vpn(
    vpn_id: str = "v1",
    *,
    name: str = "Test VPN",
    host: str = "203.0.113.10",
    vpn_mode: str = "all",
    vpn_rules: list[str] | None = None,
    enabled: bool = True,
    hy2_cert: str = "",
) -> dict:
    srv: dict = {
        "id": vpn_id,
        "name": name,
        "host": host,
        "enabled": enabled,
        "vpn_mode": vpn_mode,
        "vpn_rules": list(vpn_rules or []),
        "ss": {"port": 8388, "method": "2022-blake3-aes-128-gcm", "password": "MDEyMzQ1Njc4OWFiY2RlZg=="},
        "hy2": {"port": 443, "password": "pw", "sni": "example.com"},
    }
    if hy2_cert:
        srv["hy2"]["cert"] = hy2_cert
    return srv


class _FakeHTTPResp:
    def __init__(self, body: bytes) -> None:
        self._buf = io.BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *args) -> None:
        pass


class StealthAndLeaksTests(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. ICMP echo payload must not carry OBHOD marker
    # ------------------------------------------------------------------
    def test_icmp_payload_has_no_obhod_marker(self) -> None:
        payload = getattr(net, "ICMP_ECHO_PAYLOAD", None)
        self.assertIsInstance(payload, (bytes, bytearray), "obhod_net.ICMP_ECHO_PAYLOAD must be bytes")
        self.assertGreaterEqual(len(payload), 16, "ICMP_ECHO_PAYLOAD must be at least 16 bytes")
        self.assertNotIn(b"obhod", bytes(payload).lower())

        src = inspect.getsource(net.icmp_ping)
        self.assertNotIn(b"OBHOD".decode(), src.upper())

    # ------------------------------------------------------------------
    # 2 & 10. No plaintext HTTP:80 probes and neutral User-Agent
    # ------------------------------------------------------------------
    def test_http_probe_endpoints_use_tls_443_only(self) -> None:
        eps = getattr(net, "HTTPS_PROBE_ENDPOINTS", None) or getattr(net, "HTTP_PROBE_ENDPOINTS", None)
        self.assertTrue(eps, "probe endpoints constant must be defined")
        for ep in eps:
            self.assertEqual(ep[1], 443, f"probe endpoint {ep} must use port 443, not plaintext 80")
        src = inspect.getsource(net.probe_tunnel_http)
        self.assertIn("ssl", src, "probe_tunnel_http must use TLS (ssl) on port 443")

    def test_neutral_user_agent_constant(self) -> None:
        ua = getattr(core, "NEUTRAL_USER_AGENT", None)
        self.assertIsInstance(ua, str)
        self.assertTrue(ua.strip())
        self.assertNotIn("obhod", ua.lower())
        self.assertNotIn("sing-box", ua.lower())

    def test_subscription_headers_and_hwid_are_neutral(self) -> None:
        headers = profiles._subscription_headers()
        ua = headers.get("User-Agent", "")
        self.assertTrue(ua)
        self.assertNotIn("obhod", ua.lower())
        self.assertNotIn("sing-box", ua.lower())
        for key in ("x-hwid", "x-device-os", "x-ver-os", "x-device-model"):
            self.assertIn(key, headers)

        # Force fallback HWID generation (no machine-id / winreg)
        with mock.patch("pathlib.Path.is_file", return_value=False), \
             mock.patch.object(profiles, "platform", wraps=profiles.platform):
            hwid = profiles._device_hwid()
        self.assertFalse(hwid.lower().startswith("obhod-"), f"fallback HWID must not start with obhod-: {hwid}")

    def test_updater_requests_use_neutral_user_agent(self) -> None:
        captured_uas: list[str] = []

        def fake_urlopen(req, timeout=10):
            captured_uas.append(req.get_header("User-agent", ""))
            url = req.full_url
            if "api.github.com" in url:
                body = json.dumps({"tag_name": "v9.9.9", "assets": []}).encode("utf-8")
            else:
                body = b""
            return _FakeHTTPResp(body)

        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=fake_urlopen):
            updater.check_for_update(current_version="3.1.4")
            updater._fetch_checksum("https://example.test/SHA256SUMS", "app.deb")

        self.assertGreaterEqual(len(captured_uas), 2)
        for ua in captured_uas:
            self.assertTrue(ua)
            self.assertNotIn("obhod", ua.lower())
            self.assertNotIn("sing-box", ua.lower())

    def test_tunnel_ip_uses_neutral_user_agent(self) -> None:
        captured_uas: list[str] = []

        class _FakeOpener:
            def open(self, req, timeout=5):
                captured_uas.append(req.get_header("User-agent", ""))
                return _FakeHTTPResp(b'{"ip":"203.0.113.55"}')

        with mock.patch.object(core.urllib.request, "build_opener", return_value=_FakeOpener()):
            ok, ip_val = core.tunnel_ip()
        self.assertTrue(ok)
        self.assertEqual(ip_val, "203.0.113.55")
        self.assertTrue(captured_uas)
        for ua in captured_uas:
            self.assertTrue(ua)
            self.assertNotIn("obhod", ua.lower())
            self.assertNotIn("sing-box", ua.lower())

    def test_telemetry_loop_skips_probe_when_tunnel_off(self) -> None:
        bridge = webview.ObhodBridge()

        def stop_immediately(timeout=None):
            bridge._stop_evt.set()
            return True

        with mock.patch.object(core, "is_obhod_on", return_value=False), \
             mock.patch.object(net, "probe_tunnel_http") as m_probe, \
             mock.patch.object(bridge._stop_evt, "wait", side_effect=stop_immediately), \
             mock.patch.object(core, "list_servers", return_value=[]), \
             mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)):
            bridge._telemetry_loop()

        m_probe.assert_not_called()

    # ------------------------------------------------------------------
    # 3. IPv6 leak closure (TUN + route reject + OS kill switch)
    # ------------------------------------------------------------------
    def test_multi_config_all_blocks_ipv6_even_without_kill_switch(self) -> None:
        vpn = _make_vpn("v_all", vpn_mode="all")
        opts = dict(core.DEFAULT_OPTIONS, kill_switch=False)
        with mock.patch.object(core, "get_options", return_value=opts), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            cfg = core.build_multi_config([vpn], target="desktop")

        addrs = cfg["inbounds"][0]["address"]
        self.assertIn("198.18.0.1/30", addrs)
        self.assertIn(core.TUN_IPV6_ADDR, addrs)

        rules = cfg["route"]["rules"]
        priv_idx = next(i for i, r in enumerate(rules) if r.get("ip_is_private") is True)
        v6_idx = next(
            (i for i, r in enumerate(rules) if r.get("ip_version") == 6 and r.get("action") == "reject"),
            None,
        )
        self.assertIsNotNone(v6_idx, "route.rules must contain {'ip_version': 6, 'action': 'reject'}")
        self.assertGreater(v6_idx, priv_idx, "IPv6 reject rule must come after ip_is_private")
        _assert_singbox_accepts(self, cfg)

    def test_multi_config_except_blocks_ipv6_after_direct_rules(self) -> None:
        vpn = _make_vpn("v_exc", vpn_mode="except", vpn_rules=["sberbank.ru", "bank.exe"])
        opts = dict(core.DEFAULT_OPTIONS, kill_switch=False)
        with mock.patch.object(core, "get_options", return_value=opts), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            cfg = core.build_multi_config([vpn], target="desktop")

        self.assertIn(core.TUN_IPV6_ADDR, cfg["inbounds"][0]["address"])
        rules = cfg["route"]["rules"]
        direct_idx = max(
            i for i, r in enumerate(rules)
            if r.get("outbound") == "direct" and ("domain_suffix" in r or "process_name" in r)
        )
        v6_idx = next(
            (i for i, r in enumerate(rules) if r.get("ip_version") == 6 and r.get("action") == "reject"),
            None,
        )
        self.assertIsNotNone(v6_idx, "route.rules must contain {'ip_version': 6, 'action': 'reject'}")
        self.assertGreater(v6_idx, direct_idx, "IPv6 reject rule must come after EXCEPT direct rules")
        _assert_singbox_accepts(self, cfg)

    def test_win_kill_switch_creates_and_removes_ipv6_rule(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, *args, **kwargs):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(win, "is_admin", return_value=True), \
             mock.patch.object(win, "system_exe", side_effect=lambda name: name), \
             mock.patch.object(win, "_physical_ipv4_addrs", return_value=["192.168.1.5"]), \
             mock.patch.object(win, "run_hidden", side_effect=fake_run):
            win.enable_kill_switch(["203.0.113.10", "2001:db8::1"])
            enable_cmds = [" ".join(c) for c in calls]
            calls.clear()
            win.disable_kill_switch()
            disable_cmds = [" ".join(c) for c in calls]

        self.assertTrue(any("OBHOD-KillSwitch" in c and "203.0.113.10" not in c for c in enable_cmds),
                        f"expected IPv4 kill switch rule, got: {enable_cmds}")
        self.assertTrue(any("OBHOD-KillSwitch-v6" in c for c in enable_cmds),
                        f"expected IPv6 kill switch rule OBHOD-KillSwitch-v6, got: {enable_cmds}")
        self.assertTrue(any("2001:db8::1" not in c or "remoteip=" in c for c in enable_cmds))
        self.assertTrue(any("OBHOD-KillSwitch" in c and "delete" in c for c in disable_cmds))
        self.assertTrue(any("OBHOD-KillSwitch-v6" in c and "delete" in c for c in disable_cmds))

    def test_linux_kill_switch_allows_ipv4_ipv6_and_vnic(self) -> None:
        nft_inputs: list[str] = []

        def fake_run(cmd, input=None, *args, **kwargs):
            if input is not None:
                nft_inputs.append(input)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch("subprocess.run", side_effect=fake_run), \
             mock.patch("shutil.which", return_value="/usr/sbin/nft"), \
             mock.patch.object(linux.os, "geteuid", return_value=0, create=True), \
             mock.patch.object(Path, "is_file", return_value=True):
            linux.enable_kill_switch(["203.0.113.10", "2001:db8::1"])

        joined = "\n".join(nft_inputs)
        self.assertIn("203.0.113.10", joined)
        self.assertIn("2001:db8::1", joined)
        self.assertIn("vnic*", joined)

    # ------------------------------------------------------------------
    # 4. DNS routing for apps and domains in ONLY and EXCEPT modes
    # ------------------------------------------------------------------
    def test_dns_routing_only_mode(self) -> None:
        vpn = _make_vpn("v_only", vpn_mode="only", vpn_rules=["discord.exe", "discord.com"])
        with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            cfg = core.build_multi_config([vpn], target="desktop")

        dns = cfg["dns"]
        self.assertEqual(dns["final"], "dns-local")
        dns_rules = dns["rules"]
        self.assertTrue(
            any(r.get("process_name") == ["discord.exe"] and r.get("server") == "doh" for r in dns_rules),
            f"missing process_name->doh DNS rule in {dns_rules}",
        )
        self.assertTrue(
            any(r.get("domain_suffix") == ["discord.com"] and r.get("server") == "doh" for r in dns_rules),
            f"missing domain_suffix->doh DNS rule in {dns_rules}",
        )
        _assert_singbox_accepts(self, cfg)

    def test_dns_routing_except_mode(self) -> None:
        vpn = _make_vpn("v_exc", vpn_mode="except", vpn_rules=["bank.exe", "sberbank.ru"])
        with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            cfg = core.build_multi_config([vpn], target="desktop")

        dns = cfg["dns"]
        self.assertEqual(dns["final"], "doh")
        dns_rules = dns["rules"]
        self.assertTrue(
            any(r.get("process_name") == ["bank.exe"] and r.get("server") == "dns-local" for r in dns_rules),
            f"missing process_name->dns-local DNS rule in {dns_rules}",
        )
        self.assertTrue(
            any(r.get("domain_suffix") == ["sberbank.ru"] and r.get("server") == "dns-local" for r in dns_rules),
            f"missing domain_suffix->dns-local DNS rule in {dns_rules}",
        )
        _assert_singbox_accepts(self, cfg)

    # ------------------------------------------------------------------
    # 5. Kill switch activated BEFORE stop_singbox / launch_singbox
    # ------------------------------------------------------------------
    def test_start_multi_obhod_enables_kill_switch_before_restart(self) -> None:
        events: list[str] = []

        class _FakePlat:
            def ensure_singbox(self):
                return Path("/fake/sing-box")

            def find_running_pid(self):
                return 999

            def clear_leftovers(self):
                pass

            def enable_kill_switch(self, ips=None):
                events.append("enable_kill_switch")

            def disable_kill_switch(self):
                events.append("disable_kill_switch")

            def stop_singbox(self):
                events.append("stop_singbox")

            def launch_singbox(self, cfg_path):
                events.append("launch_singbox")
                return True

            def apply_privacy_policies(self):
                events.append("apply_privacy_policies")

            def restore_privacy_policies(self):
                events.append("restore_privacy_policies")

            def protect_file(self, path):
                pass

            def app_dir(self):
                return Path(tmp_dir)

            def prepare_privileges(self):
                return True

            def core_log_tail(self):
                return ""

        vpn = _make_vpn("v1", vpn_mode="all")
        with tempfile.TemporaryDirectory() as tmp_dir:
            opts_on = dict(core.DEFAULT_OPTIONS, kill_switch=True, browser_privacy=True)
            with mock.patch.object(core, "plat", _FakePlat()), \
                 mock.patch.object(core, "list_servers", return_value=[vpn]), \
                 mock.patch.object(core, "get_options", return_value=opts_on), \
                 mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)), \
                 mock.patch.object(core, "check_config", return_value=(True, "")), \
                 mock.patch.object(core, "config_file", return_value=Path(tmp_dir) / "cfg.json"):
                core.start_multi_obhod()

            self.assertIn("enable_kill_switch", events)
            self.assertIn("stop_singbox", events)
            self.assertIn("launch_singbox", events)
            self.assertLess(events.index("enable_kill_switch"), events.index("stop_singbox"))
            self.assertLess(events.index("enable_kill_switch"), events.index("launch_singbox"))

            events.clear()
            opts_off = dict(core.DEFAULT_OPTIONS, kill_switch=False, browser_privacy=False)
            with mock.patch.object(core, "plat", _FakePlat()), \
                 mock.patch.object(core, "list_servers", return_value=[vpn]), \
                 mock.patch.object(core, "get_options", return_value=opts_off), \
                 mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)), \
                 mock.patch.object(core, "check_config", return_value=(True, "")), \
                 mock.patch.object(core, "config_file", return_value=Path(tmp_dir) / "cfg.json"):
                core.start_multi_obhod()

            self.assertIn("disable_kill_switch", events)

    # ------------------------------------------------------------------
    # 6. No background ping storms and no probing SS port 8388
    # ------------------------------------------------------------------
    def test_server_endpoint_never_returns_shadowsocks_8388(self) -> None:
        vps = _make_vpn("vps1")
        ep = failover.server_endpoint(vps)
        if ep is not None:
            self.assertNotEqual(ep[1], 8388, "server_endpoint must not probe Shadowsocks port 8388")
            self.assertEqual(ep[1], 443)

    def test_telemetry_loop_no_auto_bg_ping_when_stable(self) -> None:
        bridge = webview.ObhodBridge()
        bridge._last_all_ping = 0.0
        bridge._last_active_ping = 0.0
        srv = _make_vpn("vps1")
        srv["hosts"] = ["203.0.113.10", "203.0.113.11"]

        def stop_immediately(timeout=None):
            bridge._stop_evt.set()
            return True

        with mock.patch.object(core, "is_obhod_on", return_value=True), \
             mock.patch.object(net, "probe_tunnel_http", return_value=(25, "1.1.1.1")), \
             mock.patch.object(core, "list_servers", return_value=[srv]), \
             mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(bridge, "_start_bg_ping") as m_bg_ping, \
             mock.patch.object(failover, "measure_server_latency") as m_measure, \
             mock.patch.object(bridge, "_trigger_exit_ip_refresh"), \
             mock.patch.object(bridge._stop_evt, "wait", side_effect=stop_immediately):
            bridge._telemetry_loop()

        m_bg_ping.assert_not_called()
        m_measure.assert_not_called()

    # ------------------------------------------------------------------
    # 7. strict_route defaults & browser DoH off policy
    # ------------------------------------------------------------------
    def test_strict_route_default_by_mode(self) -> None:
        opts = dict(core.DEFAULT_OPTIONS, kill_switch=False)
        with mock.patch.object(core, "get_options", return_value=opts), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            cfg_all = core.build_multi_config([_make_vpn("v1", vpn_mode="all")], target="desktop")
            cfg_exc = core.build_multi_config([_make_vpn("v2", vpn_mode="except")], target="desktop")
            cfg_only = core.build_multi_config([_make_vpn("v3", vpn_mode="only", vpn_rules=["discord.com"])], target="desktop")

        self.assertIs(cfg_all["inbounds"][0]["strict_route"], True)
        self.assertIs(cfg_exc["inbounds"][0]["strict_route"], True)
        self.assertIs(cfg_only["inbounds"][0]["strict_route"], False)

    def test_win_privacy_policy_specs_cover_doh_and_browsers(self) -> None:
        specs = win.PRIVACY_POLICY_SPECS
        joined = "\n".join(f"{p}:{k}:{v}" for p, k, _t, v in specs)
        for browser in ("Chrome", "Edge", "Brave", "YandexBrowser"):
            self.assertIn(browser, joined, f"missing {browser} in PRIVACY_POLICY_SPECS")
            doh_entries = [v for p, k, _t, v in specs if browser in p and k == "DnsOverHttpsMode"]
            self.assertEqual(doh_entries, ["off"], f"{browser} must set DnsOverHttpsMode=off")
        self.assertTrue(any("Firefox" in p for p, *_ in specs), "missing Firefox in PRIVACY_POLICY_SPECS")

    # ------------------------------------------------------------------
    # 8. browser_privacy option and Linux Firefox user.js management
    # ------------------------------------------------------------------
    def test_browser_privacy_option_and_start_multi_obhod_calls(self) -> None:
        self.assertIn("browser_privacy", core.DEFAULT_OPTIONS)
        self.assertIs(core.DEFAULT_OPTIONS["browser_privacy"], True)

        events: list[str] = []

        class _FakePlat:
            def ensure_singbox(self):
                return Path("/fake/sing-box")

            def find_running_pid(self):
                return 999

            def clear_leftovers(self):
                pass

            def enable_kill_switch(self, ips=None):
                pass

            def disable_kill_switch(self):
                pass

            def stop_singbox(self):
                pass

            def launch_singbox(self, cfg_path):
                return True

            def apply_privacy_policies(self):
                events.append("apply_privacy_policies")

            def restore_privacy_policies(self):
                events.append("restore_privacy_policies")

            def protect_file(self, path):
                pass

            def app_dir(self):
                return Path(tmp_dir)

            def prepare_privileges(self):
                return True

            def core_log_tail(self):
                return ""

        vpn = _make_vpn("v1", vpn_mode="all")
        with tempfile.TemporaryDirectory() as tmp_dir:
            for flag, expected in ((True, "apply_privacy_policies"), (False, "restore_privacy_policies")):
                events.clear()
                opts = dict(core.DEFAULT_OPTIONS, browser_privacy=flag)
                with mock.patch.object(core, "plat", _FakePlat()), \
                     mock.patch.object(core, "list_servers", return_value=[vpn]), \
                     mock.patch.object(core, "get_options", return_value=opts), \
                     mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)), \
                     mock.patch.object(core, "check_config", return_value=(True, "")), \
                     mock.patch.object(core, "config_file", return_value=Path(tmp_dir) / "cfg.json"):
                    core.start_multi_obhod()
                self.assertIn(expected, events)

    def test_linux_firefox_privacy_user_js_apply_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_home:
            prof = Path(tmp_home) / ".mozilla" / "firefox" / "test.default-release"
            prof.mkdir(parents=True)
            (prof / "prefs.js").write_text("// prefs\n", encoding="utf-8")
            user_js = prof / "user.js"
            user_js.write_text('user_pref("browser.startup.homepage", "about:home");\n', encoding="utf-8")

            with mock.patch.dict(os.environ, {"HOME": tmp_home}), \
                 mock.patch.object(Path, "home", return_value=Path(tmp_home)):
                linux.apply_privacy_policies()
                after_apply = user_js.read_text(encoding="utf-8")
                self.assertIn("media.peerconnection.ice.default_address_only", after_apply)
                self.assertIn("geo.enabled", after_apply)
                self.assertIn("browser.startup.homepage", after_apply)

                linux.restore_privacy_policies()
                after_restore = user_js.read_text(encoding="utf-8")
                self.assertNotIn("media.peerconnection.ice.default_address_only", after_restore)
                self.assertNotIn("geo.enabled", after_restore)
                self.assertIn("browser.startup.homepage", after_restore)

    # ------------------------------------------------------------------
    # 9. Hysteria2 certificate pinning without insecure: true
    # ------------------------------------------------------------------
    def test_hy2_certificate_pinning_disables_insecure(self) -> None:
        pem = "-----BEGIN CERTIFICATE-----\nMIIBFAKECERT\n-----END CERTIFICATE-----\n"
        srv_with_cert = _make_vpn("v_cert", hy2_cert=pem)
        outs_cert, _ = core.build_outbounds(srv_with_cert, "hy2")
        hy2_ob = next(o for o in outs_cert if o.get("type") == "hysteria2")
        self.assertEqual(hy2_ob["tls"].get("certificate"), pem.strip() if isinstance(hy2_ob["tls"].get("certificate"), str) else hy2_ob["tls"].get("certificate"))
        self.assertTrue(hy2_ob["tls"].get("certificate"))
        self.assertNotEqual(hy2_ob["tls"].get("insecure"), True)

        srv_no_cert = _make_vpn("v_nocert")
        outs_nocert, _ = core.build_outbounds(srv_no_cert, "hy2")
        hy2_nocert = next(o for o in outs_nocert if o.get("type") == "hysteria2")
        self.assertIs(hy2_nocert["tls"].get("insecure"), True)

    # ------------------------------------------------------------------
    # 10. Neutral interface names
    # ------------------------------------------------------------------
    def test_neutral_interface_names(self) -> None:
        self.assertNotIn("obh", core.TUN_NAME.lower())
        self.assertEqual(core.TUN_NAME, "vnic")
        self.assertNotIn("obh", getattr(awg, "_LINUX_IFACE", "").lower())
        self.assertEqual(getattr(awg, "_LINUX_IFACE", ""), "vnicwg")

        vpn = _make_vpn("v1", vpn_mode="all")
        with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
             mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
            multi_cfg = core.build_multi_config([vpn], target="desktop")
            single_cfg = core.build_config("vpn", vpn, target="desktop")

        for label, cfg in (("multi", multi_cfg), ("single", single_cfg)):
            ifname = cfg["inbounds"][0]["interface_name"]
            self.assertTrue(ifname.startswith("vnic"), f"{label} interface_name={ifname!r} must start with 'vnic'")
            self.assertNotIn("obh", ifname.lower())
            self.assertLessEqual(len(ifname), 15)

    # ------------------------------------------------------------------
    # 11. Native AWG / OpenVPN do not leak domains to local DNS by default
    # ------------------------------------------------------------------
    def test_awg_apply_routing_mode_does_not_resolve_domains_by_default(self) -> None:
        import base64
        key = base64.b64encode(bytes(range(1, 33))).decode()
        base_cfg = (
            "[Interface]\n"
            f"PrivateKey = {key}\n"
            "Address = 192.0.2.2/32, 2001:db8::2/128\n"
            "DNS = 192.0.2.53\n"
            "MTU = 1280\n"
            "Jc = 4\nJmin = 40\nJmax = 70\n"
            "S1 = 10\nS2 = 20\n"
            "H1 = 1000000000\nH2 = 1000000001\nH3 = 3000000002\nH4 = 4000000003\n\n"
            "[Peer]\n"
            f"PublicKey = {key}\n"
            "Endpoint = 203.0.113.10:51820\n"
            "AllowedIPs = 0.0.0.0/0\n"
        )
        lists = {"proxy_domains": ["blocked.example.com"], "proxy_cidr": ["192.0.2.0/24"]}
        with mock.patch("socket.getaddrinfo") as m_dns:
            out = awg.apply_routing_mode(base_cfg, mode="vpn_plus", lists=lists)
        m_dns.assert_not_called()
        self.assertIn("192.0.2.0/24", out)

    def test_openvpn_apply_routing_mode_does_not_resolve_domains_by_default(self) -> None:
        base_cfg = (
            "client\n"
            "dev tun\n"
            "remote 203.0.113.10 1194\n"
            "remote-cert-tls server\n"
            "<ca>\nFAKE\n</ca>\n"
        )
        lists = {"proxy_domains": ["blocked.example.com"], "proxy_cidr": ["192.0.2.0/24"]}
        with mock.patch("socket.getaddrinfo") as m_dns:
            out = openvpn.apply_routing_mode(base_cfg, mode="vpn_plus", lists=lists)
        m_dns.assert_not_called()
        self.assertIn("192.0.2.0", out)

    # ------------------------------------------------------------------
    # Append-only review regression tests
    # ------------------------------------------------------------------
    def test_win_kill_switch_v6_chunking_and_rollback_on_failure(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, *args, **kwargs):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(win, "is_admin", return_value=True), \
             mock.patch.object(win, "system_exe", side_effect=lambda name: name), \
             mock.patch.object(win, "_physical_ipv4_addrs", return_value=["192.168.1.5"]), \
             mock.patch.object(win, "run_hidden", side_effect=fake_run):
            win.enable_kill_switch(["203.0.113.10", "2001:db8::1"])
            cmds = [" ".join(c) for c in calls]

        v4_rules = [c for c in cmds if " add rule name=OBHOD-KillSwitch " in c]
        v6_rules = [c for c in cmds if " add rule name=OBHOD-KillSwitch-v6" in c]
        self.assertTrue(v4_rules, f"expected IPv4 add rule, got: {cmds}")
        self.assertTrue(v6_rules, f"expected IPv6 add rule, got: {cmds}")
        import ipaddress
        for rule in v4_rules:
            remote = next(tok.split("=", 1)[1] for tok in rule.split() if tok.startswith("remoteip="))
            target_v4 = ipaddress.IPv4Address("203.0.113.10")
            for net_str in remote.split(","):
                self.assertNotIn(target_v4, ipaddress.IPv4Network(net_str))
        for rule in v6_rules:
            remote = next(tok.split("=", 1)[1] for tok in rule.split() if tok.startswith("remoteip="))
            target_v6 = ipaddress.IPv6Address("2001:db8::1")
            for net_str in remote.split(","):
                self.assertNotIn(target_v6, ipaddress.IPv6Network(net_str))

        # 8+ IPv6 servers: chunking keeps every netsh command <= 7000 chars
        many_v6 = [f"2001:db8:{i:x}::1" for i in range(1, 10)]
        calls.clear()
        with mock.patch.object(win, "is_admin", return_value=True), \
             mock.patch.object(win, "system_exe", side_effect=lambda name: name), \
             mock.patch.object(win, "_physical_ipv4_addrs", return_value=["192.168.1.5"]), \
             mock.patch.object(win, "run_hidden", side_effect=fake_run):
            win.enable_kill_switch(["203.0.113.10", *many_v6])
            cmds_many = [" ".join(c) for c in calls]

        for c in cmds_many:
            self.assertLessEqual(len(c), 7000, f"netsh command exceeded 7000 chars: {len(c)}")
        v6_names = [
            tok.split("=", 1)[1]
            for cmd in calls
            if "add" in cmd
            for tok in cmd
            if tok.startswith("name=OBHOD-KillSwitch-v6")
        ]
        self.assertIn("OBHOD-KillSwitch-v6", v6_names)
        self.assertTrue(any(n == "OBHOD-KillSwitch-v6-2" for n in v6_names), f"expected chunked v6 rule, got: {v6_names}")

        # Rollback on v6 rule failure: deletes OBHOD-KillSwitch and raises RuntimeError
        calls.clear()

        def fail_on_v6(cmd, *args, **kwargs):
            calls.append(list(cmd))
            joined = " ".join(cmd)
            if " add rule name=OBHOD-KillSwitch-v6" in joined:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="netsh failed")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(win, "is_admin", return_value=True), \
             mock.patch.object(win, "system_exe", side_effect=lambda name: name), \
             mock.patch.object(win, "_physical_ipv4_addrs", return_value=["192.168.1.5"]), \
             mock.patch.object(win, "run_hidden", side_effect=fail_on_v6):
            with self.assertRaises(RuntimeError):
                win.enable_kill_switch(["203.0.113.10", "2001:db8::1"])

        rollback_cmds = [" ".join(c) for c in calls]
        v6_fail_idx = next(i for i, c in enumerate(rollback_cmds) if " add rule name=OBHOD-KillSwitch-v6" in c)
        self.assertTrue(
            any("delete rule name=OBHOD-KillSwitch" in c for c in rollback_cmds[v6_fail_idx + 1:]),
            f"expected rollback delete of OBHOD-KillSwitch after v6 failure, got: {rollback_cmds}",
        )

    def test_start_multi_obhod_kill_switch_includes_native_vpn_ip(self) -> None:
        import base64
        ks_received: list[object] = []

        class _FakePlat:
            def ensure_singbox(self):
                return Path("/fake/sing-box")

            def find_running_pid(self):
                return None

            def clear_leftovers(self):
                pass

            def enable_kill_switch(self, ips=None):
                ks_received.append(ips)

            def disable_kill_switch(self):
                pass

            def stop_singbox(self):
                pass

            def launch_singbox(self, cfg_path):
                return True

            def apply_privacy_policies(self):
                pass

            def restore_privacy_policies(self):
                pass

            def protect_file(self, path):
                pass

            def app_dir(self):
                return Path(tmp_dir)

            def prepare_privileges(self):
                return True

            def core_log_tail(self):
                return ""

        key = base64.b64encode(bytes(range(1, 33))).decode()
        awg_text = (
            "[Interface]\n"
            f"PrivateKey = {key}\n"
            "Address = 192.0.2.2/32\n"
            "DNS = 192.0.2.53\n"
            "MTU = 1280\n"
            "Jc = 4\nJmin = 40\nJmax = 70\n"
            "S1 = 10\nS2 = 20\n"
            "H1 = 1000000000\nH2 = 1000000001\nH3 = 3000000002\nH4 = 4000000003\n\n"
            "[Peer]\n"
            f"PublicKey = {key}\n"
            "Endpoint = 198.51.100.77:51820\n"
            "AllowedIPs = 0.0.0.0/0\n"
        )
        native_srv = {
            "id": "awg1",
            "awg_id": "awg1",
            "name": "Native AWG",
            "host": "198.51.100.77",
            "enabled": True,
            "vpn_mode": "all",
            "vpn_rules": [],
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            conf_path = Path(tmp_dir) / "awg1.conf"
            conf_path.write_text(awg_text, encoding="utf-8")
            opts = dict(core.DEFAULT_OPTIONS, kill_switch=True)
            with mock.patch.object(core, "plat", _FakePlat()), \
                 mock.patch.object(core, "list_servers", return_value=[native_srv]), \
                 mock.patch.object(core, "native_path", return_value=conf_path), \
                 mock.patch.object(core, "awg_path", return_value=conf_path), \
                 mock.patch.object(core, "get_options", return_value=opts), \
                 mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)), \
                 mock.patch.object(core, "config_file", return_value=Path(tmp_dir) / "cfg.json"), \
                 mock.patch.object(awg, "start", return_value=(True, "")):
                core.start_multi_obhod()

        self.assertTrue(ks_received, "enable_kill_switch must be called for enabled native VPN with kill_switch=True")
        self.assertIn("198.51.100.77", ks_received[0])

    def test_failover_server_endpoint_skips_ss_8388_only_server(self) -> None:
        ss_only = {
            "id": "ss1",
            "name": "SS Only",
            "host": "203.0.113.20",
            "ss": {"port": 8388, "method": "2022-blake3-aes-128-gcm", "password": "MDEyMzQ1Njc4OWFiY2RlZg=="},
        }
        ep = failover.server_endpoint(ss_only)
        if ep is not None:
            self.assertNotEqual(ep[1], 8388, "server_endpoint must never return Shadowsocks port 8388")

    def test_awg_and_openvpn_vpn_minus_skip_local_dns_by_default(self) -> None:
        import base64
        key = base64.b64encode(bytes(range(1, 33))).decode()
        awg_cfg = (
            "[Interface]\n"
            f"PrivateKey = {key}\n"
            "Address = 192.0.2.2/32, 2001:db8::2/128\n"
            "DNS = 192.0.2.53\n"
            "MTU = 1280\n"
            "Jc = 4\nJmin = 40\nJmax = 70\n"
            "S1 = 10\nS2 = 20\n"
            "H1 = 1000000000\nH2 = 1000000001\nH3 = 3000000002\nH4 = 4000000003\n\n"
            "[Peer]\n"
            f"PublicKey = {key}\n"
            "Endpoint = 203.0.113.10:51820\n"
            "AllowedIPs = 0.0.0.0/0\n"
        )
        ovpn_cfg = (
            "client\n"
            "dev tun\n"
            "remote 203.0.113.10 1194\n"
            "remote-cert-tls server\n"
            "<ca>\nFAKE\n</ca>\n"
        )
        lists = {"always_direct_domains": ["example.ru"]}
        with mock.patch("socket.getaddrinfo") as m_dns:
            awg.apply_routing_mode(awg_cfg, mode="vpn_minus", lists=lists)
            openvpn.apply_routing_mode(ovpn_cfg, mode="vpn_minus", lists=lists)
        m_dns.assert_not_called()

    def test_probe_tunnel_http_uses_tls_sni_and_closes_socket_on_ssl_error(self) -> None:
        import ssl

        raw_sock = mock.MagicMock()
        ctx = mock.MagicMock()
        ctx.wrap_socket.side_effect = ssl.SSLError("tls failed")

        with mock.patch.object(net.socket, "create_connection", return_value=raw_sock), \
             mock.patch.object(net.ssl, "create_default_context", return_value=ctx):
            rtt, _host = net.probe_tunnel_http(timeout_ms=500)

        self.assertIsNone(rtt)
        ctx.wrap_socket.assert_called()
        _, kwargs = ctx.wrap_socket.call_args
        self.assertEqual(kwargs.get("server_hostname"), "cp.cloudflare.com")
        raw_sock.close.assert_called()


if __name__ == "__main__":
    unittest.main()
