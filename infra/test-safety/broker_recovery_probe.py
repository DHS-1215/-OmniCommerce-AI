"""Check the installed Broker process, or terminate its verified handle on approval."""
import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import sys

import win32api
import win32con
import win32event
import win32process
import win32security
import win32service


SERVICE = 'OmniCommerceWS01SecretBroker'
ACCOUNT = r'NT SERVICE\OmniCommerceWS01SecretBroker'
SID = 'S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336'
IMAGE = r'C:\Program Files\OmniCommerceAI\WS01\Broker\python.exe'
SCRIPT = r'C:\Program Files\OmniCommerceAI\WS01\Broker\app\secret_broker_windows.py'
IMAGE_PATH = f'"{IMAGE}" -E -s -B "{SCRIPT}"'


def image_name(process):
    query = ctypes.WinDLL('kernel32', use_last_error=True).QueryFullProcessImageNameW
    query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    query.restype = wintypes.BOOL
    size = wintypes.DWORD(32768)
    output = ctypes.create_unicode_buffer(size.value)
    if not query(int(process), 0, output, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    return output.value


@contextmanager
def handle(value):
    try:
        yield value
    finally:
        value.Close()


def process_identity(process):
    with handle(win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)) as token:
        user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        sid = win32security.ConvertSidToStringSid(user)
    started = win32process.GetProcessTimes(process)['CreationTime'].isoformat()
    return {'image': image_name(process), 'sid': sid, 'started': started}


@contextmanager
def open_service():
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        service = win32service.OpenService(manager, SERVICE, win32service.SERVICE_QUERY_CONFIG
                                           | win32service.SERVICE_QUERY_STATUS)
        try:
            yield service
        finally:
            win32service.CloseServiceHandle(service)
    finally:
        win32service.CloseServiceHandle(manager)


def running_pid(service):
    result = win32service.QueryServiceStatusEx(service)
    if result['CurrentState'] != win32service.SERVICE_RUNNING or not result['ProcessId']:
        raise RuntimeError('BROKER_NOT_RUNNING')
    return result['ProcessId']


def inspect_or_terminate(*, terminate=False, expected_pid=None, expected_started=None):
    access = 0x1000 | win32con.SYNCHRONIZE  # PROCESS_QUERY_LIMITED_INFORMATION
    if terminate:
        access |= win32con.PROCESS_TERMINATE
    with open_service() as service:
        config = win32service.QueryServiceConfig(service)
        if (config[0] != win32service.SERVICE_WIN32_OWN_PROCESS
                or config[3] != IMAGE_PATH or config[7].casefold() != ACCOUNT.casefold()
                or win32service.QueryServiceConfig2(service, win32service.SERVICE_CONFIG_SERVICE_SID_INFO)
                != win32service.SERVICE_SID_TYPE_UNRESTRICTED):
            raise RuntimeError('BROKER_SCM_IDENTITY_MISMATCH')
        pid = running_pid(service)
        if terminate and pid != expected_pid:
            raise RuntimeError('BROKER_PID_MISMATCH')
        with handle(win32api.OpenProcess(access, False, pid)) as process:
            identity = process_identity(process)
            if identity['image'].casefold() != IMAGE.casefold() or identity['sid'] != SID:
                raise RuntimeError('BROKER_PROCESS_IDENTITY_MISMATCH')
            if terminate and identity['started'] != expected_started:
                raise RuntimeError('BROKER_PROCESS_START_MISMATCH')
            if (running_pid(service) != pid
                    or win32event.WaitForSingleObject(process, 0) != win32event.WAIT_TIMEOUT):
                raise RuntimeError('BROKER_PROCESS_CHANGED')
            if terminate:
                win32api.TerminateProcess(process, 1)
                if win32event.WaitForSingleObject(process, 5000) != win32event.WAIT_OBJECT_0:
                    raise RuntimeError('BROKER_TERMINATION_UNCONFIRMED')
            return dict(identity, pid=pid, terminated=terminate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--terminate', action='store_true')
    parser.add_argument('--pid', type=int)
    parser.add_argument('--started')
    args = parser.parse_args()
    if args.terminate and (not args.pid or not args.started):
        parser.error('termination requires an independently captured PID and creation time')
    try:
        result = inspect_or_terminate(terminate=args.terminate, expected_pid=args.pid,
                                      expected_started=args.started)
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception as error:
        print('BROKER_PROBE_FAILED', type(error).__name__, getattr(error, 'winerror', None), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
