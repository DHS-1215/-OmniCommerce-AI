import base64
import hashlib
import hmac
import json
import unittest

import gate
from qdrant_case_identity import QdrantCase, issue_token


class QdrantCaseIdentityTests(unittest.TestCase):
    def setUp(self):
        self.run = 'ws01st' + '1' * 24
        self.key = b'k' * 32
        self.case = QdrantCase(self.run, 'a', '2' * 32)

    def decode(self, value):
        header, payload, signature = value.encode('ascii').split(b'.')
        signed = header + b'.' + payload
        expected = base64.urlsafe_b64encode(hmac.digest(self.key, signed, hashlib.sha256)).rstrip(b'=')
        self.assertTrue(hmac.compare_digest(signature, expected))
        return json.loads(base64.urlsafe_b64decode(payload + b'=' * (-len(payload) % 4)))

    def test_token_is_scoped_and_bound_to_generation(self):
        payload = self.decode(issue_token(self.key, self.case, now=1000, ttl=60))
        self.assertEqual(payload['access'], [{'collection': self.run + '_case_a', 'access': 'rw'}])
        self.assertEqual(payload['value_exists']['collection'], self.run + '_grants')
        self.assertEqual(payload['value_exists']['matches'], [{'key': 'case', 'value': 'a'},
                         {'key': 'state', 'value': 'active'}, {'key': 'generation', 'value': '2' * 32}])
        self.assertEqual(payload['exp'], 1060)
        replacement = QdrantCase(self.run, 'a', '3' * 32)
        self.assertNotEqual(issue_token(self.key, self.case, now=1000),
                            issue_token(self.key, replacement, now=1000))

    def test_names_cannot_collide_with_control_collection(self):
        case = QdrantCase(self.run, 'grants', '2' * 32)
        self.assertNotEqual(case.collection, case.registry)
        self.assertNotEqual(case.collection, QdrantCase(self.run, 'other', '2' * 32).collection)

    def test_binding_stays_stable_across_rotation_and_is_signed(self):
        case = QdrantCase(self.run, 'a', '2' * 32, '3' * 32)
        rotated = QdrantCase(self.run, 'a', '4' * 32, '3' * 32)
        unrelated = QdrantCase(self.run, 'a', '2' * 32, '5' * 32)
        self.assertEqual(case.collection, rotated.collection)
        self.assertNotEqual(case.collection, unrelated.collection)
        claims = self.decode(issue_token(self.key, rotated, now=1000))
        self.assertEqual(claims['access'], [{'collection': case.collection, 'access': 'rw'}])
        self.assertIn({'key': 'generation', 'value': rotated.generation}, claims['value_exists']['matches'])

    def test_invalid_identity_or_token_arguments_are_refused(self):
        for run, case, generation in ((self.run, '*', '2' * 32), (self.run, '../a', '2' * 32),
                                      ('wrong', 'a', '2' * 32), (self.run, 'a', 'Z' * 32)):
            with self.subTest(case=case), self.assertRaises(gate.Refused):
                QdrantCase(run, case, generation)
        for key, ttl, now in ((b'x', 60, 1000), (self.key, 0, 1000),
                              (self.key, 3601, 1000), (self.key, 60, True)):
            with self.subTest(ttl=ttl, now=now), self.assertRaises(gate.Refused):
                issue_token(key, self.case, now=now, ttl=ttl)
