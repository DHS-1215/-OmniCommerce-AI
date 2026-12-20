"""HMAC logic tests use fake keys and temporary files, never real secrets."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('secret_integrity', Path(__file__).with_name('secret_integrity.py'))
integrity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(integrity)

RUN = 'ws01st' + '1' * 24
OTHER = 'ws01st' + '2' * 24
KEY = b'k' * 32


class SecretIntegrityTests(unittest.TestCase):
    def test_roundtrip_uses_constant_time_comparison(self):
        tag = integrity.secret_tag(KEY, 'fixture', RUN, 'redis', 'acl', b'fake-data')
        with patch.object(integrity.hmac, 'compare_digest', wraps=integrity.hmac.compare_digest) as compare:
            self.assertIsNone(integrity.verify_secret_tag(tag, KEY, 'fixture', RUN, 'redis', 'acl', b'fake-data'))
        compare.assert_called_once()

    def test_fake_file_in_place_modification_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fixture'
            path.write_bytes(b'fake-one')
            tag = integrity.secret_tag(KEY, 'fixture', RUN, 'redis', 'runtime_password', path.read_bytes())
            path.write_bytes(b'fake-two')
            with self.assertRaisesRegex(integrity.IntegrityRefused, 'HMAC_MISMATCH'):
                integrity.verify_secret_tag(tag, KEY, 'fixture', RUN, 'redis', 'runtime_password', path.read_bytes())

    def test_cross_run_service_purpose_or_key_is_rejected(self):
        tag = integrity.secret_tag(KEY, 'fixture', RUN, 'redis', 'acl', b'fake-data')
        cases = [(KEY, 'fixture', OTHER, 'redis', 'acl'),
                 (KEY, 'fixture', RUN, 'redis', 'health_password'),
                 (KEY, 'fixture', RUN, 'postgres', 'bootstrap_password'),
                 (b'z' * 32, 'fixture', RUN, 'redis', 'acl'),
                 (KEY, 'other', RUN, 'redis', 'acl')]
        for key, key_id, run, service, purpose in cases:
            with self.subTest(service=service, purpose=purpose):
                with self.assertRaisesRegex(integrity.IntegrityRefused, 'HMAC_MISMATCH'):
                    integrity.verify_secret_tag(tag, key, key_id, run, service, purpose, b'fake-data')

    def test_missing_or_invalid_inputs_fail_closed(self):
        cases = [(None, 'fixture', RUN, 'redis', 'acl', b'x'),
                 (b'x', 'fixture', RUN, 'redis', 'acl', b'x'),
                 (KEY, '', RUN, 'redis', 'acl', b'x'),
                 (KEY, 'fixture', 'bad', 'redis', 'acl', b'x'),
                 (KEY, 'fixture', RUN, 'redis', 'unknown', b'x'),
                 (KEY, 'fixture', RUN, 'redis', 'acl', b'')]
        for args in cases:
            with self.subTest(code=type(args[0]).__name__):
                with self.assertRaises(integrity.IntegrityRefused): integrity.secret_tag(*args)
        with self.assertRaisesRegex(integrity.IntegrityRefused, 'HMAC_TAG_UNKNOWN'):
            integrity.verify_secret_tag('bad', KEY, 'fixture', RUN, 'redis', 'acl', b'x')

    def test_every_current_secret_purpose_supported(self):
        for service, purposes in integrity._PURPOSES.items():
            for purpose in purposes:
                with self.subTest(service=service, purpose=purpose):
                    tag = integrity.secret_tag(KEY, 'fixture', RUN, service, purpose, b'fixture')
                    integrity.verify_secret_tag(tag, KEY, 'fixture', RUN, service, purpose, b'fixture')


if __name__ == '__main__':
    unittest.main(verbosity=2)
