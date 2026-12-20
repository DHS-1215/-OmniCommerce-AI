"""Hold one verified Case session for cleanup-drain validation."""
import asyncio
import sys

from postgres_case import Case
from postgres_local_runtime import open_case


async def hold(run, name):
    case = Case(run, name)
    conn = await open_case(run, name, case.db, case.runtime)
    try:
        print('CASE_SESSION_OPEN', flush=True)
        await asyncio.sleep(45)
    finally:
        await conn.close()


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3 or sys.argv[2] not in ('a', 'b'):
            raise ValueError('ARGUMENT_INVALID')
        asyncio.run(hold(*sys.argv[1:]))
    except Exception:
        print('CASE_SESSION_REFUSED', file=sys.stderr)
        raise SystemExit(1) from None
