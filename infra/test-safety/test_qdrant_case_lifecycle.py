"""Refusal tests for destructive transitions with unverified Qdrant state."""
from pathlib import Path
import unittest
from unittest.mock import Mock

import gate
from qdrant_case_lifecycle import QdrantLifecycle, VECTOR


class QdrantLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.http = Mock()
        self.case = QdrantLifecycle(Path('unused'), 'ws01st' + 'a' * 24, 'b' * 64, 'unit', self.http)
        self.case.record = dict(self.case.fixed, binding='c' * 32, generation='d' * 32,
                                issued=1000, previous=None, state='CLEANING')

    def test_cleanup_does_not_delete_collection_with_active_grant(self):
        self.case.grant = Mock(return_value=self.case.payload('active'))
        self.case.collection = Mock(return_value={'config': {'params': {'vectors': VECTOR}}})
        with self.assertRaisesRegex(gate.Refused, 'QDRANT_DELETE_BINDING_UNKNOWN'):
            self.case.cleanup()
        self.http.call.assert_not_called()

    def test_grant_for_different_collection_is_refused(self):
        self.case.collection = Mock(return_value={})
        self.http.call.return_value = {'id': self.case.point_id,
                                       'payload': dict(self.case.payload('revoked'), collection='different')}
        with self.assertRaisesRegex(gate.Refused, 'QDRANT_GRANT_BINDING_CHANGED'):
            self.case.grant()
