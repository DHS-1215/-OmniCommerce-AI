"""Fail-closed Compose interpolation and subprocess environment policy."""
import gate
import ntpath
import re


class PolicyRefused(gate.Refused):
    pass


_RUN = re.compile(r'ws01st[0-9a-f]{24}\Z')
_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
INTERPOLATION_NAMES = frozenset({
    'WS01_TEST_RUN_ID', 'WS01_OPENSEARCH_RUN_ID', 'WS01_TEST_QDRANT_API_KEY',
    'WS01_TEST_MINIO_ROOT_USER', 'WS01_TEST_MINIO_ROOT_PASSWORD',
})
HOST_NAMES = frozenset({'SYSTEMROOT', 'WINDIR', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA',
                        'PROGRAMFILES', 'PROGRAMDATA', 'TEMP', 'TMP'})
_INERT = 'ws01-inactive-no-secret'


def interpolation_names(source):
    """Recognize nested Compose forms; fail closed on unsupported syntax."""
    if not isinstance(source, str):
        raise PolicyRefused('INTERPOLATION_SOURCE_INVALID')
    found = set()
    length = len(source)

    def literal_braces(index):
        depth = 1
        while index < length and depth:
            if source[index] == '$':
                raise PolicyRefused('INTERPOLATION_ESCAPE_AMBIGUOUS')
            if source[index] == '{': depth += 1
            elif source[index] == '}': depth -= 1
            index += 1
        if depth:
            raise PolicyRefused('INTERPOLATION_UNTERMINATED')
        return index

    def scan(index, nested=False):
        while index < length:
            if nested and source[index] == '}':
                return index + 1
            if source[index] != '$':
                index += 1
                continue
            if source.startswith('$$', index):
                index += 2
                if index < length and source[index] == '{':
                    index = literal_braces(index + 1)
                continue
            if source.startswith('${', index):
                match = _NAME.match(source, index + 2)
                if not match:
                    raise PolicyRefused('INTERPOLATION_INVALID')
                found.add(match.group())
                index = match.end()
                if index < length and source[index] == '}':
                    index += 1
                    continue
                if source[index:index + 2] in (':-', ':?', ':+'):
                    index += 2
                elif source[index:index + 1] in ('-', '?', '+'):
                    index += 1
                else:
                    raise PolicyRefused('INTERPOLATION_INVALID')
                index = scan(index, nested=True)
                continue
            match = _NAME.match(source, index + 1)
            if match:
                found.add(match.group())
                index = match.end()
            else:
                index += 1
        if nested:
            raise PolicyRefused('INTERPOLATION_UNTERMINATED')
        return index

    scan(0)
    if not found <= INTERPOLATION_NAMES:
        raise PolicyRefused('INTERPOLATION_NAME_NOT_APPROVED')
    return frozenset(found)


def controlled_environment(host, run, service, names):
    """Build an environment in memory; never copy host WS01 or Docker values."""
    if not isinstance(host, dict) or not isinstance(run, str) or not _RUN.fullmatch(run):
        raise PolicyRefused('ENVIRONMENT_IDENTITY_INVALID')
    if service not in ('postgres', 'redis', 'qdrant', 'opensearch', 'minio'):
        raise PolicyRefused('V3_SECRET_INJECTION_UNAVAILABLE')
    if not isinstance(names, (set, frozenset)) or not names <= INTERPOLATION_NAMES:
        raise PolicyRefused('INTERPOLATION_NAME_NOT_APPROVED')
    result = {}
    for key, value in host.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise PolicyRefused('HOST_ENVIRONMENT_INVALID')
        upper = key.upper()
        if upper in HOST_NAMES:
            if upper in result:
                raise PolicyRefused('HOST_ENVIRONMENT_DUPLICATE')
            result[upper] = value
    root = result.get('SYSTEMROOT')
    if not root or not ntpath.isabs(root):
        raise PolicyRefused('WINDOWS_SYSTEMROOT_UNKNOWN')
    result['PATH'] = ntpath.join(root, 'System32')
    result.update({'COMPOSE_DISABLE_ENV_FILE': '1', 'WS01_TEST_RUN_ID': run,
                   'WS01_OPENSEARCH_RUN_ID': 'ws01os000000000000',
                   'WS01_TEST_QDRANT_API_KEY': _INERT, 'WS01_TEST_MINIO_ROOT_USER': _INERT,
                   'WS01_TEST_MINIO_ROOT_PASSWORD': _INERT})
    if service == 'opensearch':
        result['WS01_OPENSEARCH_RUN_ID'] = run
    return result
