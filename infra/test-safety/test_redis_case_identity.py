import unittest

import gate
from redis_case_identity import RedisCase


class RedisCaseIdentityTests(unittest.TestCase):
    def setUp(self):
        self.run = 'ws01st' + '1' * 24
        self.case = RedisCase(self.run, 'a')

    def test_scope_is_bound_to_exact_run_and_case(self):
        self.assertNotEqual(self.case.username, RedisCase(self.run, 'b').username)
        self.assertNotEqual(self.case.username, RedisCase('ws01st' + '2' * 24, 'a').username)
        self.assertEqual(self.case.prefix, 'ws01:' + self.run + ':a:')
        line = self.case.acl_line('a' * 64)
        self.assertIn('~' + self.case.prefix + '*', line)
        self.assertIn('&' + self.case.prefix + '*', line)
        self.assertIn('-@all', line)
        self.assertNotIn('+@all', line)
        self.assertNotIn('allkeys', line)
        self.assertNotIn('allchannels', line)

    def test_globs_in_identity_and_invalid_hash_are_rejected(self):
        for name in ('*', 'a*', 'a?', '../a', 'a:b', ''):
            with self.subTest(name=name), self.assertRaises(gate.Refused):
                RedisCase(self.run, name)
        with self.assertRaises(gate.Refused):
            RedisCase('wrong', 'a')
        for digest in ('', 'A' * 64, 'a' * 63, 'a' * 64 + ' +@all'):
            with self.subTest(digest=digest), self.assertRaises(gate.Refused):
                self.case.acl_line(digest)
