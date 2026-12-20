"""Bounded one-request mTLS streams, with keys loaded directly from memory."""
import asyncio
from contextlib import ExitStack
import json
import hashlib
import ipaddress
import select
import socket
import time

from OpenSSL import SSL, crypto
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from secret_broker import LIMIT, check, encoded


def context(material, *, server):
    tls = SSL.Context(SSL.TLS_SERVER_METHOD if server else SSL.TLS_CLIENT_METHOD)
    tls.set_min_proto_version(SSL.TLS1_2_VERSION)
    tls.set_options(SSL.OP_NO_TICKET)
    tls.set_session_cache_mode(SSL.SESS_CACHE_OFF)
    trust = material['ca' if server else 'trust']
    tls.get_cert_store().add_cert(crypto.load_certificate(crypto.FILETYPE_PEM, trust.encode()))
    tls.use_certificate(x509.load_pem_x509_certificate(material['certificate'].encode()))
    tls.use_privatekey(serialization.load_pem_private_key(material['private_key'].encode(), None))
    tls.check_privatekey()
    tls.set_verify(SSL.VERIFY_PEER | (SSL.VERIFY_FAIL_IF_NO_PEER_CERT if server else 0),
                   lambda connection, cert, error, depth, ok: ok)
    return tls


def timed(call, sock, deadline, *args):
    while True:
        try:
            return call(*args)
        except (SSL.WantReadError, SSL.WantWriteError) as error:
            read = isinstance(error, SSL.WantReadError)
            pending = select.select([sock] if read else [], [] if read else [sock], [],
                                    max(0, deadline - time.monotonic()))
            if not any(pending):
                raise TimeoutError from None


def recv(conn, sock, deadline):
    data = bytearray()
    while b'\n' not in data:
        piece = timed(conn.recv, sock, deadline, min(4096, LIMIT + 1 - len(data)))
        check(bool(piece))
        data.extend(piece)
        check(len(data) <= LIMIT)
    check(data.endswith(b'\n') and data.count(b'\n') == 1)
    return json.loads(data)


def request_fields(message):
    check(type(message) is dict and set(message) == {'operation', 'body'} and
          type(message['operation']) is str and type(message['body']) is dict)
    return message['operation'], message['body']


def serve_tls(listener, registry, stop, tls):
    listener.settimeout(.25)
    while not stop.is_set():
        try:
            sock, _ = listener.accept()
        except TimeoutError:
            continue
        with sock:
            sock.setblocking(False)
            conn = SSL.Connection(tls, sock)
            conn.set_accept_state()
            deadline = time.monotonic() + 2
            try:
                timed(conn.do_handshake, sock, deadline)
                operation, body = request_fields(recv(conn, sock, deadline))
                peer = conn.get_peer_certificate(as_cryptography=True)
                fingerprint = hashlib.sha256(peer.public_bytes(serialization.Encoding.DER)).hexdigest()
                # Every connection carries one request. Revocation and delivery
                # serialize, and the connection closes before the next request.
                with registry.transport_delivery(fingerprint, body, runtime=True), ExitStack() as scope:
                    response = registry.dispatch(fingerprint, operation, body, runtime=True, delivery_scope=scope)
                    timed(conn.sendall, sock, deadline, encoded(response) + b'\n')
            except Exception:
                continue


def check_endpoint(peer, expected):
    san = peer.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    try:
        ip = ipaddress.ip_address(expected)
    except ValueError:
        check(expected.lower() in [name.lower() for name in san.get_values_for_type(x509.DNSName)])
    else:
        check(ip in san.get_values_for_type(x509.IPAddress))


class RuntimeTransport:
    def __init__(self, endpoint, server_name, material):
        self.endpoint = endpoint
        self.server_name = server_name
        self.tls = context(material, server=False)

    async def __call__(self, operation, body):
        return await asyncio.to_thread(self.exchange, operation, body)

    def exchange(self, operation, body):
        with socket.create_connection(self.endpoint, timeout=2) as sock:
            sock.setblocking(False)
            deadline = time.monotonic() + 2
            conn = SSL.Connection(self.tls, sock)
            conn.set_connect_state()
            timed(conn.do_handshake, sock, deadline)
            check_endpoint(conn.get_peer_certificate(as_cryptography=True), self.server_name)
            timed(conn.sendall, sock, deadline, encoded(dict(operation=operation, body=body)) + b'\n')
            return recv(conn, sock, deadline)
