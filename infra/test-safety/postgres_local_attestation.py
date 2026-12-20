"""Pin and attest inputs for a local PostgreSQL Case operation."""
from contextlib import ExitStack, contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import re

import gate
import lifecycle
import run_inputs
from postgres_case import Case
from postgres_local_credential import pinned as pinned_credential
from postgres_local_lock import run_lock
from postgres_recovery import require_ready


@contextmanager
def verified_run(run, case_id, manifest_sha256, credential_identity, *, store=None,
                 backend_factory=lifecycle.Docker):
    """Hold the Run lock, V3 snapshots and credential guard until the caller returns."""
    case = Case(run, case_id)
    gate.require(isinstance(manifest_sha256, str) and
                 re.fullmatch(r'[0-9a-f]{64}', manifest_sha256), 'MANIFEST_DIGEST_INVALID')
    gate.require(isinstance(credential_identity, tuple) and len(credential_identity) == 2 and
                 all(type(value) is int and value > 0 for value in credential_identity),
                 'CASE_CREDENTIAL_IDENTITY_INVALID')
    store = store or lifecycle.ManifestStore()
    root = lifecycle.ROOT / '.ws01-secrets' / run / 'cases' / case_id
    password = root / 'password'
    with ExitStack() as stack:
        lifecycle.pin_state_root(stack, store)
        manifest_path = store.path(run)
        stack.enter_context(run_lock(store, run))
        manifest_id = stack.enter_context(run_inputs.guard(manifest_path.absolute()))
        manifest_bytes = manifest_path.read_bytes()
        gate.require(hmac.compare_digest(hashlib.sha256(manifest_bytes).hexdigest(), manifest_sha256),
                     'MANIFEST_DIGEST_CHANGED')
        manifest = store.read(run)
        gate.require('parent_run' not in manifest, 'USE_PARENT_RUN')
        lifecycle.require_reliable_locked_manifest(manifest, run, 'desktop-linux')
        lifecycle.require_manifest(manifest, run, 'desktop-linux', 'RUN_READY')
        gate.require(manifest['version'] == 3 and manifest['service'] == 'postgres',
                     'POSTGRES_RUN_REQUIRED')
        require_ready(store, run)
        backend = backend_factory('desktop-linux', 'postgres', run)
        lifecycle.bind_inputs(stack, store, manifest, backend)
        credential_guard = stack.enter_context(pinned_credential(root, run, case_id))
        info = run_inputs.check_path(password)
        gate.require(credential_guard == credential_identity == (info.st_dev, info.st_ino) and
                     info.st_nlink == 1, 'CASE_CREDENTIAL_IDENTITY_CHANGED')
        def verify():
            gate.require(run_inputs.check_path(manifest_path).st_ino == manifest_id[1] and
                         hmac.compare_digest(hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                                             manifest_sha256), 'MANIFEST_DIGEST_CHANGED')
            run_inputs.state_acl(root, password)
            current = run_inputs.check_path(password)
            with pinned_credential(root, run, case_id) as current_identity:
                gate.require(current_identity == credential_identity, 'CASE_CREDENTIAL_CHANGED')
            gate.require((current.st_dev, current.st_ino) == credential_identity and current.st_nlink == 1,
                         'CASE_CREDENTIAL_CHANGED')
            gate.require(backend.identity() == manifest['identity'], 'DOCKER_IDENTITY_CHANGED')
            current_resources = backend.snapshot()
            lifecycle.require_same_resources(manifest['resources'], current_resources)
            gate.require(current_resources['state'] == 'running' and
                         current_resources['network_phase'] == 'NETWORK_CONNECTED',
                         'POSTGRES_CONTAINER_NOT_RUNNING')
            lifecycle.verify_runtime(manifest, backend, current_resources)
            gate.require(backend.secret_identities() == manifest['secret_identities'],
                         'BOOTSTRAP_IDENTITY_CHANGED')
            require_ready(store, run, backend=backend, container=manifest['resources']['container_id'],
                          manifest_sha256=manifest_sha256)

        verify()
        yield case, password, backend, verify
        verify()
