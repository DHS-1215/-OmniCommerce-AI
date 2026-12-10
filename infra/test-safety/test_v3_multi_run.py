import copy
import unittest
from unittest.mock import Mock, patch

import v3_multi_run as multi


class MultiRunTests(unittest.TestCase):
    def setUp(self):
        self.run = 'ws01st' + 'a' * 24
        self.row = dict(run=self.run, state='RUN_READY', components=multi.component_ids(self.run), cases={})
        self.store = Mock()
        self.writes = []
        self.store.write.side_effect = lambda row: self.writes.append(copy.deepcopy(row))
        child = patch.object(multi, 'assert_component', return_value={'state': 'RUN_READY'})
        self.addCleanup(child.stop)
        child.start()

    def transition(self, action):
        return multi.case_transition(self.store, self.row, 'desktop-linux', 'a', action, None)

    def test_failure_preserves_completed_work_and_retry_recovers_only_pending_provider(self):
        calls = []
        ready = set()

        def invoke(row, context, service, name, operation, **kwargs):
            calls.append((service, operation))
            if service == 'qdrant' and operation == 'provision' and service not in ready:
                ready.add(service)
                raise multi.gate.Refused('PROVIDER_RESPONSE_LOST')
            return dict(state='READY', generation=service, cluster='1:2',
                        database_oid=3, owner_oid=4, runtime_oid=5)

        with patch.object(multi, 'invoke_provider', side_effect=invoke):
            with self.assertRaisesRegex(multi.gate.Refused, 'PROVIDER_RESPONSE_LOST'):
                self.transition('provision')
            persisted = self.writes[-1]['cases']['a']['pending']
            self.assertEqual(list(persisted['done']), ['postgres', 'redis'])
            self.assertEqual(persisted['inflight'], 'qdrant')
            with self.assertRaisesRegex(multi.gate.Refused, 'MULTI_CASE_RECOVERY_REQUIRED'):
                self.transition('cleanup')
            result = self.transition('recover')
        self.assertEqual(result['state'], 'READY')
        self.assertEqual([item for item in calls if item[1] == 'recover'],
                         [(service, 'recover') for service in ('postgres', 'redis', 'qdrant')])
        self.assertEqual(calls.count(('qdrant', 'provision')), 1)

    def test_conflicting_provider_generation_does_not_overwrite_success(self):
        with patch.object(multi, 'invoke_provider', side_effect=lambda r, c, s, n, a, **kw:
                          dict(state='READY', generation=s)):
            self.transition('provision')
        prior = copy.deepcopy(self.row)
        with patch.object(multi, 'invoke_provider', return_value=dict(state='READY', generation='foreign')):
            with self.assertRaisesRegex(multi.gate.Refused, 'MULTI_CASE_PROVIDER_STATE_CHANGED'):
                self.transition('recover')
        self.assertEqual(self.row, prior)

    def test_postgres_recovery_rejects_incomplete_identity_receipt(self):
        result = dict(state='VERIFIED', run=self.row['components']['postgres'], service='postgres',
                      case='a', cluster='1:2', generation='b' * 32, database_oid=3, runtime_oid=5)
        with patch.object(multi, 'execute', return_value=result):
            with self.assertRaisesRegex(multi.gate.Refused, 'POSTGRES_RECEIPT_OIDS_MISSING'):
                multi.invoke_provider(self.row, 'desktop-linux', 'postgres', 'a', 'recover')
            result['owner_oid'] = 4
            self.assertEqual(multi.invoke_provider(self.row, 'desktop-linux', 'postgres', 'a', 'recover'), result)
