import unittest

import gate
from redis_case_lifecycle import RedisCases


class FakeRedis:
    def __init__(self):
        self.commands = []
        self.keys = set()

    def execute_command(self, *args):
        self.commands.append(args)

    def scan_iter(self, match, count):
        return iter(sorted(k for k in self.keys if k.startswith(match[:-1])))

    def delete(self, *keys):
        self.keys.difference_update(keys)


class RedisCaseLifecycleTests(unittest.TestCase):
    def test_rotation_and_scoped_cleanup_are_repeatable(self):
        run = 'ws01st' + '1' * 24
        redis = FakeRedis()
        cases = RedisCases(run, redis, lambda client, actual: self.assertEqual(actual, run))
        a = cases.configure('a', 'A' * 43)
        b = cases.configure('b', 'B' * 43)
        self.assertIn(('CLIENT', 'KILL', 'USER', a.username), redis.commands)
        redis.keys = {a.prefix + str(i) for i in range(300)} | {b.prefix + 'keep'}
        cases.cleanup('a')
        cases.cleanup('a')
        self.assertEqual(redis.keys, {b.prefix + 'keep'})
        self.assertIn(('ACL', 'DELUSER', a.username), redis.commands)

    def test_attestation_and_invalid_password_fail_closed(self):
        redis = FakeRedis()
        def reject(client, run):
            raise gate.Refused('MISMATCH')
        cases = RedisCases('ws01st' + '1' * 24, redis, reject)
        with self.assertRaises(gate.Refused):
            cases.configure('a', 'A' * 43)
        self.assertEqual(redis.commands, [])
        cases = RedisCases('ws01st' + '1' * 24, redis, lambda *_: None)
        with self.assertRaises(gate.Refused):
            cases.configure('a', 'short')
        self.assertEqual(redis.commands, [])
