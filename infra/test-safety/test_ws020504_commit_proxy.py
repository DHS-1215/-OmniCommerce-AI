"""Local simulator only. No PostgreSQL connection or Runtime integration."""
import asyncio
import struct

import asyncpg
import pytest

from ws020504_fault_proxy import CommitFaultProxy


def packet(tag, payload=b''):
    return tag + struct.pack('!I', len(payload) + 4) + payload


@pytest.mark.parametrize('mode', ['before', 'after'])
@pytest.mark.parametrize('prepared', [False, True])
def test_real_asyncpg_commit_cut(mode, prepared):
    async def run():
        queries = []
        closed = asyncio.Event()
        command_sent, release_ready = asyncio.Event(), asyncio.Event()
        async def server(reader, writer):
            try:
                size = struct.unpack('!I', await reader.readexactly(4))[0]
                await reader.readexactly(size - 4)
                writer.write(packet(b'R', struct.pack('!I', 0)))
                for k, v in ((b'server_version', b'16.0'), (b'client_encoding', b'UTF8'),
                             (b'standard_conforming_strings', b'on'), (b'integer_datetimes', b'on')):
                    writer.write(packet(b'S', k + b'\0' + v + b'\0'))
                writer.write(packet(b'K', struct.pack('!II', 1, 2)) + packet(b'Z', b'I'))
                await writer.drain()
                while True:
                    tag = await reader.readexactly(1)
                    size = struct.unpack('!I', await reader.readexactly(4))[0]
                    p = await reader.readexactly(size - 4)
                    if tag == b'X': break
                    if tag == b'Q':
                        sql = p.rstrip(b'\0').upper().rstrip(b';')
                        queries.append(sql)
                        writer.write(packet(b'C', sql + b'\0'))
                        await writer.drain()
                        if sql == b'COMMIT' and mode == 'after':
                            command_sent.set()
                            await release_ready.wait()
                        writer.write(packet(b'Z', b'T' if sql == b'BEGIN' else b'I'))
                    elif tag == b'P': writer.write(packet(b'1'))
                    elif tag == b'D': writer.write(packet(b't', b'\0\0') + packet(b'n'))
                    elif tag == b'B': writer.write(packet(b'2'))
                    elif tag == b'E':
                        queries.append(b'COMMIT')
                        writer.write(packet(b'C', b'COMMIT\0'))
                        await writer.drain()
                        command_sent.set()
                    elif tag == b'S':
                        if mode == 'after' and command_sent.is_set(): await release_ready.wait()
                        writer.write(packet(b'Z', b'I'))
                    elif tag == b'H': pass
                    else: raise AssertionError(tag)
                    await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()
                await writer.wait_closed()
                closed.set()
        listener = await asyncio.start_server(server, '127.0.0.1', 0)
        proxy = CommitFaultProxy(target_host='127.0.0.1', target_port=listener.sockets[0].getsockname()[1], mode=mode)
        try:
            host, port = await proxy.start()
            con = await asyncpg.connect(host=host, port=port, user='test', database='test', ssl=False, timeout=2)
            await con.execute('BEGIN')
            statement = await con.prepare('COMMIT') if prepared else None
            async def commit():
                if statement: return await statement.fetch()
                return await con.execute('COMMIT')
            task = asyncio.create_task(commit())
            if mode == 'after':
                await asyncio.wait_for(command_sent.wait(), 2)
                await asyncio.sleep(0.02)
                assert not task.done() and proxy.events == []
                release_ready.set()
            with pytest.raises(asyncpg.PostgresConnectionError): await task
            await asyncio.wait_for(proxy.cut_observed.wait(), 2)
            await asyncio.wait_for(closed.wait(), 2)
            assert queries == ([b'BEGIN'] if mode == 'before' else [b'BEGIN', b'COMMIT'])
            assert proxy.events == (['COMMIT_NOT_FORWARDED'] if mode == 'before' else
                                    ['SERVER_COMMIT_CONFIRMED', 'CLIENT_ACK_SUPPRESSED'])
            await con.close()
        finally:
            await proxy.close()
            listener.close()
            await listener.wait_closed()
        assert not proxy.tasks and not proxy.errors
    asyncio.run(run())
