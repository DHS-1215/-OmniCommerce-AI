"""Compose policy tests: fabricated values only, never invokes Docker."""
import importlib.util
from pathlib import Path
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))

spec = importlib.util.spec_from_file_location('compose_input_policy', Path(__file__).with_name('compose_input_policy.py'))
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)
RUN = 'ws01st' + '1' * 24
HOST = {'SystemRoot': r'C:\Windows', 'USERPROFILE': r'C:\Users\fixture'}


class ComposeInterpolationTests(unittest.TestCase):
    def test_forms_and_nested_default(self):
        source = '${WS01_TEST_RUN_ID:-${WS01_OPENSEARCH_RUN_ID:?required}} $WS01_TEST_QDRANT_API_KEY'
        self.assertEqual(policy.interpolation_names(source), {'WS01_TEST_RUN_ID', 'WS01_OPENSEARCH_RUN_ID', 'WS01_TEST_QDRANT_API_KEY'})
        for operator in (':-', '-', ':?', '?', ':+', '+'):
            with self.subTest(operator=operator):
                self.assertEqual(policy.interpolation_names('${WS01_TEST_RUN_ID' + operator + 'word}'), {'WS01_TEST_RUN_ID'})

    def test_dollar_escape_is_literal(self):
        self.assertEqual(policy.interpolation_names('$$UNAPPROVED $${UNAPPROVED} $$HOME'), set())
        self.assertEqual(policy.interpolation_names('${WS01_TEST_RUN_ID:-$${UNAPPROVED}}'), {'WS01_TEST_RUN_ID'})

    def test_unknown_and_malformed_rejected(self):
        for value in ('$HOME', '${UNKNOWN:-x}', '${WS01_TEST_RUN_ID', '${1BAD}', '${WS01_TEST_RUN_ID/xx}'):
            with self.subTest(value=value):
                with self.assertRaises(policy.PolicyRefused): policy.interpolation_names(value)

    def test_real_template_syntax_without_secrets(self):
        source = (Path(__file__).parents[2] / 'docker-compose.test.yml').read_text(encoding='utf-8')
        self.assertEqual(policy.interpolation_names(source), policy.INTERPOLATION_NAMES)


class ControlledEnvironmentTests(unittest.TestCase):
    def test_host_overrides_are_excluded(self):
        host = dict(HOST, WS01_TEST_RUN_ID='host-run', COMPOSE_FILE='bad', DOCKER_HOST='bad',
                    DOCKER_CONTEXT='bad', PATH=r'C:\attacker', UNAPPROVED='bad')
        result = policy.controlled_environment(host, RUN, 'redis', policy.INTERPOLATION_NAMES)
        self.assertEqual(result['WS01_TEST_RUN_ID'], RUN)
        self.assertEqual(result['PATH'], r'C:\Windows\System32')
        for key in ('COMPOSE_FILE', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'UNAPPROVED'):
            self.assertNotIn(key, result)

    def test_unknown_interpolation_and_identity_refused(self):
        with self.assertRaisesRegex(policy.PolicyRefused, 'INTERPOLATION_NAME_NOT_APPROVED'):
            policy.controlled_environment(HOST, RUN, 'redis', {'UNKNOWN'})
        with self.assertRaisesRegex(policy.PolicyRefused, 'ENVIRONMENT_IDENTITY_INVALID'):
            policy.controlled_environment(HOST, 'invalid', 'redis', set())

    def test_qdrant_has_only_inert_bootstrap_during_input_attestation(self):
        env = policy.controlled_environment(dict(HOST, WS01_TEST_QDRANT_API_KEY='external'),
                                            RUN, 'qdrant', policy.INTERPOLATION_NAMES)
        self.assertEqual(env['WS01_TEST_QDRANT_API_KEY'], policy._INERT)

    def test_minio_attestation_ignores_host_credentials(self):
        env = policy.controlled_environment(dict(HOST, WS01_TEST_MINIO_ROOT_PASSWORD='external'),
                                            RUN, 'minio', policy.INTERPOLATION_NAMES)
        self.assertEqual(env['WS01_TEST_MINIO_ROOT_PASSWORD'], policy._INERT)

    def test_missing_systemroot_and_duplicate_case_refused(self):
        with self.assertRaisesRegex(policy.PolicyRefused, 'WINDOWS_SYSTEMROOT_UNKNOWN'):
            policy.controlled_environment({}, RUN, 'postgres', set())
        with self.assertRaisesRegex(policy.PolicyRefused, 'HOST_ENVIRONMENT_DUPLICATE'):
            policy.controlled_environment(dict(HOST, SYSTEMROOT=r'C:\other'), RUN, 'postgres', set())


if __name__ == '__main__':
    unittest.main(verbosity=2)
