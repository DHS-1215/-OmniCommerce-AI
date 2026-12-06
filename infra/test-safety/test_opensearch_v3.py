"""OpenSearch V3 scope and host credential checks, without a Docker mutation."""
from pathlib import Path
import unittest
from unittest.mock import Mock

import gate
from opensearch_case_lifecycle import OpenSearchCases
from opensearch_v3 import seal, unseal


class OpenSearchV3Tests(unittest.TestCase):
    run_id = 'ws01st' + 'a' * 24

    def test_credentials_are_dpapi_encrypted_and_run_bound(self):
        material = b'fixture-only client private material'
        protected = seal(self.run_id, material)
        self.assertNotIn(material, protected)
        self.assertEqual(unseal(self.run_id, protected), material)
        with self.assertRaisesRegex(gate.Refused, 'OPENSEARCH_CREDENTIAL_UNSEAL_FAILED'):
            unseal('ws01st' + 'b' * 24, protected)

    def test_cleanup_refuses_replacement_index_before_delete(self):
        http = Mock()
        case = OpenSearchCases(Path('unused'), self.run_id, 'container', 'cluster', 'test', http, None)
        case.row = dict(case.fixed, binding='b' * 32, generation='c' * 32, state='CLEANING',
                        index_uuid='d' * 22, retired=[])
        case.mapped = Mock(return_value=False)
        http.request.return_value = (200, {case.index: {
            'mappings': case.mapping, 'aliases': {}, 'settings': {
                'index.number_of_shards': '1', 'index.number_of_replicas': '0', 'index.uuid': 'e' * 22}}})
        with self.assertRaisesRegex(gate.Refused, 'OPENSEARCH_INDEX_BINDING_CHANGED'):
            case.cleanup()
        self.assertTrue(all(call.args[0] == 'GET' for call in http.request.call_args_list))

    def test_permissions_are_scoped_to_case_index(self):
        case = OpenSearchCases(Path('unused'), self.run_id, 'container', 'cluster', 'test', Mock(), None)
        case.row = {'binding': 'b' * 32}
        self.assertEqual(case.role_spec['cluster_permissions'], ['indices:data/write/bulk'])
        self.assertEqual(case.role_spec['index_permissions'][0]['index_patterns'], [case.index])
        self.assertFalse(case.role_spec['tenant_permissions'])

    def test_failed_runtime_verification_unmaps_activation_without_ready_receipt(self):
        case = OpenSearchCases(Path('unused'), self.run_id, 'container', 'cluster', 'test', Mock(), None)
        case.row = dict(case.fixed, binding='b' * 32, generation='c' * 32, state='ACTIVATING',
                        index_uuid='d' * 22, retired=[])
        case.index_identity = Mock(return_value=case.row['index_uuid'])
        case.role_present = Mock(return_value=True)
        case.client = Mock()
        case.mapped = Mock(side_effect=[False, True])
        case.security = Mock()
        case.verify = Mock(side_effect=gate.Refused('OPENSEARCH_RUNTIME_IDENTITY_CHANGED'))
        case.save = Mock()
        with self.assertRaisesRegex(gate.Refused, 'OPENSEARCH_RUNTIME_IDENTITY_CHANGED'):
            case.provision()
        self.assertEqual(case.security.call_args_list[-1].args, ('rolesmapping', 'DELETE'))
        case.save.assert_not_called()
