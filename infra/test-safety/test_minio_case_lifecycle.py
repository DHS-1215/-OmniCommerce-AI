"""Focused MinIO identity and authorization guard regressions."""
from pathlib import Path
import unittest
from unittest.mock import Mock

import gate
from minio_case_lifecycle import MinioCases


class MinioCasesTests(unittest.TestCase):
    def setUp(self):
        self.cli = Mock()
        self.case = MinioCases(Path('unused'), 'ws01st' + 'a'*24, 'b'*64, 'unit', self.cli)
        self.case.row = dict(self.case.fixed, state='CLEANING', binding='c'*32, generation='d'*32, retired=[])

    def test_cleanup_refuses_wrong_bucket_binding_before_mutating(self):
        self.case.user = Mock(return_value=None)
        self.case.bucket_exists = Mock(return_value=True)
        self.case.tags = Mock(return_value={'ws01-binding': 'replaced'})
        with self.assertRaisesRegex(gate.Refused, 'MINIO_BUCKET_BINDING_CHANGED'):
            self.case.cleanup()
        self.cli.assert_not_called()

    def test_bucket_policy_excludes_management_and_other_buckets(self):
        arn = 'arn:aws:s3:::' + self.case.bucket
        scope = [(set(x['Action']), x['Resource']) for x in self.case.policy_spec['Statement']]
        self.assertEqual(scope, [({'s3:ListBucket'}, [arn]),
                                ({'s3:GetObject', 's3:PutObject', 's3:DeleteObject'}, [arn+'/*'])])
