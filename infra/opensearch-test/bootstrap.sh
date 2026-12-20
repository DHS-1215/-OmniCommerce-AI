#!/bin/sh
set -eu
case "${WS01_RUN_ID:-}" in ws01os????????????) ;; *) echo 'Invalid run identity' >&2; exit 1;; esac
case "$WS01_RUN_ID" in *[!a-z0-9]*) echo 'Invalid run identity' >&2; exit 1;; esac
state=/run/ws01/state
attempt="$state/initialization-attempt"
test -d "$state" || { echo 'Missing run state directory' >&2; exit 1; }
test ! -e "$attempt" || { echo 'Initialization already attempted; refusing reload' >&2; exit 1; }
# Host must attest the container/network/new volume before this entry point.
# The probe checks the same TLS connection, admin identity and cluster name.
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/run/ws01 python3 - <<'PY'
import security_index
result = security_index.observe()
print('security_index=' + result['index'])
if result['index'] != 'ABSENT':
    raise SystemExit('Security index absence is not established')
PY
# Exclusive creation is the durable once-only gate. Any interruption or error
# after this point requires investigation; the marker is never removed here.
( set -C; printf 'run=%s\n' "$WS01_RUN_ID" > "$attempt" ) || { echo 'Initialization already claimed' >&2; exit 1; }
echo 'Initialization intent recorded; running securityadmin once.'
exec /usr/share/opensearch/plugins/opensearch-security/tools/securityadmin.sh \
  -h opensearch -p 9200 -cn ws01-opensearch-test -ff \
  -cacert /run/ws01/public/ca.pem \
  -cert /run/ws01/admin/admin.pem -key /run/ws01/admin/admin-key.pem \
  -cd /run/ws01/security/
