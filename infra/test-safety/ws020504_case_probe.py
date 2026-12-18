"""Read-only identity probe; launched only after WS02-05-04 preflight."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys

from sqlalchemy import text
from app.db import session
from app.db import ws01_case


async def main():
    expected = session.case_identity
    record = json.loads(Path('/opt/ws02/case-record.json').read_text())
    print(json.dumps({"event": "runtime_import", "executable": sys.executable, "cwd": os.getcwd(),
                      "sys_path": sys.path, "session_file": session.__file__, "case_file": ws01_case.__file__,
                      "session_sha256": hashlib.sha256(Path(session.__file__).read_bytes()).hexdigest(),
                      "case_sha256": hashlib.sha256(Path(ws01_case.__file__).read_bytes()).hexdigest(),
                      "case": expected.case, "run": expected.run, "engine": str(session.engine.url)}, sort_keys=True), flush=True)
    async with session.AsyncSessionLocal() as db:
        row = (await db.execute(text("""SELECT current_database(), current_user, d.oid, d.datdba,
          r.oid, shobj_description(d.oid, 'pg_database'), has_schema_privilege('app','CREATE')
          FROM pg_database d JOIN pg_roles r ON r.rolname=current_user WHERE d.datname=current_database()"""))).one()
        assert tuple(row) == (record['database'], record['runtime'], record['receipt']['database_oid'],
                              record['receipt']['owner_oid'], record['receipt']['runtime_oid'],
                              f"ws01:{expected.run}:{expected.case}", False)
        print(json.dumps({"event":"runtime_identity", "database":row[0], "runtime":row[1],
                          "database_oid":row[2], "owner_oid":row[3], "runtime_oid":row[4],
                          "runtime_schema_create":row[6]}), flush=True)
    await session.engine.dispose()


asyncio.run(main())
