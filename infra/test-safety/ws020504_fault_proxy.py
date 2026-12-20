"""Bounded TCP fault injector for an already-attested disposable WS-01 Case.

No database awareness: observing bytes never proves a COMMIT outcome. The
caller must attest endpoint identity independently before starting this proxy.
"""
import asyncio
import re
import struct
from dataclasses import dataclass
from collections import deque


class ProtocolRefused(ValueError):
    """The protocol cannot be interpreted safely."""


class PgFrames:
    """Incremental PostgreSQL v3 framing, with a separate startup phase."""
    def __init__(self, *, startup=False, max_frame=16 * 1024 * 1024):
        self.startup = startup
        self.max_frame = max_frame
        self.buffer = bytearray()

    def feed(self, data):
        self.buffer.extend(data)
        result = []
        while True:
            offset = 0 if self.startup else 1
            if len(self.buffer) < offset + 4:
                break
            size = struct.unpack_from('!I', self.buffer, offset)[0]
            if size < (8 if self.startup else 4) or size > self.max_frame:
                raise ProtocolRefused('INVALID_FRAME_LENGTH')
            total = offset + size
            if len(self.buffer) < total:
                break
            frame = bytes(self.buffer[:total])
            del self.buffer[:total]
            if self.startup:
                code = struct.unpack_from('!I', frame, 4)[0]
                if code != 196608:
                    raise ProtocolRefused('TLS_OR_STARTUP_UNSUPPORTED')
                if not frame.endswith(b'\0\0'):
                    raise ProtocolRefused('INVALID_STARTUP')
                self.startup = False
                result.append((None, frame))
            else:
                result.append((frame[0:1], frame))
        return result

    def finish(self):
        if self.buffer:
            raise ProtocolRefused('TRUNCATED_FRAME')


def _cstring(data, start=0):
    end = data.find(b'\0', start)
    if end < 0:
        raise ProtocolRefused('MISSING_TERMINATOR')
    return data[start:end], end + 1


def _commit_sql(sql):
    try:
        statement = sql.decode('utf-8').strip()
    except UnicodeDecodeError:
        raise ProtocolRefused('SQL_ENCODING_UNSUPPORTED') from None
    if re.fullmatch(r'(?i:COMMIT)(?:\s+WORK|\s+TRANSACTION)?\s*;?', statement, re.I):
        return True
    # This deliberately refuses ambiguity, including comments, multi-statement
    # SQL and other possible spellings; it is not a general SQL parser.
    if re.search(r'(?i)\b(?:commit|end)\b', statement) or ';' in statement.rstrip(';'):
        raise ProtocolRefused('AMBIGUOUS_TRANSACTION_SQL')
    return False


class PgCommitTracker:
    """Experimental parser for a restricted Simple/Extended query subset.

    A decision is about a frame only; no network operation is performed here.
    It does not yet handle pipelined acknowledgements, full Bind/Close state,
    response suppression, or Runtime target attestation. Do not use it as a
    COMMIT injector or as proof of a server-side commit.
    """
    def __init__(self):
        self.statements = {}
        self.portals = {}
        self.pending = False
        self.confirmed = False

    def frontend(self, tag, frame):
        payload = frame[5:]
        if self.pending:
            raise ProtocolRefused('COMMIT_ALREADY_PENDING')
        if tag == b'Q':
            sql, end = _cstring(payload)
            if end != len(payload):
                raise ProtocolRefused('INVALID_QUERY')
            commit = _commit_sql(sql)
        elif tag == b'P':
            name, pos = _cstring(payload)
            sql, pos = _cstring(payload, pos)
            if len(payload) < pos + 2:
                raise ProtocolRefused('INVALID_PARSE')
            count = struct.unpack_from('!H', payload, pos)[0]
            if len(payload) != pos + 2 + 4 * count:
                raise ProtocolRefused('INVALID_PARSE')
            self.statements[name] = _commit_sql(sql)
            return False
        elif tag == b'B':
            portal, pos = _cstring(payload)
            statement, pos = _cstring(payload, pos)
            if statement not in self.statements or len(payload) < pos + 6:
                raise ProtocolRefused('UNKNOWN_STATEMENT_OR_BIND')
            self.portals[portal] = self.statements[statement]
            return False
        elif tag == b'E':
            portal, pos = _cstring(payload)
            if portal not in self.portals or len(payload) != pos + 4:
                raise ProtocolRefused('UNKNOWN_PORTAL_OR_EXECUTE')
            commit = self.portals[portal]
        else:
            if tag not in (b'S', b'H', b'D', b'C', b'X', b'p'):
                raise ProtocolRefused('UNSUPPORTED_FRONTEND_MESSAGE')
            return False
        if commit:
            self.pending = True
        return commit

    def backend(self, tag, frame):
        if tag == b'E':
            raise ProtocolRefused('BACKEND_ERROR_STATE_UNCERTAIN')
        if not self.pending:
            return False
        payload = frame[5:]
        if tag == b'C':
            if payload != b'COMMIT\0' or self.confirmed:
                raise ProtocolRefused('UNEXPECTED_COMMAND_COMPLETE')
            self.confirmed = True
        elif tag == b'Z':
            if payload != b'I' or not self.confirmed:
                raise ProtocolRefused('COMMIT_NOT_CONFIRMED_IDLE')
            return True
        elif tag not in (b'N', b'S', b'A', b'1', b'2', b'3', b'n', b't', b'T'):
            raise ProtocolRefused('UNEXPECTED_COMMIT_RESPONSE')
        return False


@dataclass(frozen=True)
class Cut:
    direction: str
    after_bytes: int

    def __post_init__(self):
        if self.direction not in {"client_to_server", "server_to_client"} or self.after_bytes < 1:
            raise ValueError("invalid cut")


class FaultProxy:
    def __init__(self, *, target_host, target_port, cut=None, timeout=5):
        if not target_host or not 1 <= target_port <= 65535 or timeout <= 0:
            raise ValueError("invalid target")
        self.target_host, self.target_port = target_host, target_port
        self.cut, self.timeout = cut, timeout
        self.server = None
        self.tasks = set()
        self.errors = []
        self.cut_observed = asyncio.Event()

    async def start(self):
        if self.server is not None:
            raise RuntimeError("already started")
        self.server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[:2]

    def arm(self, cut):
        """Arm for future traffic; the caller establishes the synchronization point."""
        if not isinstance(cut, Cut):
            raise TypeError("cut must be a Cut")
        self.cut_observed.clear()
        self.cut = cut

    def _accept(self, reader, writer):
        task = asyncio.create_task(self._serve(reader, writer))
        self.tasks.add(task)
        def finished(completed):
            self.tasks.discard(completed)
            if not completed.cancelled():
                error = completed.exception()
                if error is not None:
                    self.errors.append(error)
        task.add_done_callback(finished)

    async def _serve(self, reader, writer):
        upstream = None
        try:
            remote, upstream = await asyncio.wait_for(
                asyncio.open_connection(self.target_host, self.target_port), self.timeout)

            async def relay(source, destination, direction):
                count = 0
                active_cut = None
                while data := await source.read(65536):
                    if self.cut is not active_cut:
                        active_cut = self.cut
                        count = 0
                    if self.cut and self.cut.direction == direction:
                        remaining = self.cut.after_bytes - count
                        data, cut_now = data[:remaining], len(data) >= remaining
                    else:
                        cut_now = False
                    if data:
                        destination.write(data)
                        await destination.drain()
                        count += len(data)
                    if cut_now:
                        self.cut_observed.set()
                        return
                if destination.can_write_eof():
                    destination.write_eof()

            left = asyncio.create_task(relay(reader, upstream, "client_to_server"))
            right = asyncio.create_task(relay(remote, writer, "server_to_client"))
            try:
                done, pending = await asyncio.wait((left, right), timeout=self.timeout,
                                                   return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                for task in pending:
                    task.cancel()
            finally:
                for task in (left, right):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(left, right, return_exceptions=True)
        finally:
            for stream in (writer, upstream):
                if stream is not None:
                    stream.close()
            await asyncio.gather(*(s.wait_closed() for s in (writer, upstream) if s is not None),
                                 return_exceptions=True)

    async def close(self):
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *_):
        await self.close()


class CommitFaultProxy(FaultProxy):
    """Experimental loopback protocol injector; not a WS-01 Runtime entrypoint.

    An upstream must be a local simulator. Case authorization and upstream
    attestation are intentionally not implemented here.
    """
    def __init__(self, *, target_host, target_port, mode, timeout=5):
        if target_host != '127.0.0.1' or mode not in ('before', 'after'):
            raise ValueError('LOCAL_SIMULATOR_AND_VALID_MODE_REQUIRED')
        super().__init__(target_host=target_host, target_port=target_port, timeout=timeout)
        self.mode = mode
        self.events = []
        self.triggered = False

    async def _serve(self, reader, writer):
        upstream = None
        frontend = PgFrames(startup=True)
        backend = PgFrames()
        statements, portals = {}, {}
        commands = deque()
        ready = False
        target = False
        confirmed = False
        buffer = bytearray()
        try:
            remote, upstream = await asyncio.wait_for(asyncio.open_connection(self.target_host, self.target_port), self.timeout)

            async def from_client():
                nonlocal target, ready
                while data := await reader.read(65536):
                    for tag, frame in frontend.feed(data):
                        p = frame[5:]
                        commit = False
                        if tag is None:
                            pass
                        elif tag == b'Q':
                            sql, end = _cstring(p)
                            if end != len(p): raise ProtocolRefused('INVALID_QUERY')
                            commit = _commit_sql(sql)
                            if not commit: commands.append(False)
                        elif tag == b'P':
                            name, pos = _cstring(p)
                            sql, pos = _cstring(p, pos)
                            if len(p) < pos + 2 or len(p) != pos + 2 + 4 * struct.unpack_from('!H', p, pos)[0]:
                                raise ProtocolRefused('INVALID_PARSE')
                            statements[name] = _commit_sql(sql)
                        elif tag == b'B':
                            portal, pos = _cstring(p)
                            statement, pos = _cstring(p, pos)
                            if statement not in statements or len(p) < pos + 6: raise ProtocolRefused('INVALID_BIND')
                            portals[portal] = statements[statement]
                        elif tag == b'E':
                            portal, pos = _cstring(p)
                            if portal not in portals or len(p) != pos + 4: raise ProtocolRefused('INVALID_EXECUTE')
                            commit = portals[portal]
                            if not commit: commands.append(False)
                        elif tag == b'C':
                            if not p or p[:1] not in (b'S', b'P'): raise ProtocolRefused('INVALID_CLOSE')
                            name, pos = _cstring(p, 1)
                            if pos != len(p): raise ProtocolRefused('INVALID_CLOSE')
                            (statements if p[:1] == b'S' else portals).pop(name, None)
                        elif tag not in (b'D', b'S', b'H', b'X', b'p'):
                            raise ProtocolRefused('UNSUPPORTED_FRONTEND_MESSAGE')
                        if target and tag not in (b'S', b'H'):
                            raise ProtocolRefused('COMMIT_ALREADY_PENDING')
                        if commit:
                            if self.triggered or target: raise ProtocolRefused('ALREADY_TRIGGERED')
                            if not ready or commands: raise ProtocolRefused('AMBIGUOUS_PENDING_COMMAND')
                            self.triggered = True
                            target = True
                            if self.mode == 'before':
                                self.events.append('COMMIT_NOT_FORWARDED')
                                self.cut_observed.set()
                                return
                            commands.append(True)
                        if tag in (b'Q', b'S'):
                            ready = False
                        upstream.write(frame)
                        await upstream.drain()
                frontend.finish()

            async def from_server():
                nonlocal ready, confirmed
                while data := await remote.read(65536):
                    for tag, frame in backend.feed(data):
                        p = frame[5:]
                        if tag == b'E': raise ProtocolRefused('BACKEND_ERROR_STATE_UNCERTAIN')
                        if tag == b'C':
                            if not commands: raise ProtocolRefused('UNMATCHED_COMMAND_COMPLETE')
                            is_target = commands.popleft()
                            if is_target:
                                if p != b'COMMIT\0' or confirmed: raise ProtocolRefused('UNEXPECTED_COMMIT_TAG')
                                confirmed = True
                        elif tag == b'Z':
                            if p not in (b'I', b'T', b'E'): raise ProtocolRefused('INVALID_READY')
                            ready = True
                            if target:
                                if not confirmed or p != b'I' or commands: raise ProtocolRefused('COMMIT_NOT_CONFIRMED_IDLE')
                                buffer.extend(frame)
                                self.events.extend(['SERVER_COMMIT_CONFIRMED', 'CLIENT_ACK_SUPPRESSED'])
                                self.cut_observed.set()
                                return
                        elif tag not in (b'R', b'S', b'K', b'1', b'2', b'3', b't', b'T', b'n', b'D', b'N', b'A', b'I', b's'):
                            raise ProtocolRefused('UNSUPPORTED_BACKEND_MESSAGE')
                        if target:
                            buffer.extend(frame)
                        else:
                            writer.write(frame)
                            await writer.drain()
                backend.finish()

            left = asyncio.create_task(from_client())
            right = asyncio.create_task(from_server())
            try:
                done, _ = await asyncio.wait((left, right), timeout=self.timeout, return_when=asyncio.FIRST_COMPLETED)
                for task in done: task.result()
            finally:
                for task in (left, right): task.cancel()
                await asyncio.gather(left, right, return_exceptions=True)
        finally:
            for stream in (writer, upstream):
                if stream is not None: stream.close()
            await asyncio.gather(*(s.wait_closed() for s in (writer, upstream) if s is not None), return_exceptions=True)
