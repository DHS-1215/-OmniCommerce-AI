"""Windows DPAPI, authenticated local pipe and SCM entry point for WS01."""
import asyncio
from contextlib import ExitStack, closing, contextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import sys
import tempfile
import threading
import time

import pywintypes
import servicemanager
import win32api
import win32con
import win32crypt
import win32file
import win32pipe
import win32security
import win32service
import win32serviceutil

from run_inputs import check_path, guard, pin_parents, state_acl
from secret_broker import Denied, LIMIT, RUN, Registry, check, encoded
from secret_broker_transport import context, request_fields, serve_tls

SERVICE = 'OmniCommerceWS01SecretBroker'
PIPE = r'\\.\pipe\OmniCommerceWS01SecretBroker.v1'
ENTROPY = b'OmniCommerce WS01 Broker Registry v1'
SID = re.compile(r'S-1-[0-9]+(?:-[0-9]+){1,15}')
PIPE_RIGHTS = 0x12019B  # Read/write data and attributes, synchronize and READ_CONTROL.
GRANT_MANAGER = 'S-1-5-21-132827112-4062629672-303359464-1001'
GRANT_RUN = 'ws01st7b2cfa0d90f8480ba130f717'
GRANT_AUTHORIZER_RUN = 'ws01st88de801455df4859a7243b91'
GRANT_REQUEST = {'run': GRANT_RUN, 'sid': GRANT_MANAGER}


def protect(material):
    return win32crypt.CryptProtectData(material, 'WS01 Broker registry key', ENTROPY, None, None, 1)


def unprotect(material):
    return win32crypt.CryptUnprotectData(material, ENTROPY, None, None, 1)[1]


def token_sid(token):
    user = win32security.GetTokenInformation(token, win32security.TokenUser)
    return win32security.ConvertSidToStringSid(user[0] if isinstance(user, tuple) else user)


@contextmanager
def handle(value):
    try:
        yield value
    finally:
        value.Close()


def current_sid():
    with handle(win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)) as token:
        return token_sid(token)


def peer_sid(pipe):
    win32security.ImpersonateNamedPipeClient(pipe)
    try:
        with handle(win32security.OpenThreadToken(win32api.GetCurrentThread(), win32con.TOKEN_QUERY, True)) as token:
            return token_sid(token)
    finally:
        try:
            win32security.RevertToSelf()
        except Exception:
            os._exit(70)  # No further work under a client token.


def poll(call, retry, deadline, stop):
    while not stop.is_set() and time.monotonic() < deadline:
        try:
            result = call()
            if result not in retry:
                return result
        except pywintypes.error as error:
            if error.winerror not in retry:
                raise
        stop.wait(.02)
    raise TimeoutError


def pipe_read(pipe, deadline, stop):
    result, data = poll(lambda: win32file.ReadFile(pipe, LIMIT), (232, 536), deadline, stop)
    check(result == 0 and bool(data))
    return json.loads(data)


def pipe_write(pipe, value):
    data = encoded(value)
    check(len(data) < LIMIT)
    result, written = win32file.WriteFile(pipe, data)
    check(result == 0 and written == len(data))


def pipe_listener(name, owner, clients):
    check(all(SID.fullmatch(sid) for sid in (owner, *clients)))
    # Client rights deliberately exclude FILE_CREATE_PIPE_INSTANCE.
    acl = 'O:' + owner + 'D:P(A;;GA;;;' + owner + ')' + ''.join(
        f'(A;;0x{PIPE_RIGHTS:x};;;{sid})' for sid in sorted(clients - {owner}))
    attrs = pywintypes.SECURITY_ATTRIBUTES()
    attrs.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        acl, win32security.SDDL_REVISION_1)
    return win32pipe.CreateNamedPipe(name, win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,
                                   win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE |
                                   win32pipe.PIPE_NOWAIT | 8, 1, LIMIT, LIMIT, 2000, attrs)


def serve_pipe(pipe, registry, stop, root=None):
    while not stop.is_set():
        try:
            poll(lambda: win32pipe.ConnectNamedPipe(pipe, None), (536,), time.monotonic() + .25, stop)
        except TimeoutError:
            continue
        except pywintypes.error as error:
            if error.winerror != 535:  # Connected between create/disconnect and ConnectNamedPipe.
                raise
        try:
            message = pipe_read(pipe, time.monotonic() + 2, stop)
            actor = peer_sid(pipe)
            operation, body = request_fields(message)
            administration = operation in ('ADD_RUN_GRANT', 'GET_RUN_GRANT_STATUS')
            serial = registry.delivery if administration else registry.transport_delivery(actor, body)
            with serial, ExitStack() as scope:
                if root is not None and operation == 'ADD_RUN_GRANT':
                    if not grant_permitted(registry, actor, body):
                        response = {'status': 'DENIED'}
                    else:
                        try:
                            registry.guard_recovery(scope, GRANT_RUN, 'grant')
                            response = add_run_grant(root, registry, actor, body, stop)
                        except Denied:
                            response = {'status': 'DENIED'}
                elif root is not None and operation == 'GET_RUN_GRANT_STATUS':
                    response = grant_status(root, registry, actor, body)
                else:
                    response = registry.dispatch(actor, operation, body, delivery_scope=scope)
                pipe_write(pipe, response)
            # Client closes once it consumes the reply, otherwise discard after a bound.
            try:
                poll(lambda: win32file.ReadFile(pipe, 1), (232, 536), time.monotonic() + .25, stop)
            except (TimeoutError, pywintypes.error):
                pass
        except Exception:
            pass
        finally:
            win32pipe.DisconnectNamedPipe(pipe)


class PipeTransport:
    def __init__(self, name, expected_owner):
        check(name.startswith(r'\\.\pipe\OmniCommerceWS01SecretBroker') and SID.fullmatch(expected_owner))
        self.name = name
        self.expected_owner = expected_owner

    async def __call__(self, operation, body):
        return await asyncio.to_thread(self.exchange, operation, body)

    def exchange(self, operation, body):
        stop = threading.Event()
        deadline = time.monotonic() + 2
        with handle(poll(lambda: win32file.CreateFile(
                self.name, PIPE_RIGHTS, 0, None, win32con.OPEN_EXISTING,
                0x00100000 | 0x00010000, None), (2, 231), deadline, stop)) as pipe:
            descriptor = win32security.GetSecurityInfo(pipe, win32security.SE_KERNEL_OBJECT,
                                                       win32security.OWNER_SECURITY_INFORMATION)
            owner = win32security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner())
            check(owner == self.expected_owner)
            win32pipe.SetNamedPipeHandleState(pipe, win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_NOWAIT, None, None)
            pipe_write(pipe, dict(operation=operation, body=body))
            return pipe_read(pipe, deadline, stop)


def settings(root, *, validate_acl=True):
    path = root / 'broker.json'
    if validate_acl:
        state_acl(root, path)
    cfg = json.loads(path.read_bytes())
    check(type(cfg) is dict and set(cfg) == {'host', 'port', 'server_name', 'grants'} and
          type(cfg['host']) is str and bool(cfg['host']) and cfg['host'] not in ('0.0.0.0', '::', '*') and
          type(cfg['port']) is int and 1024 <= cfg['port'] <= 65535 and
          type(cfg['server_name']) is str and bool(cfg['server_name']) and type(cfg['grants']) is dict)
    check(not ipaddress.IPv4Address(cfg['host']).is_unspecified)
    check(all(RUN.fullmatch(run) and type(sids) is list and sids and all(
        type(sid) is str and SID.fullmatch(sid) for sid in sids) for run, sids in cfg['grants'].items()))
    return cfg


def grant_acl(path, owner, *, directory=False):
    """Verify the service-owned, single-ACE Registry ACL with the Windows API."""
    info = check_path(path)
    check(stat.S_ISDIR(info.st_mode) if directory else
          stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    descriptor = win32security.GetFileSecurity(
        str(path), win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION)
    sid = win32security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner())
    dacl = descriptor.GetSecurityDescriptorDacl()
    control, _ = descriptor.GetSecurityDescriptorControl()
    check(sid == owner and dacl is not None and dacl.GetAceCount() == 1)
    header, mask, trustee = dacl.GetAce(0)
    ace_type, flags = header
    protected = bool(control & 0x1000)
    check(ace_type == 0 and mask == 0x1F01FF and win32security.ConvertSidToStringSid(trustee) == owner)
    if directory:
        check(protected and flags == 3)
    else:
        check((protected, flags) in ((True, 0), (False, 0), (False, 0x10)))
    check(os.path.samestat(info, check_path(path)))
    return sid, protected, control & 0x150C, flags, mask


def grant_permitted(registry, actor, body):
    return (actor == GRANT_MANAGER and body == GRANT_REQUEST
            and actor in registry.grants.get(GRANT_AUTHORIZER_RUN, ()))


def add_run_grant(root, registry, actor, body, stop):
    if not grant_permitted(registry, actor, body):
        return {'status': 'DENIED'}
    with ExitStack() as stack:
        path = root / 'broker.json'
        pin_parents(stack, path)
        owner = current_sid()
        grant_acl(root, owner, directory=True)
        with guard(path) as original_id:
            acl = grant_acl(path, owner)
            config = settings(root, validate_acl=False)
            original_data = path.read_bytes()
        check({run: frozenset(sids) for run, sids in config['grants'].items()} == registry.grants)
        existing = config['grants'].get(GRANT_RUN)
        if existing is not None:
            if existing != [GRANT_MANAGER]:
                return {'status': 'CONFLICT'}
            return {'status': 'GRANTED', **GRANT_REQUEST}
        config['grants'][GRANT_RUN] = [GRANT_MANAGER]
        data = encoded(config)
        staged = None
        attempted = False
        try:
            with tempfile.NamedTemporaryFile(dir=root, prefix='.grant-', suffix='.tmp', delete=False) as stream:
                staged = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if acl[1]:
                # An explicitly protected live file requires an equally protected replacement.
                flags = win32security.DACL_SECURITY_INFORMATION
                original = win32security.GetFileSecurity(str(path), flags)
                win32security.SetNamedSecurityInfo(str(staged), win32security.SE_FILE_OBJECT,
                    flags - 0x80000000, None, None, original.GetSecurityDescriptorDacl(), None)
            with guard(staged) as staged_id:
                check(grant_acl(staged, owner) == acl and staged.read_bytes() == data)
            with guard(path) as current_id:
                check(current_id == original_id and grant_acl(path, owner) == acl
                      and path.read_bytes() == original_data)
            attempted = True
            os.replace(staged, path)
            with guard(path) as published_id:
                check(published_id == staged_id and grant_acl(path, owner) == acl
                      and path.read_bytes() == data)
            registry.grants[GRANT_RUN] = frozenset({GRANT_MANAGER})
            return {'status': 'GRANTED', **GRANT_REQUEST}
        except Exception:
            if attempted:
                try:
                    with guard(path) as live:
                        check(live == original_id and grant_acl(path, owner) == acl
                              and path.read_bytes() == original_data)
                except Exception:
                    registry.grants.clear()
                    stop.set()
            raise
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


def grant_status(root, registry, actor, body):
    if actor != GRANT_MANAGER or body != GRANT_REQUEST:
        return {'status': 'DENIED'}
    path = root / 'broker.json'
    with guard(path):
        grant_acl(root, current_sid(), directory=True)
        grant_acl(path, current_sid())
        disk_grants = settings(root, validate_acl=False)['grants']
        disk = disk_grants.get(GRANT_RUN)
    with closing(sqlite3.connect(registry.path.as_uri() + '?mode=ro', uri=True)) as db, db:
        db.execute('BEGIN')
        row = db.execute('SELECT owner,state FROM cases WHERE run=? AND case_id=?',
                         (GRANT_RUN, 'a')).fetchone()
        denials = db.execute("""SELECT credential_id IS NOT NULL FROM audit
            WHERE run=? AND case_id=? AND actor=? AND operation='reserve' AND outcome='DENIED'
            ORDER BY id DESC LIMIT 2""", (GRANT_RUN, 'a', actor)).fetchall()
    return {'status': 'OK', 'disk_exact': disk == [actor],
            'memory_exact': registry.grants.get(GRANT_RUN) == frozenset({actor}),
            'disk_present': disk is not None, 'memory_present': GRANT_RUN in registry.grants,
            'authorizer_grant_present': actor in registry.grants.get(GRANT_AUTHORIZER_RUN, ()),
            'authorizer_disk_grant_present': actor in disk_grants.get(GRANT_AUTHORIZER_RUN, ()),
            'case_a_exists': row is not None, 'case_a_same_owner': row is not None and row[0] == actor,
            'case_a_revoked': row is not None and row[1] == 'REVOKED',
            'historical_case_reached': bool(denials[0][0]) if len(denials) == 1 else None}


def file_binding(path):
    info = check_path(path)
    check(info.st_nlink == 1 and info.st_dev and info.st_ino)
    return encoded([str(path), info.st_dev, info.st_ino])


def initialize(root):
    path = root / 'registry.sqlite3'
    proof = root / 'registry.identity'
    check(not os.path.lexists(proof))
    Registry.initialize(path, protect, settings(root)['server_name'])
    state_acl(root, path)
    with proof.open('xb') as stream:
        stream.write(protect(file_binding(path)))
        stream.flush()
        os.fsync(stream.fileno())
    state_acl(root, proof)


@contextmanager
def recovery_access(run, operation=None, case=None, credential=None, container=None):
    """Admit recovery-enrolled Runs under the host lock through wire delivery."""
    import gate
    import lifecycle
    from postgres_local_lock import run_lock
    from postgres_recovery import state_of
    from postgres_coordination import required
    from postgres_recovery_records import Journal

    if not required(run):
        # Non-enrolled Broker Runs cannot enter the recovery state machine.
        yield
        return
    with ExitStack() as stack:
        try:
            stack.enter_context(run_lock(None, run, role='broker'))
            journal = Journal(None, run)
            latest = journal.load()
            gate.require(latest and latest[-1]['phase'] == 'VERIFIED', 'POSTGRES_RUN_RECOVERY_PENDING')
            row = latest[-1]
            authorization = journal.control['handoff']
            if authorization is not None:
                gate.require(operation in ('issue', 'password') and
                             (case, credential, container) ==
                             (authorization['case'], authorization['credential'], authorization['container']),
                             'PG_RECOVERY_HANDOFF_SCOPE_MISMATCH')
            backend = lifecycle.Docker('desktop-linux', 'postgres', run)
            backend.pinned_executable = True
            verify_recovery_boot(backend, run, row, state_of)
        except (gate.Refused, OSError, KeyError, ValueError, TypeError):
            raise Denied() from None
        yield


def verify_recovery_boot(backend, run, row, state_of):
    """Recheck the server-side published identity against read-only Docker data."""
    import gate

    identity = backend.identity()
    target = backend.target_state(row['container'])
    state = state_of(backend, row['container'])
    gate.require(identity.get('context') == 'desktop-linux' and identity.get('engine') == row['engine'] and
                 target.get('id') == row['container'] and target.get('project') == run and
                 target.get('service') == 'postgres' and state['Status'] == 'running' and
                 state['StartedAt'] == row['verified_started_at'] and
                 (state.get('Health') or {}).get('Status') == 'healthy', 'PG_RECOVERY_BROKER_BINDING_CHANGED')


@contextmanager
def bound_registry(root, grants):
    path = root / 'registry.sqlite3'
    proof = root / 'registry.identity'
    with ExitStack() as stack:
        pin_parents(stack, path)
        for item in (path, proof, *(root / ('registry.sqlite3' + suffix)
                                   for suffix in ('-wal', '-shm', '-journal'))):
            if item in (path, proof) or os.path.lexists(item):
                state_acl(root, item)
        stack.enter_context(guard(proof))
        binding = file_binding(path)
        # Permit SQLite reads and writes while preventing rename/delete.
        stack.enter_context(handle(win32file.CreateFile(str(path), 0x80, 3, None,
                                                         win32con.OPEN_EXISTING, 0x00200000, None)))
        check(file_binding(path) == binding == unprotect(proof.read_bytes()))
        yield Registry(path, unprotect, grants, recovery_access=recovery_access)


def serve(root, stop, ready=lambda: None, pipe_name=PIPE):
    cfg = settings(root)
    with bound_registry(root, cfg['grants']) as registry:
        serve_bound(cfg, registry, stop, ready, pipe_name, root)


def serve_bound(cfg, registry, stop, ready, pipe_name, root=None):
    owner = current_sid()
    clients = set().union(*registry.grants.values(), {GRANT_MANAGER})
    tls = context(registry.tls, server=True)
    with handle(pipe_listener(pipe_name, owner, clients)) as pipe, socket.create_server((cfg['host'], cfg['port'])) as listener:
        def tls_worker():
            try:
                serve_tls(listener, registry, stop, tls)
            finally:
                stop.set()

        worker = threading.Thread(target=tls_worker, daemon=True)
        worker.start()
        try:
            ready()
            serve_pipe(pipe, registry, stop, root)
        finally:
            stop.set()
            worker.join(4)


def service_root():
    expected_sid, _, _ = win32security.LookupAccountName(None, 'NT SERVICE\\' + SERVICE)
    check(current_sid() == win32security.ConvertSidToStringSid(expected_sid))
    return Path(r'C:\ProgramData\OmniCommerceAI\WS01\SecretBroker')


class BrokerService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE
    _svc_display_name_ = 'OmniCommerce WS01 Secret Broker'

    def __init__(self, args):
        super().__init__(args)
        self.stop = threading.Event()
        self.start_args = tuple(args[1:])

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.stop.set()

    def SvcRun(self):
        self.ReportServiceStatus(win32service.SERVICE_START_PENDING)
        try:
            root = service_root()
            check(self.start_args in ((), ('initialize',)))
            if self.start_args:
                initialize(root)
            serve(root, self.stop, lambda: self.ReportServiceStatus(win32service.SERVICE_RUNNING))
        except Exception:
            servicemanager.LogErrorMsg('WS01 Broker stopped because startup or transport validation failed')
            self.ReportServiceStatus(win32service.SERVICE_STOPPED, win32ExitCode=1066, svcExitCode=1)
            return
        self.ReportServiceStatus(win32service.SERVICE_STOPPED)


if __name__ == '__main__':
    # SCM registration is separate. This entry point never installs a service.
    if sys.argv[1:] == ['initialize']:
        try:
            root = service_root()
            initialize(root)
        except Exception:
            raise SystemExit('WS01 Broker initialization refused') from None
    elif not sys.argv[1:]:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(BrokerService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        raise SystemExit('Unsupported invocation')
