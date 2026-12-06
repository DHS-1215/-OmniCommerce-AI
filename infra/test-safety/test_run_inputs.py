"""V3 exercises the public lifecycle with FakeDocker and disposable inputs."""
from contextlib import ExitStack
import multiprocessing
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lifecycle import (FakeDocker, RUN, gate, life, normalized_redis_config, concurrent_create_worker, concurrent_start_worker)

inputs = life.run_inputs
CTX = 'test-context'


def race(action, args):
    with patch.object(life, 'ROOT', Path(args[1]).parent), patch.object(inputs, 'acl'):
        action(*args)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root = root
        self.compose = root / 'docker-compose.test.yml'
        self.template = root / 'docker-compose.test.env.example'
        self.compose.write_bytes(life.COMPOSE.read_bytes())
        self.template.write_bytes(life.ENV_FILE.read_bytes())
        for key, value in [('ROOT', root), ('COMPOSE', self.compose), ('ENV_FILE', self.template)]:
            stack.enter_context(patch.object(life, key, value))
        stack.enter_context(patch.object(gate, 'same_path', return_value=True))
        self.acl = stack.enter_context(patch.object(inputs, 'acl'))
        stack.enter_context(patch.dict(os.environ, {'WS01_TEST_RUN_ID': 'ignored', 'DOCKER_HOST': 'ignored'}))
        self.store = life.ManifestStore(root / '.ws01-runs')
        self.store.root.mkdir()
        self.state_acl = stack.enter_context(patch.object(inputs, 'state_acl'))
        self.fake = FakeDocker(CTX, 'postgres', RUN)
        self.factory = lambda *args: self.fake
        self.paths = inputs.Inputs(self.store, root, RUN, 'postgres').paths

    def prepare(self):
        return life.prepare('postgres', CTX, self.factory, self.store, RUN)

    def create(self):
        return life.create_only(RUN, CTX, self.factory, self.store)

    def start(self):
        return life.start_run(RUN, CTX, authorized=True, backend_factory=self.factory, store=self.store)

    def refused(self):
        old = self.store.read(RUN)
        with self.assertRaises(life.ConfigDrift):
            self.create()
        self.assertEqual(old, self.store.read(RUN))
        self.assertNotIn('create', self.fake.events)

    def test_v3_lifecycle_independent_of_shared_files_and_host_overrides(self):
        m = self.prepare()
        self.assertEqual(m['version'], 3)
        self.assertEqual(m['inputs']['project_directory'], str(self.root))
        self.assertEqual(m['inputs']['compose']['sha256'], life.digest(self.compose))
        self.assertEqual(m['inputs']['environment']['sha256'], life.digest(self.template))
        self.compose.write_text('changed')
        self.template.unlink()
        os.environ['COMPOSE_FILE'] = 'ignored'
        os.environ['WS01_TEST_RUN_ID'] = 'changed'
        self.assertEqual(self.create()['state'], 'CREATED_VERIFIED')
        self.assertEqual(self.start()['state'], 'RUN_READY')
        self.assertEqual(self.fake.env['WS01_TEST_RUN_ID'], RUN)
        self.assertFalse({'DOCKER_HOST', 'COMPOSE_FILE'} & self.fake.env.keys())

    def test_real_argument_builder_binds_both_commands_and_relative_root(self):
        m = self.prepare()
        docker = life.Docker(CTX, 'postgres', RUN)
        with ExitStack() as stack, patch.object(life.subprocess, 'run') as call:
            call.return_value.returncode = 0
            call.return_value.stdout = '{}'
            life.bind_inputs(stack, self.store, m, docker)
            docker.config()
            docker.create()
            self.assertEqual(call.call_count, 2)
            for invocation in call.call_args_list:
                args = invocation.args[0]
                for flag, expected in [('--context', CTX), ('-p', RUN), ('-f', str(self.paths[0])),
                                       ('--env-file', str(self.paths[1])), ('--project-directory', str(self.root))]:
                    self.assertEqual(args[args.index(flag)+1], expected)
                self.assertEqual(invocation.kwargs['cwd'], self.root)
                self.assertNotIn('DOCKER_HOST', invocation.kwargs['env'])
            docker.inputs.paths = (self.compose, self.template)
            with self.assertRaises(life.ConfigDrift):
                docker.create()
            self.assertEqual(call.call_count, 2)

    def test_v3_process_contention(self):
        self.prepare()
        ctx = multiprocessing.get_context('spawn')
        for action, final in [(concurrent_create_worker, 'CREATED_VERIFIED'), (concurrent_start_worker, 'RUN_READY')]:
            counts = [ctx.Value('i', 0) for _ in range(4)]
            acquired, starts, stops, creates = counts
            results, transitions = ctx.Queue(), ctx.Queue()
            args = [str(self.store.root), str(self.compose), str(self.template), ctx.Barrier(2),
                    ctx.Event(), ctx.Event(), acquired, starts, stops]
            if action is concurrent_create_worker:
                args.append(creates)
            args.extend([results, transitions])
            workers = [ctx.Process(target=race, args=(action, args)) for _ in range(2)]
            try:
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join(25)
                    self.assertEqual(worker.exitcode, 0)
                self.assertCountEqual([results.get(timeout=3) for _ in range(3)],
                                      [('first_refused', 'RUN_LOCKED_OR_INTERRUPTED'),
                                       ('success', final), ('retry_refused', 'RUN_STATE_INVALID')])
                self.assertEqual([c.value for c in counts], [1, int(final == 'RUN_READY'), 0,
                                                            int(final == 'CREATED_VERIFIED')])
                self.assertEqual(self.store.read(RUN)['state'], final)
            finally:
                for worker in workers:
                    if worker.is_alive():
                        worker.terminate()
                        worker.join(5)
                results.close()
                transitions.close()

    def test_redis_v3(self):
        fake = FakeDocker(CTX, 'redis', RUN)
        fake.config_override = normalized_redis_config(RUN)
        factory = lambda *args: fake
        self.assertEqual(life.prepare('redis', CTX, factory, self.store, RUN)['version'], 3)
        self.assertEqual(life.create_only(RUN, CTX, factory, self.store)['state'], 'CREATED_VERIFIED')
        self.assertEqual(life.start_run(RUN, CTX, authorized=True, backend_factory=factory,
                                       store=self.store)['state'], 'RUN_READY')

    def test_downgrade_with_snapshot_refused(self):
        m = self.prepare()
        m['version'] = 2
        self.store.write(m)
        self.refused()

    def assert_idle(self, state):
        self.assertEqual(self.store.read(RUN)['state'], state)
        self.assertFalse((self.store.root / (RUN + '.lock')).exists())
        self.assertEqual(self.fake.stopped_ids, [])

    def test_handle_disagrees_with_path(self):
        self.prepare()
        original = inputs.handle_identity
        def mismatch(api, handle):
            volume, index = original(api, handle)
            return volume, index + 1
        # Only inject the mismatch on the snapshot, after state-root locking.
        target = self.paths[0].stat().st_ino
        def selective(api, handle):
            identity = original(api, handle)
            return mismatch(api, handle) if identity[1] == target else identity
        with patch.object(inputs, 'handle_identity', side_effect=selective):
            self.refused()
        self.assert_idle('PREPARED')

    def test_older_v3_without_evidence_is_preserved(self):
        m = self.prepare()
        del m['inputs']['execution_environment']
        self.store.write(m)
        before = self.store.path(RUN).read_bytes()
        with self.assertRaisesRegex(life.ConfigDrift, 'EXECUTION_ENVIRONMENT_UNRECORDED'):
            self.create()
        self.assertEqual(self.store.path(RUN).read_bytes(), before)
        self.assertNotIn('create', self.fake.events)
        self.assert_idle('PREPARED')

    def test_environment_changes_across_create_and_start(self):
        m = self.prepare()
        env = inputs.windows_environment()
        env['TEMP'] += '-changed'
        with patch.object(inputs, 'windows_environment', return_value=env):
            self.refused()
        self.assertEqual(self.store.read(RUN), m)
        self.create()
        with patch.object(inputs, 'windows_environment', return_value=env):
            with self.assertRaisesRegex(life.ConfigDrift, 'EXECUTION_ENVIRONMENT_CHANGED'):
                self.start()
        self.assertNotIn('start', self.fake.events)
        self.assert_idle('CREATED_VERIFIED')

    def test_digest_excludes_all_secret_variables(self):
        m = self.prepare()
        env = dict(self.fake.env)
        expected = m['inputs']['execution_environment']
        for key in ('WS01_TEST_MINIO_ROOT_USER', 'WS01_TEST_MINIO_ROOT_PASSWORD',
                    'WS01_TEST_QDRANT_API_KEY', 'UNAPPROVED'):
            env[key] = 'fixture-only'
        self.assertEqual(inputs.environment_identity(env), expected)
        self.assertNotIn('fixture-only', self.store.path(RUN).read_text())
        self.assert_idle('PREPARED')

    def test_local_plan_refusal_preserves_both_states(self):
        self.prepare()
        for action, state in [(self.create, 'PREPARED'), (self.start, 'CREATED_VERIFIED')]:
            before = self.store.read(RUN)
            self.fake.events.clear()
            with patch.object(self.fake, 'mutation', side_effect=gate.Refused('LOCAL_INVALID')):
                with self.assertRaises(life.ConfigDrift):
                    action()
            self.assertEqual(self.store.read(RUN), before)
            self.assertFalse({'create', 'start', 'stop'} & set(self.fake.events))
            self.assert_idle(state)
            if state == 'PREPARED':
                self.create()

    def reject_after_intent(self, action, phase):
        def reject(mark):
            raise OSError('before submission')
        self.fake.events.clear()
        with patch.object(self.fake, 'mutation', return_value=reject):
            with self.assertRaises(OSError):
                action()
        self.assert_idle('FAILED_UNKNOWN')
        self.assertEqual(self.store.read(RUN)['diagnostics'][-1]['phase'], phase)
        self.assertFalse({'create', 'start', 'stop', 'target_state'} & set(self.fake.events))

    def test_create_intent_without_submission(self):
        self.prepare()
        self.reject_after_intent(self.create, 'CREATE_NOT_SUBMITTED')

    def test_start_intent_without_submission(self):
        self.prepare()
        self.create()
        self.reject_after_intent(self.start, 'START_NOT_SUBMITTED')

    def test_submission_failure_contains_registered_id(self):
        self.prepare()
        m = self.create()
        self.fake.start_failure = 'after'
        with self.assertRaises(gate.Refused):
            self.start()
        self.assertEqual(self.fake.events.count('start'), 1)
        self.assertEqual(self.fake.events.count('target_state'), 2)
        self.assertEqual(self.fake.stopped_ids, [m['resources']['container_id']])
        self.assertEqual(self.store.read(RUN)['state'], 'FAILED_STOPPED')
        self.assertFalse((self.store.root / (RUN + '.lock')).exists())

    def after_replace(self, action, state):
        original = os.replace
        saved = []
        def interrupt(source, target):
            original(source, target)
            if self.store.read(RUN)['state'] == state:
                saved.append(self.store.path(RUN).read_bytes())
                raise KeyboardInterrupt()
        with patch.object(os, 'replace', side_effect=interrupt):
            with self.assertRaisesRegex(gate.Refused, 'SUCCESS_PERSISTED_' + state):
                action()
        self.assertEqual(saved, [self.store.path(RUN).read_bytes()])
        self.assert_idle(state)
        self.assertEqual(self.fake.events.count('create'), 1)
        self.assertEqual(self.fake.events.count('start'), int(state == 'RUN_READY'))

    def test_interrupted_created_verified_replace(self):
        self.prepare()
        self.after_replace(self.create, 'CREATED_VERIFIED')

    def test_interrupted_run_ready_replace(self):
        self.prepare()
        self.create()
        self.after_replace(self.start, 'RUN_READY')

    def test_unreadable_final_write_retains_lock_and_evidence(self):
        self.prepare()
        original = self.store.write
        def interrupt(data):
            original(data)
            if data['state'] == 'CREATED_VERIFIED':
                self.store.read = lambda run: self.fail_read()
                raise OSError('ambiguous write')
        with patch.object(self.store, 'write', side_effect=interrupt):
            with self.assertRaises(OSError):
                self.create()
        self.assertTrue((self.store.root / (RUN + '.lock')).exists())
        self.assertEqual(life.ManifestStore(self.store.root).read(RUN)['state'], 'CREATED_VERIFIED')
        self.assertEqual(self.fake.events.count('create'), 1)
        self.assertEqual(self.fake.stopped_ids, [])

    @staticmethod
    def fail_read():
        raise OSError('unavailable')

    def test_real_backend_marks_only_at_mocked_submission(self):
        m = self.prepare()
        docker = life.Docker(CTX, 'postgres', RUN)
        events = []
        with ExitStack() as stack, patch.object(life.subprocess, 'run') as call:
            life.bind_inputs(stack, self.store, m, docker)
            def fail(*args, **kwargs):
                events.append('submit')
                raise OSError('unknown outcome')
            call.side_effect = fail
            for cid in (None, 'a' * 64):
                dispatch = docker.mutation(cid)
                with patch.object(docker, 'verify_inputs', side_effect=life.ConfigDrift('LOCAL_INVALID')):
                    with self.assertRaises(life.ConfigDrift):
                        dispatch(lambda: events.append('attempt'))
                self.assertEqual(events, [])
                with self.assertRaises(life.DockerFailure):
                    dispatch(lambda: events.append('attempt'))
                self.assertEqual(events, ['attempt', 'submit'])
                events.clear()
            self.assertEqual(call.call_count, 2)
        self.assert_idle('PREPARED')

    def test_run_ready_lock_release_failure_preserves_success(self):
        self.prepare()
        self.create()
        lock = self.store.root / (RUN + '.lock')
        original = Path.unlink
        def fail(path, **kwargs):
            if path == lock:
                raise PermissionError('fixture')
            return original(path, **kwargs)
        with patch.object(Path, 'unlink', fail):
            with self.assertRaisesRegex(gate.Refused, 'RUN_LOCK_RELEASE_FAILED'):
                self.start()
        self.assertTrue(lock.exists())
        self.assertEqual(self.store.read(RUN)['state'], 'RUN_READY')
        self.assertEqual(self.fake.events.count('start'), 1)
        self.assertEqual(self.fake.stopped_ids, [])

    def test_exclusive_directory(self):
        self.paths[0].parent.mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            self.prepare()

    def test_in_place_change(self):
        self.prepare()
        self.paths[0].write_text('changed')
        self.refused()

    def test_equal_bytes_replacement(self):
        self.prepare()
        p = self.paths[1]
        q = p.with_suffix('.new')
        q.write_bytes(p.read_bytes())
        q.replace(p)
        self.refused()

    def test_missing(self):
        self.prepare()
        self.paths[1].unlink()
        self.refused()

    def test_manifest_hash_path_policy_and_directory(self):
        m = self.prepare()
        import copy
        for key, value in [('project_directory', 'other'), ('environment_policy', 99),
                           ('controlled_names', []), ('compose', dict(m['inputs']['compose'], path='../other')),
                           ('environment', dict(m['inputs']['environment'], sha256='0'*64))]:
            with self.subTest(key=key):
                changed = copy.deepcopy(m)
                changed['inputs'][key] = value
                self.store.write(changed)
                self.refused()

    def test_acl_relaxed(self):
        self.prepare()
        self.acl.side_effect = gate.Refused('SNAPSHOT_ACL_INVALID')
        self.refused()

    def test_link_and_reparse(self):
        self.prepare()
        from types import SimpleNamespace
        for mode, flags in [(stat.S_IFLNK, 0), (stat.S_IFREG, stat.FILE_ATTRIBUTE_REPARSE_POINT)]:
            with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=mode, st_file_attributes=flags)):
                with self.assertRaisesRegex(gate.Refused, 'SNAPSHOT_LINK_INVALID'):
                    inputs.check_path(self.paths[0])

    def test_windows_guard_blocks_transient_write_and_rename_during_create(self):
        self.prepare()
        def attempt():
            for p in self.paths:
                original = p.read_bytes()
                with self.assertRaises(PermissionError):
                    p.write_bytes(b'changed')
                with self.assertRaises(PermissionError):
                    p.rename(p.with_suffix('.other'))
                self.assertEqual(p.read_bytes(), original)
        self.fake.create = attempt
        self.assertEqual(self.create()['state'], 'CREATED_VERIFIED')

    def test_replace_before_create_and_restore_during_config_blocked(self):
        self.prepare()
        original_config = self.fake.config
        path = self.paths[0]
        replacement = self.root / 'replacement'
        original = path.read_bytes()
        replacement.write_bytes(original)
        attempts = []

        def config(**kwargs):
            with self.assertRaises(PermissionError):
                with path.open('r+b') as stream:
                    stream.write(b'x')
                    stream.seek(0)
                    stream.write(original)
            attempts.append('write')
            return original_config(**kwargs)

        def create():
            with self.assertRaises(PermissionError):
                replacement.replace(path)
            attempts.append('replace')

        self.fake.config = config
        self.fake.create = create
        self.assertEqual(self.create()['state'], 'CREATED_VERIFIED')
        self.assertIn('write', attempts)
        self.assertIn('replace', attempts)
        self.assertEqual(path.read_bytes(), original)

    def test_inline_secret_rejected_before_snapshot(self):
        self.compose.write_text('services: {minio: {environment: {MINIO_ROOT_PASSWORD: fixture}}}')
        with self.assertRaisesRegex(gate.Refused, 'SNAPSHOT_SECRET_REFERENCE_INVALID'):
            self.prepare()
        self.assertFalse(self.paths[0].exists())

    def test_create_drift_after_side_effect(self):
        self.prepare()
        self.fake.create = lambda: setattr(self.acl, 'side_effect', gate.Refused('SNAPSHOT_ACL_INVALID'))
        with self.assertRaises(life.ConfigDrift):
            self.create()
        self.assertEqual(self.store.read(RUN)['state'], 'FAILED_UNKNOWN')

    def test_pre_start_damage_preserves_state(self):
        self.prepare()
        self.create()
        self.paths[1].write_text('# changed')
        with self.assertRaises(life.ConfigDrift):
            self.start()
        self.assertNotIn('start', self.fake.events)
        self.assertEqual(self.store.read(RUN)['state'], 'CREATED_VERIFIED')

    def test_post_start_drift_contains_exact_id(self):
        self.prepare()
        self.create()
        start = self.fake.start
        def drift(cid):
            start(cid)
            self.acl.side_effect = gate.Refused('SNAPSHOT_ACL_INVALID')
        self.fake.start = drift
        with self.assertRaises(life.ConfigDrift):
            self.start()
        self.assertEqual(self.fake.stopped_ids, [self.fake.snapshot_id])
        self.assertEqual(self.store.read(RUN)['state'], 'FAILED_STOPPED')

    def test_unknown_decoded_interpolation_and_indirect_inputs(self):
        for data in (b'services: {x: {env_file: other}}', b'include: [other]',
                     br'services: {x: {command: "\u0024HOME"}}'):
            self.compose.write_bytes(data)
            with self.assertRaises(gate.Refused):
                self.prepare()
        self.assertEqual(self.fake.events, [])

    def test_reject_populated_environment_before_copy(self):
        self.template.write_text('WS01_TEST_MINIO_ROOT_USER=fixture')
        with self.assertRaisesRegex(gate.Refused, 'ENV_TEMPLATE_INVALID'):
            self.prepare()
        self.assertFalse(self.paths[1].exists())

    def test_no_unsupported_secret_service(self):
        with self.assertRaisesRegex(gate.Refused, 'V3_SECRET_INJECTION_UNAVAILABLE'):
            life.prepare('minio', CTX, self.factory, self.store, RUN)
        self.assertEqual(self.fake.events, [])


class WindowsPermissionsTests(unittest.TestCase):
    def test_unprotected_existing_state_root_rejected_without_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / 'unprotected'
            root.mkdir()
            store = life.ManifestStore(root)
            with self.assertRaisesRegex(gate.Refused, 'STATE_ACL_INVALID'):
                store.write({'run': RUN, 'project': RUN}, new=True)
            with self.assertRaisesRegex(gate.Refused, 'STATE_ACL_INVALID'):
                store.claim(RUN)
            self.assertEqual(list(root.iterdir()), [])

    def test_lock_permissions_checked_after_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / 'runs'
            inputs.state_acl(root, create=True)
            store = life.ManifestStore(root)
            lock = store.claim(RUN)
            inputs.state_acl(root, lock)
            # A snapshot read-only DACL does not satisfy the state writer contract.
            inputs.acl(lock, install=True)
            with self.assertRaisesRegex(gate.Refused, 'STATE_ACL_INVALID'):
                inputs.state_acl(root, lock)
            self.assertTrue(lock.exists())

    def test_real_acl_prepare_and_reopen_with_fake_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = life.ManifestStore(root / 'runs')
            directory = store.root / RUN
            try:
                with patch.object(gate, 'same_path', return_value=True):
                    fake = FakeDocker(CTX, 'postgres', RUN)
                    factory = lambda *args: fake
                    life.prepare('postgres', CTX, factory, store, RUN)
                    self.assertEqual(life.create_only(RUN, CTX, factory, store)['state'], 'CREATED_VERIFIED')
                    self.assertEqual(life.start_run(RUN, CTX, authorized=True, backend_factory=factory,
                                                   store=store)['state'], 'RUN_READY')
            finally:
                if directory.exists():
                    inputs.acl(directory, install=True, building=True)

    def test_real_acl_and_sharing_on_disposable_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'fixture'
            directory.mkdir()
            with inputs.guard(directory, True):
                inputs.acl(directory, install=True, building=True)
                try:
                    path = directory / 'sample'
                    path.write_text('fixture')
                    inputs.acl(path, install=True)
                    inputs.acl(directory, install=True)
                    with inputs.guard(path):
                        inputs.acl(path)
                        inputs.acl(directory)
                    with self.assertRaises(PermissionError):
                        path.write_text('changed')
                    with self.assertRaises(PermissionError):
                        (directory / 'extra').touch()
                finally:
                    inputs.acl(directory, install=True, building=True)
                with self.assertRaisesRegex(gate.Refused, 'SNAPSHOT_ACL_INVALID'):
                    inputs.acl(directory)


if __name__ == '__main__':
    unittest.main()
