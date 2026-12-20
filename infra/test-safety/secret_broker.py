"""WS01 Secret Broker registry and protocol. Transport supplies peer identity."""
import base64
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import sqlite3
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

RUN = re.compile(r'ws01st[0-9a-f]{24}')
CASE = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
HEX = re.compile(r'[0-9a-f]{64}')
LIMIT = 16384


class Denied(Exception):
    pass


def check(condition):
    if not condition:
        raise Denied('BROKER_DENIED')


def encoded(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True).encode()


def scram(password):
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 4096)
    stored = hashlib.sha256(hmac.digest(salted, b'Client Key', 'sha256')).digest()
    server = hmac.digest(salted, b'Server Key', 'sha256')
    return 'SCRAM-SHA-256$4096:{}${}:{}'.format(*(base64.b64encode(i).decode() for i in (salt, stored, server)))


def certificate(name, *, issuer=None, signing_key=None, server_name=None):
    private = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    root = issuer is None
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject if root else issuer.subject)
               .public_key(private.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(seconds=30))
               .not_valid_after(now + (timedelta(days=30) if root or server_name else timedelta(minutes=10)))
               .add_extension(x509.BasicConstraints(ca=root, path_length=0 if root else None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                              key_encipherment=False, data_encipherment=False, key_agreement=False,
                              key_cert_sign=root, crl_sign=False, encipher_only=False, decipher_only=False),
                              critical=True))
    if not root:
        usage = ExtendedKeyUsageOID.SERVER_AUTH if server_name else ExtendedKeyUsageOID.CLIENT_AUTH
        builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), critical=True)
    if server_name:
        try:
            san = x509.IPAddress(ipaddress.ip_address(server_name))
        except ValueError:
            san = x509.DNSName(server_name)
        builder = builder.add_extension(x509.SubjectAlternativeName([san]), critical=False)
    cert = builder.sign(signing_key or private, hashes.SHA256())
    return cert, private


def pem_cert(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode('ascii')


def pem_key(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode('ascii')


class Registry:
    def __init__(self, path, unprotect, grants, *, recovery_access=None):
        self.path = path
        self.grants = {run: frozenset(sids) for run, sids in grants.items()}
        self.delivery = threading.RLock()
        self.run_deliveries = {}
        self.recovery_access = recovery_access
        with self.transaction() as db:
            check(db.execute('PRAGMA quick_check').fetchone()[0] == 'ok')
            rows = dict(db.execute('SELECT name,value FROM meta'))
            check(rows['version'] == b'1')
            self.cipher = AESGCM(unprotect(rows['key']))
            self.tls = self.open(rows['tls'], ['tls', 1])
            for run, case, identity, owner, state, blob in db.execute('SELECT * FROM cases'):
                check(state in ('RESERVED', 'ACTIVE', 'REVOKED'))
                if state == 'REVOKED':
                    check(blob is None)
                else:
                    self.open(blob, [1, run, case, identity, owner, 'postgres'])

    @classmethod
    def initialize(cls, path, protect, server_name):
        check(not path.exists())
        key = AESGCM.generate_key(bit_length=256)
        ca, ca_key = certificate('WS01 Broker local issuer')
        server, server_key = certificate('WS01 Broker', issuer=ca, signing_key=ca_key, server_name=server_name)
        tls = dict(ca=pem_cert(ca), issuer_key=pem_key(ca_key),
                   certificate=pem_cert(server), private_key=pem_key(server_key))
        # Claim the path exclusively. An incomplete bootstrap stays unusable.
        with path.open('xb'):
            pass
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE meta(name TEXT PRIMARY KEY,value BLOB NOT NULL);
                CREATE TABLE cases(run TEXT, case_id TEXT, credential_id TEXT UNIQUE, owner TEXT,
                                   state TEXT, material BLOB, PRIMARY KEY(run,case_id));
                CREATE TABLE certs(fingerprint TEXT PRIMARY KEY, run TEXT, case_id TEXT, container TEXT,
                                   generation INTEGER, expiry INTEGER, revoked INTEGER,
                                   UNIQUE(run,case_id,generation));
                CREATE TABLE audit(id INTEGER PRIMARY KEY, at INTEGER, actor TEXT, operation TEXT,
                                   run TEXT, case_id TEXT, credential_id TEXT, outcome TEXT,
                                   fingerprint TEXT, generation INTEGER);
            """)
            db.executemany('INSERT INTO meta VALUES(?,?)', [
                ('version', b'1'), ('key', protect(key)), ('tls', cls.seal(AESGCM(key), tls, ['tls', 1]))])

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=2)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    @staticmethod
    def seal(cipher, value, binding):
        nonce = secrets.token_bytes(12)
        return nonce + cipher.encrypt(nonce, encoded(value), encoded(binding))

    def open(self, blob, binding):
        return json.loads(self.cipher.decrypt(blob[:12], blob[12:], encoded(binding)))

    @contextmanager
    def transport_delivery(self, actor, body, *, runtime=False):
        """Serialize each Run through its reply; Runtime's Run comes from the Registry."""
        if runtime:
            with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                row = db.execute('SELECT run FROM certs WHERE fingerprint=? AND NOT revoked AND expiry>?',
                                 (actor, int(time.time()))).fetchone()
            run = row[0] if row is not None else None
        else:
            run = body.get('run')
            if not isinstance(run, str) or not RUN.fullmatch(run):
                run = None
        with self.delivery:
            if run not in self.run_deliveries:
                self.run_deliveries[run] = [threading.RLock(), 0]
            entry = self.run_deliveries[run]
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self.delivery:
                entry[1] -= 1
                if entry[1] == 0:
                    del self.run_deliveries[run]

    def dispatch(self, actor, operation, body, *, runtime=False, delivery_scope=None):
        # A denied request rolls back mutations but still receives a durable audit record.
        with ExitStack() as local_scope, self.transaction() as db:
            scope = delivery_scope if delivery_scope is not None else local_scope
            who = 'runtime:' + actor if runtime else actor
            details = [None, None, None]
            db.execute('SAVEPOINT request')
            try:
                method = self.runtime if runtime else self.provisioner
                response = method(db, actor, operation, body, details, scope)
            except Denied:
                db.execute('ROLLBACK TO request')
                response = {'status': 'DENIED'}
            db.execute('RELEASE request')
            db.execute('INSERT INTO audit VALUES(NULL,?,?,?,?,?,?,?,?,?)',
                       (int(time.time()), who, operation if operation in
                        ('reserve','verifier','activate','revoke','issue','revoke_identity','password') else 'unknown',
                        *details, 'DENIED' if response['status'] == 'DENIED' else 'OK',
                        actor if runtime else response.get('fingerprint'), response.get('generation')))
        return response

    def guard_recovery(self, scope, run, operation=None, case=None, credential=None, container=None):
        if self.recovery_access is not None:
            scope.enter_context(self.recovery_access(run, operation, case, credential, container))

    def provisioner(self, db, actor, operation, body, details, scope):
        check(operation in ('reserve', 'verifier', 'activate', 'revoke', 'issue', 'revoke_identity'))
        fields = {'run', 'case_id'}
        if operation != 'reserve':
            fields.add('credential_id')
        if operation in ('issue', 'revoke_identity'):
            fields.add('container_id' if operation == 'issue' else 'fingerprint')
        check(type(body) is dict and set(body) == fields and all(type(v) is str for v in body.values()))
        run, case = body['run'], body['case_id']
        check(RUN.fullmatch(run) and CASE.fullmatch(case))
        details[:2] = [run, case]
        check(actor in self.grants.get(run, ()))
        row = db.execute('SELECT credential_id,owner,state,material FROM cases WHERE run=? AND case_id=?',
                         (run, case)).fetchone()
        existing = row is not None
        if row is None:
            check(operation == 'reserve')
            self.guard_recovery(scope, run, operation, case)
            identity, password = secrets.token_hex(16), secrets.token_urlsafe(32)
            blob = self.seal(self.cipher, dict(password=password, verifier=scram(password)),
                             [1, run, case, identity, actor, 'postgres'])
            db.execute('INSERT INTO cases VALUES(?,?,?,?,?,?)', (run, case, identity, actor, 'RESERVED', blob))
            row = identity, actor, 'RESERVED', blob
        identity, owner, state, blob = row
        details[2] = identity
        check(owner == actor and body.get('credential_id', identity) == identity)
        check(state != 'REVOKED' or operation == 'revoke')
        if operation in ('verifier', 'activate', 'issue') or (operation == 'reserve' and existing):
            self.guard_recovery(scope, run, operation, case, identity, body.get('container_id'))
        response = dict(run=run, case_id=case, credential_id=identity, status=state)
        if operation == 'verifier':
            response['verifier'] = self.open(blob, [1, run, case, identity, owner, 'postgres'])['verifier']
        elif operation in ('activate', 'revoke'):
            state = 'ACTIVE' if operation == 'activate' else 'REVOKED'
            db.execute('UPDATE cases SET state=?,material=? WHERE credential_id=?',
                       (state, blob if state == 'ACTIVE' else None, identity))
            if state == 'REVOKED':
                db.execute('UPDATE certs SET revoked=1 WHERE run=? AND case_id=?', (run, case))
            response['status'] = state
        elif operation == 'issue':
            check(state == 'ACTIVE' and HEX.fullmatch(body['container_id']))
            response.update(self.issue(db, run, case, body['container_id']))
        elif operation == 'revoke_identity':
            check(HEX.fullmatch(body['fingerprint']))
            check(db.execute('UPDATE certs SET revoked=1 WHERE run=? AND case_id=? AND fingerprint=?',
                             (run, case, body['fingerprint'])).rowcount == 1)
        return response

    def issue(self, db, run, case, container):
        ca = x509.load_pem_x509_certificate(self.tls['ca'].encode())
        issuer = serialization.load_pem_private_key(self.tls['issuer_key'].encode(), password=None)
        leaf, key = certificate('WS01 Runtime', issuer=ca, signing_key=issuer)
        fingerprint = leaf.fingerprint(hashes.SHA256()).hex()
        generation = db.execute('SELECT coalesce(max(generation),0)+1 FROM certs WHERE run=? AND case_id=?',
                                (run, case)).fetchone()[0]
        db.execute('UPDATE certs SET revoked=1 WHERE run=? AND case_id=?', (run, case))
        db.execute('INSERT INTO certs VALUES(?,?,?,?,?,?,0)',
                   (fingerprint, run, case, container, generation, int(leaf.not_valid_after_utc.timestamp())))
        return dict(fingerprint=fingerprint, generation=generation, container_id=container,
                    certificate=pem_cert(leaf), private_key=pem_key(key), trust=self.tls['ca'])

    def runtime(self, db, fingerprint, operation, body, details, scope):
        check(operation == 'password' and body == {})
        row = db.execute("""
            SELECT c.run,c.case_id,credential_id,owner,state,material,t.container
              FROM certs AS t JOIN cases AS c USING(run,case_id)
             WHERE fingerprint=? AND NOT revoked AND expiry>?
        """, (fingerprint, int(time.time()))).fetchone()
        check(row is not None)
        run, case, identity, owner, state, blob, container = row
        details[:] = [run, case, identity]
        check(state == 'ACTIVE' and owner in self.grants.get(run, ()))
        self.guard_recovery(scope, run, operation, case, identity, container)
        return dict(run=run, case_id=case, credential_id=identity, status=state,
                    password=self.open(blob, [1, run, case, identity, owner, 'postgres'])['password'])
