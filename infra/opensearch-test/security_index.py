"""Candidate security-index observation for a future isolated bootstrap runner.

This module is not called by bootstrap.sh and is not an authorization gate.
Do not run without a separately attested test container, volume, network and
test-only admin certificate. All uncertain responses are UNKNOWN.
"""
import http.client
import json
import ssl

HOST = "opensearch"
PORT = 9200
EXPECTED_CLUSTER = "ws01-opensearch-test"
EXPECTED_ADMIN = "CN=ws01-admin,O=OmniCommerce-Test"
CA = "/run/ws01/public/ca.pem"
CERT = "/run/ws01/admin/admin.pem"
KEY = "/run/ws01/admin/admin-key.pem"


def classify_index_status(status):
    return {200: "PRESENT", 404: "ABSENT"}.get(status, "UNKNOWN")


def observe():
    """Check mTLS admin, cluster and index over a single verified connection.

    A 404 is classified only after the same TLS connection establishes admin
    and cluster identity. This still does not attest Docker volume ownership,
    freshness, absence of concurrent writers, or authorization to initialize.
    """
    unknown = {"index": "UNKNOWN", "cluster_uuid": None}
    connection = None
    try:
        context = ssl.create_default_context(cafile=CA)
        context.load_cert_chain(CERT, KEY)
        connection = http.client.HTTPSConnection(HOST, PORT, context=context, timeout=5)
        connection.connect()
        sock = connection.sock

        def request(method, path):
            if connection.sock is not sock or sock is None:
                raise OSError("connection changed")
            connection.request(method, path, headers={"Accept": "application/json"})
            response = connection.getresponse()
            body = response.read(65537)
            if len(body) > 65536 or connection.sock is not sock:
                raise OSError("invalid response or connection changed")
            return response.status, body

        status, body = request("GET", "/_plugins/_security/whoami")
        if status != 200:
            return unknown
        identity = json.loads(body)
        if not isinstance(identity, dict) or identity.get("is_admin") is not True or identity.get("dn") != EXPECTED_ADMIN:
            return unknown
        status, body = request("GET", "/")
        if status != 200:
            return unknown
        cluster = json.loads(body)
        if not isinstance(cluster, dict) or cluster.get("cluster_name") != EXPECTED_CLUSTER:
            return unknown
        version = cluster.get("version")
        cluster_uuid = cluster.get("cluster_uuid")
        if not isinstance(version, dict) or version.get("number") != "2.11.1" or not isinstance(cluster_uuid, str) or cluster_uuid in ("", "_na_"):
            return unknown
        status, _ = request("HEAD", "/.opendistro_security")
        return {"index": classify_index_status(status), "cluster_uuid": cluster_uuid}
    except (OSError, ssl.SSLError, http.client.HTTPException, ValueError, TypeError):
        return unknown
    finally:
        if connection is not None:
            connection.close()
