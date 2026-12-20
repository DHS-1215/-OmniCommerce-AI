"""Observe real asyncpg transaction frames against a protocol simulator only."""
import asyncio
import struct
import pytest
import asyncpg
import sqlalchemy
from sqlalchemy.ext.asyncio import create_async_engine
from ws020504_fault_proxy import CommitFaultProxy


def frame(tag, body):
    return tag + struct.pack('!I', len(body) + 4) + body


@pytest.mark.parametrize('engine_path', [False, True])
@pytest.mark.parametrize('mode', ['normal', 'before', 'after'])
def test_asyncpg_transaction_wire_shape(engine_path, mode):
    async def run():
        seen=[]; finished=asyncio.Event(); errors=[]
        async def simulated_postgres(reader, writer):
            try:
                n=struct.unpack('!I',await reader.readexactly(4))[0]
                assert struct.unpack('!I',(await reader.readexactly(n-4))[:4])[0]==196608
                writer.write(frame(b'R',struct.pack('!I',0))+
                             frame(b'S',b'server_version\x0015.0\x00')+
                             frame(b'S',b'client_encoding\x00UTF8\x00')+
                             frame(b'K',struct.pack('!II',123,456))+frame(b'Z',b'I'))
                await writer.drain()
                while True:
                    tag=await reader.readexactly(1)
                    size=struct.unpack('!I',await reader.readexactly(4))[0]
                    payload=await reader.readexactly(size-4)
                    if tag==b'X': break
                    seen.append((tag,payload))
                    if tag!=b'Q': raise AssertionError('unexpected driver message '+repr(tag))
                    sql=payload.rstrip(b'\0').upper()
                    if sql.startswith(b'BEGIN'):
                        writer.write(frame(b'C',b'BEGIN\0')+frame(b'Z',b'T'))
                    elif sql in (b'COMMIT;',b'COMMIT'):
                        writer.write(frame(b'C',b'COMMIT\0')+frame(b'Z',b'I'))
                    elif sql in (b'ROLLBACK;',b'ROLLBACK'):
                        writer.write(frame(b'C',b'ROLLBACK\0')+frame(b'Z',b'I'))
                    else: raise AssertionError('unexpected query '+repr(sql))
                    await writer.drain()
            except (asyncio.IncompleteReadError,ConnectionError): pass
            except Exception as exc: errors.append(exc)
            finally:
                writer.close();await writer.wait_closed();finished.set()
        server=await asyncio.start_server(simulated_postgres,'127.0.0.1',0)
        port=server.sockets[0].getsockname()[1]
        proxy=None
        if mode != 'normal':
            proxy=CommitFaultProxy(target_host='127.0.0.1',target_port=port,mode=mode)
            _,port=await proxy.start()
        async def creator():
            return await asyncpg.connect(host='127.0.0.1',port=port,user='simulator',database='simulator',ssl=False,timeout=2)
        try:
            async def transaction():
                if engine_path:
                    engine=create_async_engine('postgresql+asyncpg://',async_creator=creator)
                    # Initialization needs catalog responses not modeled here.
                    engine.sync_engine.dialect.initialize=lambda connection: None
                    try:
                        async with engine.connect() as connection:
                            async with connection.begin():
                                await connection.run_sync(lambda c: c.connection.dbapi_connection.await_(
                                    c.connection.dbapi_connection._start_transaction()))
                    finally: await engine.dispose()
                else:
                    conn=await creator()
                    try:
                        async with conn.transaction(): pass
                    finally: await conn.close()
            if mode=='normal':
                await transaction()
            else:
                with pytest.raises((asyncpg.PostgresConnectionError, sqlalchemy.exc.DBAPIError, ConnectionError)):
                    await transaction()
                assert proxy.cut_observed.is_set()
            await asyncio.wait_for(finished.wait(),2)
            assert not errors, errors
            commits=[(tag,p) for tag,p in seen if b'COMMIT' in p.upper()]
            assert commits==([] if mode=='before' else [(b'Q',b'COMMIT;\0')])
            if mode=='after':
                assert proxy.events==['SERVER_COMMIT_CONFIRMED','CLIENT_ACK_SUPPRESSED']
            print('SIMULATOR_DRIVER_FRAMES',[(tag.decode(),p.decode(errors='replace')) for tag,p in seen])
        finally:
            if proxy: await proxy.close()
            server.close();await server.wait_closed()
    asyncio.run(run())
