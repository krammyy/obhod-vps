from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import obhod_openvpn as vpn

class BundleTest(unittest.TestCase):
    def test_prefers_private_engine_and_selects_dedicated_adapter(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'openvpn' / 'bin' / 'openvpn.exe'
            path.parent.mkdir(parents=True)
            path.touch()
            with patch.object(vpn, 'bundle_root', return_value=Path(tmp) / 'openvpn'):
                self.assertEqual(vpn.driver_path(), path)
                self.assertEqual(vpn.adapter_args(path), ['--disable-dco', '--dev-node', 'OBHOD OpenVPN'])

    def test_existing_external_engine_does_not_require_obhod_adapter(self):
        with patch.object(vpn, 'bundle_root', return_value=Path('X:/OBHOD/openvpn')):
            self.assertEqual(vpn.adapter_args(Path('X:/OpenVPN/bin/openvpn.exe')), [])
