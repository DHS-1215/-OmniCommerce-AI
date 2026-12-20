"""Request the one approved Run grant from the authenticated local Broker."""
import json
import sys

from secret_broker_windows import GRANT_REQUEST, PIPE, PipeTransport

OWNER = 'S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336'


def main():
    try:
        reply = PipeTransport(PIPE, OWNER).exchange('ADD_RUN_GRANT', GRANT_REQUEST)
        if reply != {'status': 'GRANTED', **GRANT_REQUEST}:
            raise RuntimeError('GRANT_REFUSED')
    except Exception:
        print('GRANT_REFUSED_OR_UNAVAILABLE', file=sys.stderr)
        return 1
    print('GRANT_CONFIRMED', GRANT_REQUEST['run'])
    return 0


def status():
    try:
        reply = PipeTransport(PIPE, OWNER).exchange('GET_RUN_GRANT_STATUS', GRANT_REQUEST)
        fields = {'disk_exact', 'memory_exact', 'disk_present', 'memory_present',
                  'authorizer_grant_present', 'authorizer_disk_grant_present',
                  'case_a_exists', 'case_a_same_owner', 'case_a_revoked'}
        if (reply.get('status') != 'OK' or set(reply) != fields | {'status', 'historical_case_reached'}
                or any(type(reply[key]) is not bool for key in fields)
                or type(reply['historical_case_reached']) not in (bool, type(None))):
            raise RuntimeError('GRANT_STATUS_UNAVAILABLE')
    except Exception:
        print('GRANT_STATUS_UNAVAILABLE', file=sys.stderr)
        return 1
    print(json.dumps(reply, sort_keys=True))
    return 0


if __name__ == '__main__':
    if sys.argv[1:] not in ([], ['--status']):
        raise SystemExit('Unsupported invocation')
    raise SystemExit(status() if sys.argv[1:] else main())
