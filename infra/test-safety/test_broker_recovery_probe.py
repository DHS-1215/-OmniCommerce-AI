import os
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import patch


@unittest.skipUnless(sys.platform == 'win32', 'Windows process handles required')
class RecoveryProbeTests(unittest.TestCase):
    def test_process_identity_uses_a_real_handle(self):
        import broker_recovery_probe as probe

        access = 0x1000 | probe.win32con.SYNCHRONIZE
        with probe.handle(probe.win32api.OpenProcess(access, False, os.getpid())) as process:
            result = probe.process_identity(process)
        # A Windows venv starts its base interpreter through a redirector.
        self.assertTrue(any(os.path.samefile(result['image'], candidate)
                            for candidate in (sys.executable, sys._base_executable)))
        self.assertTrue(result['sid'].startswith('S-1-'))
        self.assertTrue(result['started'])

    def test_abnormal_exit_uses_the_handle_that_passed_verification(self):
        import broker_recovery_probe as probe

        handle = object()
        identity = dict(image=probe.IMAGE, sid=probe.SID, started='fixture-start')
        config = (16, 3, 1, probe.IMAGE_PATH, '', 0, [], probe.ACCOUNT)
        with patch.object(probe, 'open_service', return_value=nullcontext('service')), patch.object(
            probe.win32service, 'QueryServiceConfig', return_value=config
        ), patch.object(probe.win32service, 'QueryServiceConfig2', return_value=1), patch.object(
            probe, 'running_pid', return_value=10
        ) as running, patch.object(probe.win32api, 'OpenProcess', return_value=handle), patch.object(
            probe, 'handle', return_value=nullcontext(handle)
        ), patch.object(
            probe, 'process_identity', return_value=identity
        ) as check, patch.object(
            probe.win32event, 'WaitForSingleObject',
            side_effect=[probe.win32event.WAIT_TIMEOUT, probe.win32event.WAIT_OBJECT_0]
        ), patch.object(probe.win32api, 'TerminateProcess') as terminate:
            with self.assertRaisesRegex(RuntimeError, 'BROKER_PROCESS_START_MISMATCH'):
                probe.inspect_or_terminate(terminate=True, expected_pid=10, expected_started='old-process')
            terminate.assert_not_called()
            running.side_effect = [10, 11]
            with self.assertRaisesRegex(RuntimeError, 'BROKER_PROCESS_CHANGED'):
                probe.inspect_or_terminate(terminate=True, expected_pid=10, expected_started='fixture-start')
            terminate.assert_not_called()
            running.side_effect = [10, 10]
            result = probe.inspect_or_terminate(terminate=True, expected_pid=10, expected_started='fixture-start')
            check.assert_called_with(handle)
            terminate.assert_called_once_with(handle, 1)
            self.assertTrue(result['terminated'])
