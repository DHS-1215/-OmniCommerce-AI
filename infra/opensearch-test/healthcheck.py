"""Candidate probe for a future isolated test-side runner; not wired to Compose.

Requires Python 3, a read-only health-only certificate mount, and the test CA.
It has no admin certificate, password, URL or target override. Do not run against
an unverified network: the controller must attest the target and resource first.
"""
import http.client
import json
import socket
import ssl
import sys

HOST = "opensearch"
PORT = 9200
CA = "/run/ws01/public/ca.pem"
CERT = "/run/ws01/health/health.pem"
KEY = "/run/ws01/health/health-key.pem"
EXPECTED_CLUSTER = "ws01-opensearch-test"


def fail(stage):
    print(stage, file=sys.stderr)
    raise SystemExit(1)


def get_json(path, context):
    connection = http.client.HTTPSConnection(HOST, PORT, context=context, timeout=3)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status in (401, 403):
            fail("AUTHENTICATION_OR_AUTHORIZATION_FAILED")
        if response.status != 200:
            fail("SECURITY_OR_SERVICE_NOT_READY")
        body = response.read(65537)
        if len(body) > 65536:
            fail("RESPONSE_TOO_LARGE")
        result = json.loads(body)
        if not isinstance(result, dict):
            fail("INVALID_RESPONSE")
        return result
    except ssl.SSLError:
        fail("TLS_VERIFICATION_FAILED")
    except (OSError, http.client.HTTPException, ValueError):
        fail("HTTPS_OR_JSON_FAILURE")
    finally:
        connection.close()


def main():
    try:
        with socket.create_connection((HOST, PORT), timeout=2):
            pass
    except OSError:
        fail("TCP_UNREACHABLE")
    try:
        context = ssl.create_default_context(cafile=CA)
        context.load_cert_chain(CERT, KEY)
    except (OSError, ssl.SSLError):
        fail("HEALTH_CREDENTIALS_UNAVAILABLE")
    # A successful response requires CA and hostname verification plus client
    # certificate authentication; identity/role assertions fail closed.
    identity = get_json("/_plugins/_security/authinfo", context)
    roles = identity.get("roles")
    if identity.get("user_name") != "ws01-health" or not isinstance(roles, list) or set(roles) != {"ws01_health"}:
        fail("HEALTH_IDENTITY_MISMATCH")
    health = get_json("/_cluster/health", context)
    if health.get("cluster_name") != EXPECTED_CLUSTER:
        fail("CLUSTER_IDENTITY_MISMATCH")
    if health.get("status") not in {"green", "yellow"}:
        fail("CLUSTER_NOT_READY")
    print("READY")


if __name__ == "__main__":
    main()
