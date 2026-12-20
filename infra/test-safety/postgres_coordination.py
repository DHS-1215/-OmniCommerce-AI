"""Pinned per-Run NTFS coordination for Host and Broker. No implicit enrollment."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import ctypes
import os
from pathlib import Path
import secrets
import stat

import pywintypes
import win32api
import win32con
import win32file
import win32security as security

import gate
import run_inputs
from run_inputs import guard


@dataclass(frozen=True)
class Binding:
    root: Path
    root_id: tuple
    lock_id: tuple
    host_sid: str
    broker_sid: str


# Both deployed programs must use the same reviewed, fixed bindings. Nothing
# in this change provisions or authorizes an operational coordination root.
COORDINATION = {}
_FULL = 0x1F01FF
_READ = 0x120089
_TRAVERSE = 0x1200A9


def current_sid():
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        return security.ConvertSidToStringSid(security.GetTokenInformation(token, security.TokenUser)[0])
    finally:
        token.Close()


def permissions(binding, directory):
    return {binding.host_sid: _FULL, binding.broker_sid: _TRAVERSE if directory else _READ}


def verify_acl(path, binding, directory=False):
    info = run_inputs.check_path(path)
    gate.require((stat.S_ISDIR(info.st_mode) if directory else
                  stat.S_ISREG(info.st_mode) and info.st_nlink == 1), 'PG_COORDINATION_PATH_INVALID')
    descriptor = security.GetFileSecurity(str(path), 5)
    dacl = descriptor.GetSecurityDescriptorDacl()
    expected = permissions(binding, directory)
    gate.require(binding.host_sid != binding.broker_sid and
                 security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner()) == binding.host_sid and
                 bool(descriptor.GetSecurityDescriptorControl()[0] & 0x1000) and
                 dacl is not None and dacl.GetAceCount() == len(expected), 'PG_COORDINATION_ACL_INVALID')
    actual = {}
    for i in range(dacl.GetAceCount()):
        (kind, flags), mask, sid = dacl.GetAce(i)
        gate.require((kind, flags) == (0, 0), 'PG_COORDINATION_ACL_INVALID')
        actual[security.ConvertSidToStringSid(sid)] = mask
    gate.require(actual == expected, 'PG_COORDINATION_ACL_INVALID')
    return info


def protect(path, binding, directory=False):
    """Protect only a freshly provisioned directory/file owned by the Host."""
    gate.require(current_sid() == binding.host_sid, 'PG_COORDINATION_HOST_REQUIRED')
    acl = security.ACL()
    for sid, mask in permissions(binding, directory).items():
        acl.AddAccessAllowedAce(security.ACL_REVISION, mask, security.ConvertStringSidToSid(sid))
    security.SetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT,
                                  security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                  None, None, acl, None)
    verify_acl(path, binding, directory)


def approved(run):
    binding = COORDINATION.get(run)
    gate.require(binding is not None and binding.root.is_absolute(), 'PG_COORDINATION_NOT_APPROVED')
    gate.require(sum(item.root_id == binding.root_id or item.lock_id == binding.lock_id
                     for item in COORDINATION.values()) == 1, 'PG_COORDINATION_DUPLICATE_IDENTITY')
    return binding


def required(run):
    from postgres_recovery_records import managed

    return run in COORDINATION or managed(run)


@contextmanager
def lock(binding, *, role):
    """Exclusive byte lock on an existing, empty, identity-pinned NTFS file."""
    gate.require(role in ('host', 'broker'), 'PG_COORDINATION_ROLE_INVALID')
    gate.require(current_sid() == (binding.host_sid if role == 'host' else binding.broker_sid),
                 'PG_COORDINATION_IDENTITY_MISMATCH')
    with ExitStack() as stack:
        try:
            for parent in reversed(binding.root.parents):
                stack.enter_context(guard(parent, True))
            gate.require(stack.enter_context(guard(binding.root, True)) == binding.root_id,
                         'PG_COORDINATION_ROOT_CHANGED')
            volume = win32file.GetVolumePathName(str(binding.root))
            gate.require(win32file.GetDriveType(volume) == win32con.DRIVE_FIXED and
                         win32api.GetVolumeInformation(volume)[4].upper() == 'NTFS',
                         'PG_COORDINATION_LOCAL_NTFS_REQUIRED')
            verify_acl(binding.root, binding, True)
            path = binding.root / 'run.lock'
            handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, win32con.FILE_SHARE_READ,
                                          None, win32con.OPEN_EXISTING, 0x00200000, None)
            stack.callback(handle.Close)
            info = verify_acl(path, binding)
            identity = run_inputs.handle_identity(ctypes.WinDLL('kernel32', use_last_error=True), int(handle))
            gate.require(identity == binding.lock_id == (info.st_dev, info.st_ino) and info.st_size == 0,
                         'PG_COORDINATION_LOCK_CHANGED')
            try:
                # LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY.
                win32file.LockFileEx(handle, 3, 1, 0, pywintypes.OVERLAPPED())
            except pywintypes.error as err:
                if err.winerror == 33:
                    raise gate.Refused('RUN_LOCKED_OR_INTERRUPTED') from None
                raise
        except (OSError, pywintypes.error):
            raise gate.Refused('PG_COORDINATION_UNAVAILABLE') from None
        yield


def read(binding, path):
    gate.require(path.parent == binding.root, 'PG_COORDINATION_PATH_INVALID')
    with guard(path):
        verify_acl(path, binding)
        return path.read_bytes()


def publish(binding, path, data, *, new=False):
    gate.require(path.parent == binding.root and current_sid() == binding.host_sid,
                 'PG_COORDINATION_HOST_REQUIRED')
    if os.path.lexists(path):
        gate.require(not new, 'PG_COORDINATION_ANCHOR_ALREADY_EXISTS')
        verify_acl(path, binding)
    temp = binding.root / ('.coord-' + secrets.token_hex(16) + '.tmp')
    try:
        with temp.open('xb'):
            pass
        protect(temp, binding)
        with temp.open('wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if new:
            # On Windows, rename fails when the final name already exists.
            os.rename(temp, path)
        else:
            os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()
