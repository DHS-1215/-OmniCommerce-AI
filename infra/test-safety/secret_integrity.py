"""Secret HMAC primitive; key storage and execution gates are not implemented.

The caller is responsible for a separately protected key, trusted file access,
ACL checks, and binding verified bytes to the eventual consumer. This module
does not read files, persist secrets, or make a runtime security claim.
"""
import hashlib
import hmac
import re


class IntegrityRefused(Exception):
    pass


_PURPOSES = {
    'redis': frozenset({'acl', 'health_password', 'runtime_password'}),
    'postgres': frozenset({'bootstrap_password'}),
    'qdrant': frozenset({'api_key'}),
    'minio': frozenset({'root_user', 'root_password'}),
}
_RUN = re.compile(r'ws01st[0-9a-f]{24}\Z')
_KEY_ID = re.compile(r'[A-Za-z0-9_.-]{1,64}\Z')
_TAG = re.compile(r'[0-9a-f]{64}\Z')


def secret_tag(key, key_id, run, service, purpose, content):
    """Return a domain-separated HMAC for caller-provided bytes only."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise IntegrityRefused('HMAC_KEY_UNKNOWN')
    if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
        raise IntegrityRefused('HMAC_KEY_ID_INVALID')
    if not isinstance(run, str) or not _RUN.fullmatch(run):
        raise IntegrityRefused('HMAC_RUN_INVALID')
    if not isinstance(service, str) or service not in _PURPOSES or not isinstance(purpose, str) or purpose not in _PURPOSES[service]:
        raise IntegrityRefused('HMAC_PURPOSE_INVALID')
    if not isinstance(content, bytes) or not content:
        raise IntegrityRefused('SECRET_CONTENT_UNKNOWN')
    parts = (b'ws01-secret-integrity-v1', key_id.encode('ascii'), run.encode('ascii'),
             service.encode('ascii'), purpose.encode('ascii'), content)
    mac = hmac.new(key, digestmod=hashlib.sha256)
    for part in parts:
        mac.update(len(part).to_bytes(8, 'big'))
        mac.update(part)
    return mac.hexdigest()


def verify_secret_tag(expected, key, key_id, run, service, purpose, content):
    if not isinstance(expected, str) or not _TAG.fullmatch(expected):
        raise IntegrityRefused('HMAC_TAG_UNKNOWN')
    actual = secret_tag(key, key_id, run, service, purpose, content)
    if not hmac.compare_digest(expected, actual):
        raise IntegrityRefused('HMAC_MISMATCH')
