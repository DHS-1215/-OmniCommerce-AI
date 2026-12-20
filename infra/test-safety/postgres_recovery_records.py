"""Protected PostgreSQL recovery enrollment, journal integrity and review records."""
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import secrets
from types import MappingProxyType

import gate


# Reviewed fixed bindings; CLI input cannot create either kind of approval.
# Enrollment key: (run, engine, container, manifest_sha256).
ENROLLMENTS = MappingProxyType({})
# Review key: (run, engine, container, manifest_sha256, recovery_id, journal_row_sha256).
REVIEWS = MappingProxyType({})
IDENTIFIER = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
HEX = re.compile(r'[a-f0-9]{64}')
CLUSTER = re.compile(r'[1-9][0-9]{0,19}:[1-9][0-9]{0,9}')
DOCKER_TIME = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z')
BINDING = ('run', 'engine', 'container', 'manifest_sha256')
REVIEW_FIELDS = {'decision', 'reviewer', 'approval', 'basis', 'evidence_sha256',
                 'approved_at', 'observed_boot', 'replacement_recovery_id'}
DECISIONS = {'CLOSED_NOT_DISPATCHED', 'DISPATCH_CONFIRMED', 'QUARANTINED_UNRESOLVED'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def decode(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate field')
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError('invalid constant')

    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid_constant)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def text(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable()


def moment(value, *, docker=False):
    gate.require(isinstance(value, str) and (not docker or DOCKER_TIME.fullmatch(value)),
                 'PG_RECOVERY_TIME_INVALID')
    try:
        normalized = re.sub(r'(\.\d{6})\d+(?=Z$)', r'\1', value) if docker else value
        parsed = datetime.fromisoformat(normalized.replace('Z', '+00:00'))
    except ValueError:
        raise gate.Refused('PG_RECOVERY_TIME_INVALID') from None
    gate.require(parsed.utcoffset() == timezone.utc.utcoffset(None), 'PG_RECOVERY_TIME_INVALID')
    return parsed


def docker_order(value):
    moment(value, docker=True)
    whole, _, fraction = value[:-1].partition('.')
    return whole, fraction.ljust(9, '0')


def managed(run):
    return any(key[0] == run for key in ENROLLMENTS)


def binding_tuple(value):
    return tuple(value[key] for key in BINDING)


def valid_binding(value, run):
    return (type(value) is dict and value.get('run') == run and text(value.get('engine')) and
            matches(HEX, value.get('container')) and matches(HEX, value.get('manifest_sha256')))


def validate_row(row, binding):
    fields = set(BINDING) | {
        'version', 'context', 'recovery_id', 'baseline_case', 'expected_cluster',
        'authorization', 'before', 'started_at', 'phase', 'dispatch',
    }
    gate.require(valid_binding(row, binding['run']) and binding_tuple(row) == binding_tuple(binding) and
                 type(row.get('version')) is int and row['version'] == 1 and
                 row.get('context') == 'desktop-linux' and matches(IDENTIFIER, row.get('recovery_id')) and
                 matches(IDENTIFIER, row.get('baseline_case')) and matches(CLUSTER, row.get('expected_cluster')) and
                 text(row.get('authorization')), 'PG_RECOVERY_ROW_INVALID')
    phase = row.get('phase')
    dispatch = {'INTENT': 'not_sent', 'DISPATCHING': 'unknown',
                'DISPATCH_RETURNED': 'returned', 'VERIFIED': 'start_observed'}
    gate.require(isinstance(phase, str) and phase in dispatch and row.get('dispatch') == dispatch[phase],
                 'PG_RECOVERY_ROW_INVALID')
    before = row.get('before')
    gate.require(type(before) is dict and set(before) == {'Status', 'ExitCode', 'StartedAt', 'FinishedAt'} and
                 before['Status'] == 'exited' and type(before['ExitCode']) is int and before['ExitCode'] >= 0,
                 'PG_RECOVERY_ROW_INVALID')
    # Auditing a stored record must also prove it used the authorization for
    # this exact binding and exit, even when no recovery command is running.
    from postgres_recovery import approval
    gate.require(row['authorization'] == approval(row, before, clean=True),
                 'PG_RECOVERY_APPROVAL_CHANGED')
    start = moment(row.get('started_at'))
    stopped = moment(before['FinishedAt'], docker=True)
    gate.require(docker_order(before['StartedAt']) < docker_order(before['FinishedAt']) and stopped <= start,
                 'PG_RECOVERY_TIME_INVALID')
    if phase != 'INTENT':
        fields |= {'dispatch_at', 'dispatch_intent_sha256'}
        intent = moment(row.get('dispatch_at'))
        gate.require(start <= intent and row.get('dispatch_intent_sha256') ==
                     digest(encoded(dispatch_intent(row))), 'PG_RECOVERY_INTENT_INVALID')
    if phase in ('DISPATCH_RETURNED', 'VERIFIED') and 'dispatch_returned_at' in row:
        fields.add('dispatch_returned_at')
        returned = moment(row['dispatch_returned_at'])
        gate.require(intent <= returned, 'PG_RECOVERY_TIME_INVALID')
    elif phase == 'DISPATCH_RETURNED':
        raise gate.Refused('PG_RECOVERY_ROW_INVALID')
    if phase != 'INTENT' and 'last_checked_at' in row:
        fields |= {'last_checked_at', 'last_verification_error', 'last_health'}
        gate.require(intent <= moment(row['last_checked_at']) and text(row.get('last_verification_error')) and
                     row.get('last_health') in ('starting', 'healthy', 'unhealthy', None),
                     'PG_RECOVERY_ROW_INVALID')
    if phase == 'VERIFIED':
        fields |= {'health', 'cluster', 'system_identifier', 'control_database_oid',
                   'verified_started_at', 'completed_at', 'verification'}
        completed = moment(row.get('completed_at'))
        boot = moment(row.get('verified_started_at'), docker=True)
        system, oid = row['expected_cluster'].split(':')
        gate.require(row.get('health') == 'healthy' and row.get('verification') == 'IDENTITY_MATCHED' and
                     row.get('cluster') == row['expected_cluster'] and row.get('system_identifier') == system and
                     type(row.get('control_database_oid')) is int and row['control_database_oid'] == int(oid) and
                     docker_order(row['verified_started_at']) > docker_order(before['FinishedAt']) and
                     intent <= boot <= completed and
                     ('dispatch_returned_at' not in row or returned <= completed) and
                     ('last_checked_at' not in row or moment(row['last_checked_at']) <= completed),
                     'PG_RECOVERY_VERIFICATION_INVALID')
    gate.require(set(row) == fields, 'PG_RECOVERY_ROW_INVALID')


def dispatch_intent(row):
    keys = set(BINDING) | {'version', 'context', 'recovery_id', 'baseline_case', 'expected_cluster',
                           'authorization', 'before', 'started_at', 'dispatch_at'}
    gate.require(keys <= row.keys(), 'PG_RECOVERY_INTENT_INVALID')
    return dict({key: row[key] for key in keys}, phase='DISPATCHING', dispatch='unknown')


class Journal:
    """All access is under the physical Run lock. Index/file mismatch stays closed."""

    def __init__(self, store, run):
        from postgres_coordination import approved

        gate.require(matches(gate.RUN, run), 'RUN_ID_INVALID')
        self.coordination = approved(run)
        gate.require(store is None or self.coordination.root != store.root and
                     store.root not in self.coordination.root.parents, 'PG_COORDINATION_ROOT_INVALID')
        self.root, self.run = self.coordination.root, run
        self.legacy_root = store.root if store is not None else None
        self.path = self.root / (run + '.postgres-recoveries.json')
        self.index = self.root / (run + '.postgres-recovery-control.json')

    def read(self, path, error):
        from postgres_coordination import read

        try:
            data = read(self.coordination, path)
            return decode(data), digest(data)
        except (OSError, ValueError):
            raise gate.Refused(error) from None

    def write(self, path, value, *, new=False):
        from postgres_coordination import publish

        data = encoded(value)
        publish(self.coordination, path, data, new=new)
        return digest(data)

    def anchors(self):
        return sorted(self.root.glob(self.run + '.recovery-anchor-*.json'))

    def anchor_path(self, sequence):
        return self.root / (f'{self.run}.recovery-anchor-{sequence:012}.json')

    def verify_anchors(self, index, index_sha):
        previous = None
        anchors = self.anchors()
        gate.require(anchors and len(anchors) == index['sequence'], 'PG_RECOVERY_ANCHOR_MISSING_OR_ROLLED_BACK')
        for sequence, path in enumerate(anchors, 1):
            gate.require(path == self.anchor_path(sequence), 'PG_RECOVERY_ANCHOR_SEQUENCE_INVALID')
            row, current = self.read(path, 'PG_RECOVERY_ANCHOR_UNAVAILABLE')
            gate.require(type(row) is dict and set(row) ==
                         {'version', 'run', 'sequence', 'previous', 'index_sha256'} and
                         type(row['version']) is int and row['version'] == 1 and row['run'] == self.run and
                         type(row['sequence']) is int and row['sequence'] == sequence and
                         row['previous'] == previous and matches(HEX, row['index_sha256']),
                         'PG_RECOVERY_ANCHOR_INVALID')
            previous = current
        gate.require(row['index_sha256'] == index_sha, 'PG_RECOVERY_ANCHOR_INDEX_MISMATCH')
        return previous

    def commit_index(self, index):
        index['sequence'] += 1
        index_sha = self.write(self.index, index)
        sequence = index['sequence']
        self.anchor_tip = self.write(self.anchor_path(sequence), dict(
            version=1, run=self.run, sequence=sequence, previous=self.anchor_tip, index_sha256=index_sha,
        ), new=True)

    def enroll(self, binding):
        gate.require(valid_binding(binding, self.run) and set(binding) == set(BINDING),
                     'PG_RECOVERY_ENROLLMENT_INVALID')
        approval = ENROLLMENTS.get(binding_tuple(binding))
        gate.require(text(approval), 'PG_RECOVERY_ENROLLMENT_NOT_APPROVED')
        if self.legacy_root is not None:
            gate.require(not any(os.path.lexists(self.legacy_root / path.name)
                                 for path in (self.index, self.path)) and
                         not any(self.legacy_root.glob(self.run + '.postgres-recovery.*.json')),
                         'PG_RECOVERY_LEGACY_RECORD_REQUIRES_REVIEW')
        gate.require(not any(os.path.lexists(path) for path in (self.index, self.path)) and
                     not self.artifacts() and not self.anchors(),
                     'PG_RECOVERY_EXISTING_STATE_REQUIRES_REVIEW')
        hashed = self.write(self.path, {'version': 1, 'rows': []})
        self.anchor_tip = None
        self.commit_index(dict(version=1, binding=binding, enrollment=approval, journal_sha256=hashed,
                               reviews={}, intents={}, sequence=0, handoff=None))

    def artifacts(self):
        return {path.name for path in self.root.glob(self.run + '.postgres-recovery.*.json')}

    def load(self):
        index, index_sha = self.read(self.index, 'PG_RECOVERY_CONTROL_UNAVAILABLE')
        gate.require(type(index) is dict and set(index) ==
                     {'version', 'binding', 'enrollment', 'journal_sha256', 'reviews', 'intents',
                      'sequence', 'handoff'} and
                     type(index['version']) is int and index['version'] == 1 and
                     type(index['sequence']) is int and index['sequence'] > 0 and
                     valid_binding(index['binding'], self.run) and set(index['binding']) == set(BINDING) and
                     text(index['enrollment']) and ENROLLMENTS.get(binding_tuple(index['binding'])) ==
                     index['enrollment'] and type(index['reviews']) is dict and type(index['intents']) is dict,
                     'PG_RECOVERY_CONTROL_INVALID')
        self.anchor_tip = self.verify_anchors(index, index_sha)
        handoff = index['handoff']
        gate.require(handoff is None or type(handoff) is dict and
                     set(handoff) == {'id', 'case', 'credential', 'container'} and
                     matches(IDENTIFIER, handoff['id']) and matches(IDENTIFIER, handoff['case']) and
                     matches(re.compile(r'[a-f0-9]{32}'), handoff['credential']) and
                     matches(HEX, handoff['container']), 'PG_RECOVERY_HANDOFF_INVALID')
        document, hashed = self.read(self.path, 'PG_RECOVERY_JOURNAL_UNAVAILABLE')
        gate.require(hashed == index['journal_sha256'] and type(document) is dict and
                     set(document) == {'version', 'rows'} and type(document['version']) is int and
                     document['version'] == 1 and type(document['rows']) is list, 'PG_RECOVERY_JOURNAL_INVALID')
        rows = document['rows']
        for row in rows:
            validate_row(row, index['binding'])
        ids = {row['recovery_id'] for row in rows}
        gate.require(len(ids) == len(rows) and set(index['reviews']) <= ids and set(index['intents']) ==
                     {row['recovery_id'] for row in rows if row['phase'] != 'INTENT'}, 'PG_RECOVERY_INDEX_MISMATCH')
        files = set()
        reviews = {}
        for row in rows:
            key = row['recovery_id']
            if key in index['intents']:
                path = self.artifact('intent', key)
                files.add(path.name)
                intent, sha = self.read(path, 'PG_RECOVERY_INTENT_UNAVAILABLE')
                gate.require(sha == index['intents'][key] == row['dispatch_intent_sha256'] and
                             intent == dispatch_intent(row), 'PG_RECOVERY_INTENT_INVALID')
            if key in index['reviews']:
                path = self.artifact('review', key)
                files.add(path.name)
                review, sha = self.read(path, 'PG_RECOVERY_REVIEW_UNAVAILABLE')
                gate.require(sha == index['reviews'][key] and type(review) is dict and
                             set(review) == {'version', 'binding', 'recovery_id', 'intent_sha256', 'approval'} and
                             type(review['version']) is int and review['version'] == 1 and
                             review['binding'] == index['binding'] and review['recovery_id'] == key and
                             review['intent_sha256'] == row.get('dispatch_intent_sha256'),
                             'PG_RECOVERY_REVIEW_INVALID')
                approval = self.review_approval(index['binding'], row)
                gate.require(review['approval'] == approval and
                             (row['phase'] == 'DISPATCHING' or
                              (row['phase'] == 'VERIFIED' and approval['decision'] == 'DISPATCH_CONFIRMED' and
                               approval['observed_boot'] == row['verified_started_at'])),
                             'PG_RECOVERY_REVIEW_INVALID')
                reviews[key] = approval
            if row['phase'] == 'VERIFIED' and 'dispatch_returned_at' not in row:
                gate.require(reviews.get(key, {}).get('decision') == 'DISPATCH_CONFIRMED',
                             'PG_RECOVERY_VERIFICATION_INVALID')
        gate.require(files == self.artifacts() and all(
            row['phase'] == 'VERIFIED' or
            reviews.get(row['recovery_id'], {}).get('decision') == 'CLOSED_NOT_DISPATCHED'
            for row in rows[:-1]), 'PG_RECOVERY_INDEX_MISMATCH')
        self.control, self.reviews = index, reviews
        return rows

    def begin_handoff(self, case, credential, container):
        rows = self.load()
        gate.require(rows and rows[-1]['phase'] == 'VERIFIED' and self.control['handoff'] is None,
                     'PG_RECOVERY_HANDOFF_UNAVAILABLE')
        gate.require(matches(IDENTIFIER, case) and matches(re.compile(r'[a-f0-9]{32}'), credential) and
                     matches(HEX, container), 'PG_RECOVERY_HANDOFF_INVALID')
        reservation = dict(id=secrets.token_hex(16), case=case, credential=credential, container=container)
        self.control['handoff'] = reservation
        self.commit_index(self.control)
        return reservation

    def finish_handoff(self, reservation):
        self.load()
        gate.require(self.control['handoff'] == reservation, 'PG_RECOVERY_HANDOFF_CHANGED')
        self.control['handoff'] = None
        self.commit_index(self.control)

    def artifact(self, kind, key):
        return self.root / (self.run + '.postgres-recovery.' + kind + '.' + key + '.json')

    def save(self, rows):
        index = self.control
        for row in rows:
            validate_row(row, index['binding'])
            key = row['recovery_id']
            if row['phase'] == 'DISPATCHING' and key not in index['intents']:
                path = self.artifact('intent', key)
                gate.require(not os.path.lexists(path), 'PG_RECOVERY_ARTIFACT_EXISTS')
                index['intents'][key] = self.write(path, dispatch_intent(row), new=True)
        index['journal_sha256'] = self.write(self.path, {'version': 1, 'rows': rows})
        self.commit_index(index)

    @staticmethod
    def review_approval(binding, row):
        approved = REVIEWS.get((*binding_tuple(binding), row['recovery_id'], row.get('dispatch_intent_sha256')))
        gate.require(type(approved) is dict and set(approved) == REVIEW_FIELDS,
                     'PG_RECOVERY_REVIEW_NOT_APPROVED')
        gate.require(isinstance(approved['decision'], str) and approved['decision'] in DECISIONS and
                     all(text(approved[k]) for k in ('reviewer', 'approval', 'basis')) and
                     matches(HEX, approved['evidence_sha256']) and moment(approved['approved_at']) >=
                     moment(row['dispatch_at']), 'PG_RECOVERY_REVIEW_INVALID')
        if approved['decision'] == 'DISPATCH_CONFIRMED':
            gate.require(docker_order(approved['observed_boot']) > docker_order(row['before']['FinishedAt']),
                         'PG_RECOVERY_REVIEW_INVALID')
        else:
            gate.require(approved['observed_boot'] is None, 'PG_RECOVERY_REVIEW_INVALID')
        if approved['decision'] == 'CLOSED_NOT_DISPATCHED':
            gate.require(matches(IDENTIFIER, approved['replacement_recovery_id']) and
                         approved['replacement_recovery_id'] != row['recovery_id'], 'PG_RECOVERY_REVIEW_INVALID')
        else:
            gate.require(approved['replacement_recovery_id'] is None, 'PG_RECOVERY_REVIEW_INVALID')
        return approved

    def review(self, rows, state):
        gate.require(bool(rows), 'PG_RECOVERY_REVIEW_NOT_PENDING')
        row, index = rows[-1], self.control
        key = row['recovery_id']
        approved = self.review_approval(index['binding'], row)
        if key in self.reviews:
            return self.reviews[key]
        gate.require(row['phase'] == 'DISPATCHING', 'PG_RECOVERY_REVIEW_NOT_PENDING')
        if approved['decision'] == 'CLOSED_NOT_DISPATCHED':
            gate.require(all(state.get(k) == v for k, v in row['before'].items()),
                         'PG_RECOVERY_REVIEW_STATE_CHANGED')
        elif approved['decision'] == 'DISPATCH_CONFIRMED':
            gate.require(state.get('Status') == 'running' and state.get('StartedAt') == approved['observed_boot'],
                         'PG_RECOVERY_REVIEW_STATE_CHANGED')
        path = self.artifact('review', key)
        gate.require(not os.path.lexists(path), 'PG_RECOVERY_ARTIFACT_EXISTS')
        index['reviews'][key] = self.write(path, dict(version=1, binding=index['binding'], recovery_id=key,
                                                     intent_sha256=row['dispatch_intent_sha256'], approval=approved),
                                           new=True)
        self.commit_index(index)
        return approved
