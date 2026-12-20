"""Loopback-only tests: no PostgreSQL, containers, or project services."""
import asyncio
import pytest

from ws020504_fault_proxy import Cut, FaultProxy


@pytest.mark.parametrize('direction,limit,expected', [
    ('client_to_server', 3, b'abc'),
    ('server_to_client', 4, b'abcd'),
])
def test_transport_cut_and_task_cleanup(direction, limit, expected):
    async def run():
        observed=[]
        async def peer(reader, writer):
            data=await reader.read(100)
            observed.append(data)
            if direction == 'server_to_client':
                writer.write(data); await writer.drain()
            writer.close(); await writer.wait_closed()
        server=await asyncio.start_server(peer, '127.0.0.1', 0)
        port=server.sockets[0].getsockname()[1]
        proxy=FaultProxy(target_host='127.0.0.1',target_port=port,cut=Cut(direction,limit))
        try:
            host, proxy_port=await proxy.start()
            reader, writer=await asyncio.open_connection(host,proxy_port)
            writer.write(b'abcdefgh');await writer.drain()
            await asyncio.wait_for(proxy.cut_observed.wait(),2)
            if direction == 'server_to_client':
                assert await asyncio.wait_for(reader.read(),2)==expected
            else:
                await asyncio.wait_for(reader.read(),2)
                assert observed==[expected]
            writer.close();await writer.wait_closed()
        finally:
            await proxy.close();server.close();await server.wait_closed()
        assert not proxy.tasks and not proxy.errors
    asyncio.run(run())


def test_close_cancels_pending_connection_and_reports_no_tasks():
    async def run():
        done=asyncio.Event()
        async def peer(reader,writer):
            try: await reader.read()
            finally: writer.close();await writer.wait_closed();done.set()
        server=await asyncio.start_server(peer,'127.0.0.1',0)
        proxy=FaultProxy(target_host='127.0.0.1',target_port=server.sockets[0].getsockname()[1])
        try:
            host,port=await proxy.start();reader,writer=await asyncio.open_connection(host,port)
            writer.write(b'x');await writer.drain()
            await asyncio.sleep(0.05);await proxy.close()
            writer.close();await writer.wait_closed();await asyncio.wait_for(done.wait(),2)
            assert not proxy.tasks and not proxy.errors
        finally:
            await proxy.close();server.close();await server.wait_closed()
    asyncio.run(run())


def test_cut_can_be_armed_after_prior_traffic():
    async def run():
        async def echo(reader, writer):
            try:
                while data := await reader.read(100):
                    writer.write(data); await writer.drain()
            finally:
                writer.close(); await writer.wait_closed()
        server = await asyncio.start_server(echo, '127.0.0.1', 0)
        proxy = FaultProxy(target_host='127.0.0.1', target_port=server.sockets[0].getsockname()[1])
        try:
            host, port = await proxy.start()
            reader, writer = await asyncio.open_connection(host, port)
            writer.write(b'initial'); await writer.drain()
            assert await asyncio.wait_for(reader.readexactly(7), 2) == b'initial'
            proxy.arm(Cut('server_to_client', 3))
            writer.write(b'second'); await writer.drain()
            await asyncio.wait_for(proxy.cut_observed.wait(), 2)
            assert await asyncio.wait_for(reader.read(), 2) == b'sec'
            writer.close(); await writer.wait_closed()
        finally:
            await proxy.close(); server.close(); await server.wait_closed()
        assert not proxy.tasks and not proxy.errors
    asyncio.run(run())


@pytest.mark.parametrize('direction,count', [('bad',1),('client_to_server',0)])
def test_invalid_cut_rejected(direction,count):
    with pytest.raises(ValueError): Cut(direction,count)
