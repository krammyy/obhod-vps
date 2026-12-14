import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import obhod_core as core
import obhod_openvpn as ovpn
from obhod_net import summarize

PROFILE = '''client
dev tun
proto tcp
remote example.test 1194
remote-cert-tls server
route 192.0.2.0 255.255.255.0
dhcp-option DNS 192.0.2.1
<auth-user-pass>
example-user
example-pass
</auth-user-pass>
<ca>
-----BEGIN CERTIFICATE-----
ZHVtbXk=
-----END CERTIFICATE-----
</ca>
'''

class NativeTests(unittest.TestCase):
    def test_self_contained_profile_preserves_routes_dns_and_credentials(self):
        self.assertEqual(ovpn.validate_config(PROFILE), PROFILE)

    def test_privileged_options_and_external_files_rejected(self):
        for line in ('up cmd.exe', 'config another.ovpn', 'ca certificate.pem', 'management 127.0.0.1 1234', 'script-security 3', 'auth-user-pass secret.txt', '<connection>'):
            with self.subTest(line=line), self.assertRaises(ValueError):
                ovpn.validate_config(PROFILE + line + '\n')

    def test_import_metadata_and_rejected_edit(self):
        with TemporaryDirectory() as tmp, patch.object(core, 'plat', SimpleNamespace(app_dir=lambda: Path(tmp), protect_file=lambda p: None)):
            path = Path(tmp) / 'example.ovpn'
            path.write_text(PROFILE, encoding='utf-8')
            record = core.import_ovpn(path, make_active=True)
            self.assertEqual(core.native_protocol(core.active_server()), 'OpenVPN')
            self.assertNotIn('example-pass', core.servers_path().read_text(encoding='utf-8'))
            with self.assertRaises(ValueError):
                core.save_native_config(record, PROFILE + 'up cmd.exe\n')
            self.assertEqual(core.native_path(record).read_text(encoding='utf-8'), PROFILE)
            core.remove_server(record['id'])
            self.assertFalse(core.native_path(record).exists())

    def test_monitor_reports_latest_ping_and_loss_independently(self):
        self.assertEqual(summarize([]), (None, None, 'Измерение…'))
        self.assertEqual(summarize([20, 40, None, 21]), (21, 25, 'Есть потери'))
        self.assertEqual(summarize([None]), (None, 100, 'Нет ответа'))
