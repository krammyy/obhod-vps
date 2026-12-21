# -*- coding: utf-8 -*-
"""Tests for the 'only specified' per-VPN Kill Switch scope."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import obhod_core as core


class KillSwitchOnlyTests(unittest.TestCase):
    def test_normalize_ks_scope(self) -> None:
        self.assertEqual(core._normalize_ks_scope("all"), "all")
        self.assertEqual(core._normalize_ks_scope("vpn_rules"), "vpn_rules")
        self.assertEqual(core._normalize_ks_scope("only"), "only")
        self.assertEqual(core._normalize_ks_scope("unknown"), "vpn_rules")
        self.assertEqual(core._normalize_ks_scope(None), "vpn_rules")

    def test_build_multi_config_only_scope_rejects_only_selected_rules(self) -> None:
        vpn = {
            "id": "v1",
            "name": "Test VPN",
            "host": "1.2.3.4",
            "enabled": False,
            "vpn_mode": "all",
            "vpn_rules": [],
            "kill_switch": True,
            "kill_switch_scope": "only",
            "kill_switch_strict_when_off": True,
            "kill_switch_rules": ["discord.com", "10.20.0.0/16", "QTalk.exe"],
            "ss": {"port": 8388, "method": "2022-blake3-aes-128-gcm", "password": "test"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(core, "get_options", return_value=dict(core.DEFAULT_OPTIONS)), \
                 mock.patch.object(core, "get_lists", return_value=dict(core.DEFAULT_LISTS)):
                cfg = core.build_multi_config([vpn], target="desktop")

        rules = cfg["route"]["rules"]
        reject_rules = [r for r in rules if r.get("action") == "reject"]
        self.assertEqual(
            reject_rules,
            [
                {"ip_cidr": ["10.20.0.0/16"], "action": "reject"},
                {"process_name": ["QTalk.exe"], "action": "reject"},
                {"domain_suffix": ["discord.com"], "action": "reject"},
            ],
        )
        # Must NOT block everything else
        self.assertFalse(any(r == {"action": "reject"} for r in rules))

    def test_ui_contains_only_ks_scope_controls(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-ks-scope="only"', html)
        self.assertIn('id="edKsRules"', html)
        self.assertIn('id="edKsAppsList"', html)
        self.assertIn("openAppPicker('ks')", html)


if __name__ == "__main__":
    unittest.main()
