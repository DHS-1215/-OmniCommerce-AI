"""Create and pin one random, locally protected Case credential."""
from contextlib import ExitStack, contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys

import gate
import run_inputs
from postgres_case import Case


def tag(key, case, content):
    prefix = ('ws01-local-credential-v1\0' + case.run + '\0' + case.case_id + '\0').encode('ascii')
    return hmac.digest(key, prefix + content, 'sha256').hex()


def create(root, run, case_id):
    case = Case(run, case_id)
    root = Path(root).absolute()
    with ExitStack() as stack:
        run_inputs.pin_parents(stack, root)
        run_inputs.state_acl(root.parent)
        gate.require(not os.path.lexists(root), 'CASE_CREDENTIAL_ALREADY_EXISTS')
        run_inputs.state_acl(root, create=True)
        return create_files(root, case)


def create_files(root, case):
    run, case_id = case.run, case.case_id
    password = root / 'password'
    key_path = root / 'binding.key'
    receipt_path = root / 'binding.json'
    # An interrupted creation is retained and never silently regenerated.
    values = ((password, secrets.token_urlsafe(48).encode('ascii')),
              (key_path, secrets.token_bytes(32)))
    for path, value in values:
        with path.open('xb') as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        run_inputs.state_acl(root, path)
    password_info = password.stat()
    key_info = key_path.stat()
    receipt = {'version': 1, 'run': run, 'case': case_id,
               'password_id': [password_info.st_dev, password_info.st_ino],
               'key_id': [key_info.st_dev, key_info.st_ino],
               'mac': tag(values[1][1], case, values[0][1])}
    with receipt_path.open('x', encoding='ascii', newline='\n') as stream:
        json.dump(receipt, stream, sort_keys=True, separators=(',', ':'))
        stream.flush()
        os.fsync(stream.fileno())
    run_inputs.state_acl(root, receipt_path)
    with pinned(root, run, case_id) as identity:
        return identity


@contextmanager
def pinned(root, run, case_id):
    case = Case(run, case_id)
    root = Path(root).absolute()
    password, key_path, receipt_path = (root / name for name in ('password', 'binding.key', 'binding.json'))
    with ExitStack() as stack:
        run_inputs.pin_parents(stack, password)
        for path in (password, key_path, receipt_path):
            run_inputs.state_acl(root, path)
        ids = [stack.enter_context(run_inputs.guard(path)) for path in (password, key_path, receipt_path)]
        try:
            receipt = json.loads(receipt_path.read_bytes())
        except (ValueError, OSError):
            raise gate.Refused('CASE_CREDENTIAL_BINDING_INVALID') from None
        gate.require(type(receipt) is dict and set(receipt) ==
                     {'version', 'run', 'case', 'password_id', 'key_id', 'mac'} and
                     type(receipt['version']) is int and receipt['version'] == 1 and
                     receipt['run'] == run and receipt['case'] == case_id and
                     receipt['password_id'] == list(ids[0]) and receipt['key_id'] == list(ids[1]) and
                     isinstance(receipt['mac'], str) and len(receipt['mac']) == 64,
                     'CASE_CREDENTIAL_BINDING_INVALID')
        key = key_path.read_bytes()
        content = password.read_bytes()
        gate.require(len(key) == 32 and re.fullmatch(rb'[A-Za-z0-9_-]{64}', content) and
                     hmac.compare_digest(tag(key, case, content), receipt['mac']),
                     'CASE_CREDENTIAL_CHANGED')
        yield ids[0]


def main():
    try:
        gate.require(len(sys.argv) == 3, 'CASE_ARGUMENT_INVALID')
        case = Case(sys.argv[1], sys.argv[2])
        import lifecycle
        manifest = lifecycle.ManifestStore().read(case.run)
        gate.require('parent_run' not in manifest, 'USE_PARENT_RUN')
        root = gate.ROOT / '.ws01-secrets' / case.run / 'cases' / case.case_id
        volume, file_id = create(root, case.run, case.case_id)
        print(json.dumps({'run': case.run, 'case': case.case_id, 'volume': volume, 'file_id': file_id}))
        return 0
    except Exception:
        print('CASE_CREDENTIAL_CREATE_REFUSED', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
