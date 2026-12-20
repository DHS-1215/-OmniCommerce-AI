"""Protocol parser tests only; no PostgreSQL server or runtime integration."""
import struct
import pytest
from ws020504_fault_proxy import PgFrames, PgCommitTracker, ProtocolRefused


def packet(tag, payload):
    return tag + struct.pack('!I', len(payload) + 4) + payload


def startup(code=196608):
    payload=struct.pack('!I',code)+b'user\0test\0\0'
    return struct.pack('!I',len(payload)+4)+payload


def test_startup_fragmented_and_ssl_rejected():
    parser=PgFrames(startup=True); frame=startup()
    assert parser.feed(frame[:3])==[]
    assert parser.feed(frame[3:])==[(None,frame)]
    with pytest.raises(ProtocolRefused): PgFrames(startup=True).feed(struct.pack('!II',8,80877103))


def test_frames_fragmented_and_coalesced():
    parser=PgFrames();a=packet(b'Q',b'SELECT 1\0');b=packet(b'Q',b'COMMIT\0')
    assert parser.feed((a+b)[:7])==[]
    assert parser.feed((a+b)[7:])==[(b'Q',a),(b'Q',b)]
    parser.finish()


def test_simple_commit_confirmed_only_after_idle():
    tracker=PgCommitTracker()
    assert not tracker.frontend(b'Q',packet(b'Q',b'SELECT 1\0'))
    assert tracker.frontend(b'Q',packet(b'Q',b'COMMIT\0'))
    assert not tracker.backend(b'C',packet(b'C',b'COMMIT\0'))
    assert tracker.backend(b'Z',packet(b'Z',b'I'))
    with pytest.raises(ProtocolRefused): tracker.frontend(b'Q',packet(b'Q',b'COMMIT\0'))


def test_extended_parse_bind_execute():
    t=PgCommitTracker()
    assert not t.frontend(b'P',packet(b'P',b'stmt\0COMMIT\0'+struct.pack('!H',0)))
    assert not t.frontend(b'B',packet(b'B',b'portal\0stmt\0'+b'\0'*6))
    assert t.frontend(b'E',packet(b'E',b'portal\0'+struct.pack('!I',0)))
    assert not t.backend(b'C',packet(b'C',b'COMMIT\0'))
    assert t.backend(b'Z',packet(b'Z',b'I'))


@pytest.mark.parametrize('payload',[b'T',b'E',b''])
def test_ready_not_idle_fails_closed(payload):
    t=PgCommitTracker();t.frontend(b'Q',packet(b'Q',b'COMMIT\0'))
    t.backend(b'C',packet(b'C',b'COMMIT\0'))
    with pytest.raises(ProtocolRefused):t.backend(b'Z',packet(b'Z',payload))


@pytest.mark.parametrize('sql',[b'SELECT 1; COMMIT\0',b'/* x */ COMMIT\0',b'END\0'])
def test_ambiguous_sql_rejected(sql):
    with pytest.raises(ProtocolRefused): PgCommitTracker().frontend(b'Q',packet(b'Q',sql))


def test_truncated_frame_rejected_on_finish():
    parser=PgFrames();parser.feed(b'Q\0\0')
    with pytest.raises(ProtocolRefused):parser.finish()


def test_unknown_portal_and_error_refused():
    with pytest.raises(ProtocolRefused):PgCommitTracker().frontend(b'E',packet(b'E',b'x\0'+b'\0'*4))
    with pytest.raises(ProtocolRefused):PgCommitTracker().backend(b'E',packet(b'E',b'error\0'))
