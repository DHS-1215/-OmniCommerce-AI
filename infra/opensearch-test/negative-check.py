"""Run negative checks against the isolated Compose target only."""
import http.client
import ssl
import sys

mode = sys.argv[1]
context = ssl.create_default_context(cafile="/run/ws01/public/ca.pem")
if mode == "permission":
    context.load_cert_chain("/run/ws01/health/health.pem", "/run/ws01/health/health-key.pem")
    connection = http.client.HTTPSConnection("opensearch", 9200, context=context, timeout=10)
    connection.request("GET", "/_plugins/_security/api/internalusers")
    response = connection.getresponse()
    if response.status != 403:
        raise SystemExit("HEALTH_MANAGEMENT_CHECK_FAILED status=" + str(response.status))
    print("HEALTH_MANAGEMENT_DENIED_403")
elif mode == "wrongcert":
    context.load_cert_chain("/run/ws01/wrong/wrong.pem", "/run/ws01/wrong/wrong-key.pem")
    connection = http.client.HTTPSConnection("opensearch", 9200, context=context, timeout=10)
    try:
        connection.request("GET", "/_cluster/health")
        response = connection.getresponse()
        raise SystemExit("WRONG_CERT_NOT_TLS_REJECTED status=" + str(response.status))
    except ssl.SSLError:
        print("UNTRUSTED_CLIENT_CERT_REJECTED")
else:
    raise SystemExit("INVALID_CHECK")
