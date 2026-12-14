import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch, Mock

import obhod_core as core
import obhod_profiles as profiles


class ReadinessTest(unittest.TestCase):
    def start(self, standard, direct, via_profile):
        profile = (profiles.parse_profiles('trojan://fake@192.0.2.1:443')[0]
                   if standard else {'name': 'Legacy', 'host': '192.0.2.1'})
        with ExitStack() as stack:
            def stub(key, result):
                return stack.enter_context(patch.object(core, key, return_value=result))
            stub('active_server', profile)
            stub('get_mode', 'work')
            stub('is_obhod_on', False)
            stub('write_config', Path('unused.json'))
            stub('check_config', (True, ''))
            stub('stop_obhod', None)
            direct_call = stub('tunnel_ip', direct)
            probe_call = stack.enter_context(patch.object(core, 'profile_tunnel_ip', create=True, return_value=via_profile))
            stack.enter_context(patch.object(core.time, 'sleep'))
            stack.enter_context(patch.object(core, 'plat', Mock(launch_singbox=Mock(return_value=True)), create=True))
            result = core.start_obhod()
            return result[0], direct_call.call_count, probe_call.call_count

    def test_imported_provider_can_have_different_exit_ip(self):
        self.assertEqual(self.start(True, (True, '192.0.2.1'), (True, '203.0.113.1')), (True, 0, 1))

    def test_imported_provider_does_not_accept_direct_fallback(self):
        self.assertEqual(self.start(True, (True, '192.0.2.1'), (False, 'unavailable')), (False, 0, 3))

    def test_legacy_still_requires_matching_exit_ip(self):
        self.assertEqual(self.start(False, (True, '203.0.113.1'), (True, '192.0.2.1')), (False, 3, 0))
