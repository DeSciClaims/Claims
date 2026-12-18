"""Owner-pinned recovery of exact failed requests; original evidence is immutable.

Only internal request metadata changes. DSPy's instructions, payload, route and
wire schema remain identical. Successful case caches retain their original IDs.
Failed case caches that depend on an authorized request use a separate head.
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat

from .remote import RemoteStore
from .store import canonical, sha

KIND = 'claims_scientific_technical_recovery_v1'


def digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


@lru_cache(maxsize=2)
def _read(path, expected):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022
                or info.st_uid not in {0, os.geteuid()} or info.st_size > 1_000_000):
            raise ValueError('Unsafe technical recovery record')
        with os.fdopen(os.dup(fd), 'rb') as stream:
            raw = stream.read()
    finally:
        os.close(fd)
    return _decode(raw, expected)


def _decode(raw, expected):
    if not digest(expected) or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Technical recovery hash mismatch')
    record = json.loads(raw)
    required = {'kind', 'round_id', 'configuration_sha256', 'rules_revision',
        'approved_by', 'approved_at', 'reason', 'incident_metadata_sha256',
        'request_keys', 'papers'}
    if set(record) != required or record['kind'] != KIND:
        raise ValueError('Invalid technical recovery record')
    keys = record['request_keys']
    if (not isinstance(keys, list) or not keys or len(keys) != len(set(keys))
            or any(not digest(k) for k in keys)
            or not digest(record['configuration_sha256'])
            or not digest(record['incident_metadata_sha256'])):
        raise ValueError('Invalid technical recovery request scope')
    scopes = set()
    for paper in record['papers']:
        if (set(paper) != {'stage', 'paper_id', 'predecessor_receipt_sha256'}
                or paper['stage'] not in {'prescreen', 'screen', 'final'}
                or not isinstance(paper['paper_id'], str) or not paper['paper_id']
                or (paper['predecessor_receipt_sha256'] is not None
                    and not digest(paper['predecessor_receipt_sha256']))):
            raise ValueError('Invalid technical recovery paper scope')
        scope = (paper['stage'], paper['paper_id'])
        if scope in scopes:
            raise ValueError('Duplicate technical recovery paper')
        scopes.add(scope)
    if not scopes or not record['approved_by']:
        raise ValueError('Technical recovery requires owner approval and papers')
    return {**record, 'authorization_sha256': expected,
            'authorized_requests': frozenset(keys), 'paper_scopes': frozenset(scopes)}


def active(record):
    path = os.environ.get('CLAIMS_SCIENTIFIC_TECHNICAL_RECOVERY_FILE')
    expected = os.environ.get('CLAIMS_SCIENTIFIC_TECHNICAL_RECOVERY_SHA256')
    if not path and not expected:
        return None
    if not path or not expected:
        raise ValueError('Technical recovery requires a pinned file and hash')
    value = _read(Path(path), expected)
    if value['round_id'] != record['round_id']:
        return None
    if (value['configuration_sha256'], value['rules_revision']) != (
            record['configuration_sha256'], record.get('rules_revision', 1)):
        raise ValueError('Technical recovery belongs to another round policy')
    return value


def annotate(request, recovery, store=None):
    if recovery is None:
        return request
    original = sha(canonical(request))
    records = [recovery, *recovery.get('parents', ())]
    candidates = [{**request, 'technical_recovery': {
        'authorization_sha256': record['authorization_sha256'],
        'original_request_sha256': original}}
        for record in records if original in record['authorized_requests']]
    if not candidates:
        return request
    if store is not None:
        # Earlier recovery successes are just as reusable as original successes.
        # Never spend another paid attempt merely because authorization changed.
        for candidate in [request, *candidates]:
            previous = store.head('model-operation:' + sha(canonical(candidate)))
            if previous is None:
                continue
            attempts = json.loads(store.get_blob(previous))['attempts']
            if any(a['response'] is not None and a['error'] is None for a in attempts):
                return candidate
        if store.head('model-operation:' + original) is None:
            raise ValueError('Recovery request has no original attempt ledger')
    return candidates[0]


def complete_eligibility_list(request, decoded):
    """Losslessly transport a complete, explicitly identified eligibility list.

    This is only used for an owner-scoped saved reply. Missing decisions, extra
    fields and duplicate/unknown IDs remain errors; no scientific choice changes.
    """
    schema = request['stage_schema']
    if request['operation'] != 'source_eligibility' or not schema.get('x-claims-eligibility-map'):
        raise ValueError('Eligibility list recovery requires the original keyed source contract')
    if isinstance(decoded, dict) and set(decoded) == {'items'}:
        decoded = decoded['items']
    if not isinstance(decoded, list):
        raise ValueError('Saved response is not an explicit eligibility list')
    items = {}
    for item in decoded:
        if not isinstance(item, dict) or set(item) != {'tile_id', 'eligible', 'reason'}:
            raise ValueError('Eligibility list item fields differ from the source contract')
        tile = item['tile_id']
        if not isinstance(tile, str) or tile in items:
            raise ValueError('Duplicate or invalid eligibility tile ID')
        items[tile] = {k: item[k] for k in ('eligible', 'reason')}
    import jsonschema
    result = {'items': items}
    jsonschema.validate(result, schema)
    return result


def saved_json_response(operations, request, response_type, validate=None):
    """Re-decode an owner-scoped saved source response; never dispatch a call.

    The new recovery request links the original failed run and provider bytes.
    Only a complete JSON fence is removable, and all original wire/semantic
    checks run again. Original attempts, billing and successful caches survive.
    """
    active = getattr(operations, 'technical_recovery', None)
    annotation = request.get('technical_recovery')
    if not active or not annotation:
        return None
    record = next((r for r in [active, *active.get('parents', ())]
                   if r['authorization_sha256'] == annotation['authorization_sha256']), None)
    if not record or not record.get('incident_metadata_sha256'):
        return None
    metadata = json.loads(operations.store.get_blob(record['incident_metadata_sha256']))
    recovery = metadata.get('saved_json_envelope_recovery')
    if recovery is None:
        return None
    original = annotation['original_request_sha256']
    if (annotation['authorization_sha256'] != record['authorization_sha256']
            or original not in record['authorized_requests']
            or request['operation'] != 'source_eligibility'
            or recovery.get('kind') not in {'claims_saved_json_envelope_recovery_v1',
                'claims_saved_eligibility_list_recovery_v1'}):
        raise ValueError('Saved JSON recovery differs from its authorized source request')
    if original not in recovery.get('requests', {}):
        if recovery['kind'] == 'claims_saved_eligibility_list_recovery_v1':
            return None  # Incomplete original replies require the authorized paid retry.
        raise ValueError('Saved JSON recovery differs from its authorized source request')
    from .contracts import FileRef, JudgeRunReceipt
    from .runtime import response_json, source_adapter
    ref = FileRef.model_validate(recovery['requests'][original], strict=True)
    run = operations.store.load(ref, JudgeRunReceipt)
    previous = json.loads(operations.store.read(run.request))
    base = {k:v for k,v in previous.items() if k != 'validation_feedback'}
    current = {k:v for k,v in request.items() if k != 'technical_recovery'}
    if (sha(canonical(base)) != original or base != current
            or run.run_id.rsplit(':', 1)[0] != original
            or run.role != request['role'] or run.model_route_sha256 != request['route']['route_sha256']
            or run.error is None or run.error.code != 'RESPONSE_INVALID'
            or run.parsed_response is not None or run.raw_response is None):
        raise ValueError('Saved JSON recovery changed original task, route or failed response')
    text = operations.store.read(run.raw_response).decode('utf-8')
    decoded = response_json(text)  # Reject malformed JSON, duplicate keys, prose and multiple values.
    redundant_envelope = (request['stage_schema'].get('x-claims-eligibility-map')
        and isinstance(decoded, dict) and isinstance(decoded.get('items'), dict)
        and set(decoded) != {'items'})
    if recovery['kind'] == 'claims_saved_eligibility_list_recovery_v1':
        decoded = complete_eligibility_list(request, decoded)
        text = json.dumps(decoded, ensure_ascii=False)
    elif not text.lstrip().startswith('```') and not redundant_envelope:
        raise ValueError('Saved JSON recovery requires a complete JSON fence or redundant keyed envelope')
    answer = source_adapter(request['stage_schema'], request['route']['model']).parse(None, text)
    result = response_type.model_validate(answer, strict=True)
    if validate:
        validate(result)
    # Carry both paid failures into the new preparation provenance. Their heads
    # remain immutable; the local re-decode has its own zero-dispatch receipt.
    for ordinal in (1, 2):
        head = operations.store.head('judge-run:' + original + ':' + str(ordinal))
        if head is not None:
            raw = operations.store.get_blob(head)
            prior = JudgeRunReceipt.model_validate_json(raw, strict=True)
            prior_ref = FileRef(relative_path='blobs/'+head, sha256=head,
                                byte_length=len(raw), media_type='application/octet-stream')
            if prior_ref not in operations.run_refs:
                operations.run_refs.append(prior_ref)
            if prior.run_id not in operations.used:
                operations.used.append(prior.run_id)
    return result.model_dump(mode='json'), run


class TechnicalRecoveryStore(RemoteStore):
    def __init__(self, original, recovery):
        self.__dict__.update(original.__dict__)
        self.recovery = recovery
        self._case_names = {}

    def _case_name(self, key):
        if not key.startswith('budgeted-case:'):
            return key
        if key not in self._case_names:
            records = [self.recovery, *self.recovery.get('parents', ())]
            names = ['technical-recovery:' + r['authorization_sha256'] + ':' + key for r in records]
            all_names = [*names, key]
            heads = super().heads(all_names)
            saved = {name: json.loads(self.get_blob(digest)) for name, digest in heads.items()
                     if digest is not None}
            successful = next((name for name in all_names if name in saved
                               and saved[name].get('error') is None), None)
            if successful is not None:
                self._case_names[key] = successful
            else:
                # Only failures caused by an expressly authorized operation move
                # to the new namespace. Scientific FAIL verdicts have no error.
                authorized = set().union(*(r['authorized_requests'] for r in records))
                redirect = any(
                    json.loads(self.get_blob(ref['sha256']))['run_id'].rsplit(':', 1)[0] in authorized
                    for value in saved.values() for ref in value.get('run_refs', []))
                self._case_names[key] = names[0] if redirect else key
        return self._case_names[key]

    def head(self, key):
        return super().head(self._case_name(key))

    def heads(self, keys):
        mapping = {key: self._case_name(key) for key in keys}
        found = super().heads(list(dict.fromkeys(mapping.values())))
        return {key: found[target] for key, target in mapping.items()}

    def advance(self, key, parent, child):
        return super().advance(self._case_name(key), parent, child)


def apply(store, record):
    recovery = active(record)
    if recovery is None:
        return store, None
    if store.head('technical-recovery:' + record['round_id']) != recovery['authorization_sha256']:
        raise ValueError('Technical recovery authorization is not published')
    metadata = json.loads(store.get_blob(recovery['incident_metadata_sha256']))
    parents = metadata.get('parent_authorizations', [])
    if (not isinstance(parents, list) or len(parents) > 8 or len(set(parents)) != len(parents)
            or any(not digest(parent) or parent == recovery['authorization_sha256'] for parent in parents)):
        raise ValueError('Invalid technical recovery parent chain')
    decoded = [_decode(store.get_blob(parent), parent) for parent in parents]
    if any((parent['round_id'], parent['configuration_sha256'], parent['rules_revision']) !=
           (recovery['round_id'], recovery['configuration_sha256'], recovery['rules_revision'])
           for parent in decoded):
        raise ValueError('Technical recovery parent belongs to another round policy')
    recovery = {**recovery, 'parents': tuple(decoded)}
    return TechnicalRecoveryStore(store, recovery), recovery
