"""Run lock whose Windows handle deletes the lock file when its owner exits."""
from contextlib import contextmanager

import pywintypes
import win32con
import win32file

import gate
import run_inputs


@contextmanager
def run_lock(store, run):
    gate.require(isinstance(run, str) and bool(gate.RUN.fullmatch(run)), 'RUN_ID_INVALID')
    run_inputs.state_acl(store.root)
    path = store.root / (run + '.lock')
    try:
        handle = win32file.CreateFile(
            str(path), win32con.GENERIC_READ | win32con.DELETE,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
            None, win32con.CREATE_NEW, win32con.FILE_FLAG_DELETE_ON_CLOSE | 0x00200000, None)
    except pywintypes.error as error:
        if error.winerror in (80, 183):
            raise gate.Refused('RUN_LOCKED_OR_INTERRUPTED') from None
        raise gate.Refused('RUN_LOCK_UNAVAILABLE') from None
    try:
        run_inputs.state_acl(store.root, path)
        yield
    finally:
        handle.Close()
