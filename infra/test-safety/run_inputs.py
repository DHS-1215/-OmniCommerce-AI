"""Run-local Compose inputs. Windows sharing guards stay open across consumption."""
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess

import gate
import compose_input_policy as policy


def check_path(path):
    gate.require(path.is_absolute() and '..' not in path.parts, 'SNAPSHOT_PATH_INVALID')
    info = path.lstat()
    gate.require(not stat.S_ISLNK(info.st_mode) and not
                 getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                 'SNAPSHOT_LINK_INVALID')
    return info


def handle_identity(api, handle):
    # BY_HANDLE_FILE_INFORMATION is thirteen consecutive DWORDs, including
    # three FILETIME pairs. Python 3.11 stat uses this same volume/file index.
    class FileInfo(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in (
            'attributes', 'created_lo', 'created_hi', 'access_lo', 'access_hi',
            'write_lo', 'write_hi', 'volume', 'size_hi', 'size_lo', 'links', 'high', 'low')]

    info = FileInfo()
    query = api.GetFileInformationByHandle
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInfo)]
    query.restype = wintypes.BOOL
    gate.require(query(handle, ctypes.byref(info)) and
                 not info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT, 'HANDLE_ID_UNKNOWN')
    index = (info.high << 32) | info.low
    gate.require(info.volume and index, 'HANDLE_ID_UNKNOWN')
    return info.volume, index


def environment_identity(env):
    # Only OS paths and public run controls. Never hash credential placeholders.
    public = policy.HOST_NAMES | {'PATH', 'COMPOSE_DISABLE_ENV_FILE', 'WS01_TEST_RUN_ID',
                                  'WS01_OPENSEARCH_RUN_ID'}
    values = {name: env[name] for name in public}
    data = json.dumps(values, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()
    return {'version': 1, 'sha256': hashlib.sha256(data).hexdigest()}


@contextmanager
def guard(path, directory=False):
    """Deny rename of ancestors and write/delete sharing on both input files."""
    gate.require(os.name == 'nt', 'SNAPSHOT_PLATFORM_UNSUPPORTED')
    info = check_path(path)
    gate.require((stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode), 'SNAPSHOT_TYPE_INVALID')
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    create = api.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    # OPEN_EXISTING, OPEN_REPARSE_POINT, BACKUP_SEMANTICS for directories.
    handle = create(str(path), 0x80 if directory else 0x80000000, 3 if directory else 1,
                    None, 3, 0x00200000 | (0x02000000 if directory else 0), None)
    gate.require(handle != ctypes.c_void_p(-1).value, 'SNAPSHOT_GUARD_UNAVAILABLE')
    try:
        gate.require(os.path.samestat(info, check_path(path)), 'SNAPSHOT_REPLACED')
        identity = handle_identity(api, handle)
        gate.require(identity == (info.st_dev, info.st_ino), 'HANDLE_PATH_MISMATCH')
        yield identity
    finally:
        api.CloseHandle(handle)


def pin_parents(stack, path):
    for parent in reversed(path.parents):
        stack.enter_context(guard(parent, True))


# Protected DACL, only the current SID. While populating, inherit to new files.
# Final DACL grants read/execute only. Owners and administrators remain trusted.
_ACL = r"""
$ErrorActionPreference='Stop'
$p=$env:WS_SNAPSHOT_PATH
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
$building=$env:WS_BUILD -eq '1'
$rights=if ($building) {'FullControl'} else {'ReadAndExecute'}
$flags=if ($building) {'ContainerInherit,ObjectInherit'} else {'None'}
if ($env:WS_SET -eq '1') {
  $a=Get-Acl -LiteralPath $p
  if ($a.GetOwner($sid.GetType()) -ne $sid) { $a.SetOwner($sid) }
  $a.SetAccessRuleProtection($true,$false)
  foreach ($r in @($a.Access)) { $a.RemoveAccessRuleSpecific($r) }
  $a.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid,$rights,$flags,'None','Allow'))
  (Get-Item -LiteralPath $p).SetAccessControl($a)
}
$a=Get-Acl -LiteralPath $p
$r=@($a.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
$expected=[Security.AccessControl.FileSystemAccessRule]::new($sid,$rights,$flags,'None','Allow')
if (!$a.AreAccessRulesProtected -or $a.GetOwner($sid.GetType()) -ne $sid -or
    $r.Count -ne 1 -or $r[0].IdentityReference -ne $sid -or $r[0].IsInherited -or
    $r[0].AccessControlType -ne 'Allow' -or $r[0].FileSystemRights -ne $expected.FileSystemRights -or
    $r[0].InheritanceFlags -ne $expected.InheritanceFlags -or
    $r[0].PropagationFlags -ne $expected.PropagationFlags) { throw 'ACL' }
'OK'
"""


def windows_environment():
    """Resolve executable and profile roots through Windows, never shell overrides."""
    gate.require(os.name == 'nt', 'SNAPSHOT_PLATFORM_UNSUPPORTED')
    buf = ctypes.create_unicode_buffer(32768)
    count = ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buf, len(buf))
    gate.require(0 < count < len(buf), 'SYSTEM_DIRECTORY_UNKNOWN')
    result = {'SYSTEMROOT': buf.value, 'WINDIR': buf.value}
    for key, folder in [('PROGRAMFILES', 0x26), ('USERPROFILE', 0x28), ('APPDATA', 0x1a),
                        ('LOCALAPPDATA', 0x1c), ('PROGRAMDATA', 0x23)]:
        gate.require(ctypes.windll.shell32.SHGetFolderPathW(None, folder, None, 0, buf) == 0
                     and Path(buf.value).is_absolute(), 'SYSTEM_DIRECTORY_UNKNOWN')
        result[key] = buf.value
    # Do not inherit arbitrary TEMP/TMP paths from the invoking shell.
    result['TEMP'] = result['TMP'] = str(Path(result['LOCALAPPDATA']) / 'Temp')
    return result


def acl(path, *, install=False, building=False):
    check_path(path)
    if not install:
        verify_dacl(path, 0x1F01FF if building else 0x1200A9,
                    flags=3 if building else 0, protected=True, error='SNAPSHOT_ACL_INVALID')
        return
    root = Path(windows_environment()['SYSTEMROOT'])
    exe = root / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    env = {'SystemRoot': str(root), 'WINDIR': str(root), 'WS_SNAPSHOT_PATH': str(path),
           'WS_BUILD': str(int(building)), 'WS_SET': str(int(install))}
    result = subprocess.run([str(exe), '-NoProfile', '-NonInteractive', '-Command', _ACL],
                            env=env, capture_output=True, timeout=30)
    gate.require(result.returncode == 0 and result.stdout.strip() == b'OK', 'SNAPSHOT_ACL_INVALID')


def verify_dacl(path, mask, *, flags, protected, error):
    """Read the same single-ACE contract through Win32 without spawning PowerShell."""
    import pywintypes
    import win32api
    import win32con
    import win32security

    try:
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            owner = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        finally:
            token.Close()
        descriptor = win32security.GetFileSecurity(str(path), 5)
        dacl = descriptor.GetSecurityDescriptorDacl()
        gate.require(descriptor.GetSecurityDescriptorOwner() == owner and
                     dacl is not None and dacl.GetAceCount() == 1, error)
        (kind, attributes), rights, sid = dacl.GetAce(0)
        gate.require(kind == 0 and rights == mask and sid == owner and
                     ((attributes == flags and descriptor.GetSecurityDescriptorControl()[0] & 0x1000)
                      if protected else attributes & 0x0C == 0), error)
    except pywintypes.error:
        raise gate.Refused(error) from None


# A new root receives a protected DACL at creation. Never repair an existing
# root implicitly. Children may inherit only this single current-user ACE.
_STATE_ACL = r"""
$ErrorActionPreference='Stop'
$p=$env:WS_STATE_ROOT
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
if ($env:WS_NEW -eq '1' -and ![IO.Directory]::Exists($p)) {
  $a=[Security.AccessControl.DirectorySecurity]::new()
  $a.SetOwner($sid)
  $a.SetAccessRuleProtection($true,$false)
  $a.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
      $sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
  [void][IO.Directory]::CreateDirectory($p,$a)
}
foreach ($item in @($p,$env:WS_STATE_FILE)) {
  if (!$item) { continue }
  $a=Get-Acl -LiteralPath $item
  $r=@($a.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
  if ($a.GetOwner($sid.GetType()) -ne $sid -or $r.Count -ne 1 -or
      $r[0].IdentityReference -ne $sid -or $r[0].AccessControlType -ne 'Allow' -or
      $r[0].FileSystemRights -ne [Security.AccessControl.FileSystemRights]::FullControl -or
      $r[0].PropagationFlags -ne 'None') { throw 'STATE_ACL' }
  if ($item -eq $p -and (!$a.AreAccessRulesProtected -or $r[0].IsInherited -or
      [int]$r[0].InheritanceFlags -ne 3)) { throw 'STATE_ROOT' }
}
'OK'
"""


def state_acl(root, file=None, *, create=False):
    root = root.absolute()
    for parent in root.parents:
        check_path(parent)
    if os.path.lexists(root):
        gate.require(stat.S_ISDIR(check_path(root).st_mode), 'STATE_ROOT_INVALID')
    if file is not None:
        info = check_path(file.absolute())
        gate.require(file.absolute().parent == root and stat.S_ISREG(info.st_mode)
                     and info.st_nlink == 1, 'STATE_FILE_INVALID')
    if os.path.lexists(root):
        verify_dacl(root, 0x1F01FF, flags=3, protected=True, error='STATE_ACL_INVALID')
        if file is not None:
            verify_dacl(file, 0x1F01FF, flags=0, protected=False, error='STATE_ACL_INVALID')
        return
    system = windows_environment()['SYSTEMROOT']
    exe = Path(system) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    env = dict(SystemRoot=system, WINDIR=system, WS_STATE_ROOT=str(root),
               WS_STATE_FILE=str(file.absolute()) if file else '', WS_NEW=str(int(create)))
    result = subprocess.run([str(exe), '-NoProfile', '-NonInteractive', '-Command', _STATE_ACL],
                            env=env, capture_output=True, timeout=30)
    gate.require(result.returncode == 0 and result.stdout.strip() == b'OK', 'STATE_ACL_INVALID')
    check_path(root)


def validate_sources(compose, template):
    # Inspect decoded scalars too (e.g. YAML double-quoted Unicode escapes).
    import yaml
    names = set()
    try:
        root = yaml.compose(compose, Loader=yaml.SafeLoader)
        seen = set()

        def walk(node):
            gate.require(id(node) not in seen, 'SNAPSHOT_ALIAS_INVALID')
            seen.add(id(node))
            if isinstance(node, yaml.MappingNode):
                keys = set()
                for key, child in node.value:
                    gate.require(isinstance(key, yaml.ScalarNode) and key.value not in keys and
                                 key.value not in ('<<', 'include', 'extends', 'env_file', 'label_file',
                                                   'configs', 'secrets', 'build', 'provider', 'develop', 'models'),
                                 'SNAPSHOT_EXTERNAL_INPUT')
                    if key.value == 'environment':
                        gate.require(isinstance(child, yaml.MappingNode) and all(
                            isinstance(v, yaml.ScalarNode) and v.tag == 'tag:yaml.org,2002:str'
                            for _, v in child.value), 'SNAPSHOT_ENV_PASSTHROUGH')
                    keys.add(key.value)
                    walk(key)
                    walk(child)
            elif isinstance(node, yaml.SequenceNode):
                for child in node.value:
                    walk(child)
            else:
                names.update(policy.interpolation_names(node.value))
        gate.require(isinstance(root, yaml.MappingNode), 'SNAPSHOT_YAML_INVALID')
        walk(root)
        # Do not copy populated inline credentials from inactive services either.
        document = yaml.safe_load(compose)
        references = {'QDRANT__SERVICE__API_KEY': 'WS01_TEST_QDRANT_API_KEY',
                      'MINIO_ROOT_USER': 'WS01_TEST_MINIO_ROOT_USER',
                      'MINIO_ROOT_PASSWORD': 'WS01_TEST_MINIO_ROOT_PASSWORD'}
        for item in document['services'].values():
            for key, value in item.get('environment', {}).items():
                if key in references:
                    gate.require(re.fullmatch(r'\$\{' + references[key] + r'(?::\?[^{}]*)?\}', value),
                                 'SNAPSHOT_SECRET_REFERENCE_INVALID')
                elif key == 'POSTGRES_PASSWORD_FILE':
                    gate.require(value == '/run/ws01/postgres/bootstrap.password', 'SNAPSHOT_SECRET_REFERENCE_INVALID')
                else:
                    gate.require(not re.search('PASSWORD|TOKEN|API_KEY|SECRET', key.upper()),
                                 'SNAPSHOT_SECRET_REFERENCE_INVALID')
        gate.require({k.value for k, _ in root.value} <= {'name', 'services', 'networks', 'volumes'},
                     'SNAPSHOT_EXTERNAL_INPUT')
    except (yaml.YAMLError, KeyError, AttributeError, TypeError):
        raise gate.Refused('SNAPSHOT_YAML_INVALID') from None
    keys = set()
    for line in template.decode('utf-8-sig').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            gate.require(not line.rstrip().endswith(chr(92)), 'ENV_TEMPLATE_INVALID')
            continue
        key = line[:-1]
        gate.require(line.endswith('=') and key in policy.INTERPOLATION_NAMES and key not in keys,
                     'ENV_TEMPLATE_INVALID')
        keys.add(key)
    return names


def fingerprint(path, data):
    info = check_path(path)
    gate.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_ino and
                 info.st_size == len(data), 'SNAPSHOT_IDENTITY_INVALID')
    return dict(device=info.st_dev, inode=info.st_ino, size=info.st_size,
                modified_ns=info.st_mtime_ns, sha256=hashlib.sha256(data).hexdigest())


class Inputs:
    def __init__(self, store, project, run, service):
        gate.require(gate.RUN.fullmatch(run) and service in ('postgres', 'redis', 'qdrant', 'opensearch', 'minio'),
                     'V3_SECRET_INJECTION_UNAVAILABLE')
        self.project = project.absolute()
        self.run = run
        self.service = service
        self.base = store.root.absolute()
        self.directory = self.base / run
        self.paths = (self.directory / 'compose.yml', self.directory / 'environment.example')

    def create(self, compose, template):
        with ExitStack() as stack:
            pin_parents(stack, self.base)
            state_acl(self.base, create=True)
            stack.enter_context(guard(self.base, True))
            for source in (compose, template):
                pin_parents(stack, source)
                stack.enter_context(guard(source))
            data = (compose.read_bytes(), template.read_bytes())
            validate_sources(*data)
            self.directory.mkdir(mode=0o700)
            stack.enter_context(guard(self.directory, True))
            acl(self.directory, install=True, building=True)
            for path, content in zip(self.paths, data):
                with path.open('xb') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                acl(path, install=True)
            acl(self.directory, install=True)
            with self.pinned() as (record, env):
                hashes = [hashlib.sha256(value).hexdigest() for value in data]
                gate.require(hashes == [record[k]['sha256'] for k in ('compose', 'environment')],
                             'SNAPSHOT_COPY_CHANGED')
                return dict(record, created_at=datetime.now(timezone.utc).isoformat()), hashes

    def observe(self):
        directory = check_path(self.directory)
        gate.require((directory.st_dev, directory.st_ino) == self.directory_handle_id, 'HANDLE_PATH_MISMATCH')
        acl(self.directory)
        gate.require(directory.st_ino and sorted(self.directory.iterdir()) == sorted(self.paths),
                     'SNAPSHOT_DIRECTORY_INVALID')
        record = dict(project_directory=str(self.project), directory_id=[directory.st_dev, directory.st_ino],
                      environment_policy=1)
        data = []
        for key, path in zip(('compose', 'environment'), self.paths):
            info = check_path(path)
            gate.require(self.handles.get(path) == (info.st_dev, info.st_ino), 'HANDLE_PATH_MISMATCH')
            acl(path)
            data.append(path.read_bytes())
            record[key] = dict(fingerprint(path, data[-1]), path=path.relative_to(self.base).as_posix())
        names = validate_sources(*data)
        env = policy.controlled_environment(windows_environment(), self.run, self.service, names)
        record['execution_environment'] = environment_identity(env)
        record.update(controlled_names=sorted(env), interpolation_names=sorted(names))
        return record, env

    @contextmanager
    def pinned(self):
        with ExitStack() as stack:
            pin_parents(stack, self.directory)
            directory = stack.enter_context(guard(self.directory, True))
            self.handles = {path: stack.enter_context(guard(path)) for path in self.paths}
            self.directory_handle_id = directory
            try:
                yield self.observe()
            finally:
                self.handles = {}

    def verify(self, manifest):
        record, env = self.observe()
        expected = dict(manifest['inputs'])
        gate.require('execution_environment' in expected, 'EXECUTION_ENVIRONMENT_UNRECORDED')
        gate.require(record['execution_environment'] == expected.get('execution_environment'),
                     'EXECUTION_ENVIRONMENT_CHANGED')
        stamp = datetime.fromisoformat(expected.pop('created_at'))
        gate.require(stamp.tzinfo is not None and record == expected and
                     manifest['compose_sha256'] == record['compose']['sha256'] and
                     manifest['env_sha256'] == record['environment']['sha256'], 'SNAPSHOT_CHANGED')
        return env

    def args(self):
        return ('compose', '--project-directory', str(self.project), '--env-file', str(self.paths[1]),
                '-f', str(self.paths[0]), '-p', self.run)
