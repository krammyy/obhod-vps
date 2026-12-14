import base64
import unittest

import obhod_awg as awg


# Synthetic fixtures only.
KEY = base64.b64encode(bytes(range(1, 33))).decode()
LEGACY = f"""[Interface]
PrivateKey = {KEY}
Address = 192.0.2.2/32, 2001:db8::2/128
DNS = 192.0.2.53, 2001:db8::53
MTU = 1280
Jc = 4
Jmin = 40
Jmax = 70
S1 = 10
S2 = 20
H1 = 1000000000
H2 = 1000000001
H3 = 3000000002
H4 = 4000000003

[Peer]
PublicKey = {KEY}
Endpoint = example.test:51820
AllowedIPs = 0.0.0.0/0, ::/0
PersistentKeepalive = 25
"""


class ConfigTests(unittest.TestCase):
    def test_legacy_config(self):
        self.assertIsNone(awg.validate_config("\ufeff# comment\r\n" + LEGACY.replace("\n", "\r\n")))
        awg.validate_config(LEGACY.replace("example.test", "[2001:db8::1]"))

    def test_invalid_profiles_are_rejected_without_input_in_error(self):
        for bad in (
            LEGACY.replace(KEY, "secret-marker", 1),
            LEGACY.replace("Jc = 4", "PostUp = secret-marker"),
            LEGACY.replace("Jc = 4", "Jc = 4\njc = 5"),
            LEGACY.replace("Jc = 4", "Jc = 65536"),
            LEGACY.replace("Jmax = 70", "Jmax = 30"),
            LEGACY.replace("4000000003", "4294967296"),
            LEGACY.replace("4000000003", "3000000002"),
            LEGACY.replace("example.test:51820", "https://example.test:51820"),
            LEGACY.replace("example.test:51820", "example.test:0"),
            LEGACY.replace("0.0.0.0/0", "0.0.0.0/99"),
            LEGACY.replace("192.0.2.53", "secret-marker!"),
            LEGACY.replace("[Peer]", "[Peer]\n[Peer]"),
            LEGACY.replace("Jmin = 40\n", ""),
            LEGACY.replace("Jc = 4", "Jc = 4\x00"),
            LEGACY.replace("MTU = 1280", "MTU = 575"),
            LEGACY.replace("MTU = 1280", "MTU = 12\u202880"),
            LEGACY.replace("S1 = 10", "S1 = " + "9" * 5000),
        ):
            with self.assertRaisesRegex(ValueError, "^Invalid AmneziaWG configuration\\.$") as error:
                awg.validate_config(bad)
            self.assertIsNone(error.exception.__context__)
