"""Whole-package scans in bounded chunks: same exhaustive guarantee, smaller requests."""
import json
from types import SimpleNamespace

import jsonschema
import pytest

from tests.source_tasks.test_budgeted_validation import optimized
from tests.source_tasks.test_source_scoring import generated, packet_case  # noqa: F401
from validator.scientific_result_v1.source_tasks.budgeted_batches import decode_result, pooled, take
from validator.scientific_result_v1.source_tasks.budgeted_validation import CHUNKED_PROFILE, match
from validator.scientific_result_v1.source_tasks.case_contracts import case_schema, validate_case, WIRE_FORMAT
from validator.scientific_result_v1.source_tasks.contracts import MatchResponse
from validator.scientific_result_v1.source_tasks.literals import ExcerptDocument
from validator.scientific_result_v1.source_tasks.operations import Hold
from validator.scientific_result_v1.source_tasks.packages import Package
from validator.scientific_result_v1.source_tasks.packets import Index
from validator.scientific_result_v1.source_tasks.reference_handles import ReferenceCodec
from validator.scientific_result_v1.source_tasks.scan_chunks import IDENTITY, SCOPE, headers, plan, under, whole_size
from validator.scientific_result_v1.source_tasks.store import canonical


def small_limit(index):
    return whole_size(index) // 4


class Runtime:
    """Answers each chunk through the real case schema and decoder."""
    routes = {'PRIMARY': SimpleNamespace(context_window_tokens=1000000, max_output_tokens=16384)}
    tokenizers = {'PRIMARY': lambda s: len(s.split())}

    def __init__(self, store, limit, answer, early=True):
        self.store = store; self.answer = answer; self.seen = []
        self.budgeted_profile = {**CHUNKED_PROFILE, 'scan_chunk_bytes': limit}
        if not early: self.budgeted_profile.pop('scan_chunk_early_stop')

    def request(self, role, operation, data, response_type, *, validate):
        assert data['scan_scope'] == SCOPE
        self.seen.append(data)
        state, matches = self.answer(data)
        matches = {r: matches.get(r, []) for r in data['required_requirement_ids']}
        raw = json.dumps(dict(task_id=data['task']['task_id'], output_alias='a', state=state,
            inspected_component_ids={'manifest_sha256': data['inspection_manifest_sha256']},
            matches=matches, explanation='Chunk inspected'))
        raw = validate_case(raw, MatchResponse, data, pooled([dict(key='c', data=data)]), 'c')
        result = decode_result(raw, MatchResponse, data); validate(result); return result


def setup(generated, tmp_path, monkeypatch):
    path, _, _ = generated; index = Index(Package(path, 'a')); store, _, _ = optimized(tmp_path, monkeypatch)
    task, _ = packet_case(index, store, refs=[index.objects[0].original_ref])
    return index, store, task


def test_plan_is_disjoint_complete_exact_and_bounded(generated):
    path, _, _ = generated; index = Index(Package(path, 'a')); limit = small_limit(index)
    chunks = plan(index, limit)
    assert len(chunks) > 1 and plan(index, limit) is chunks
    roots = [u for c in chunks for u in c['units']]
    assert not any(a != b and under(a, b) for a in roots for b in roots)
    components = [k for c in chunks for k in c['components']]
    assert sorted(components) == sorted(index.components) and len(components) == len(set(components))
    for c in chunks:
        document = ExcerptDocument({u: index.doc.literal(u) for u in c['units']})
        assert all(document.literal(p) == index.doc.literal(p) for p in document.spans)
        a, b = zip(*(index.doc.spans[u] for u in c['units']))
        assert sum(y - x for x, y in zip(a, b)) <= limit or len(c['units']) == 1


def test_every_chunk_is_scanned_before_absence_is_certified(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    fake = Runtime(store, small_limit(index), lambda data: ('ABSENT', {r: [] for r in data['required_requirement_ids']}))
    result = match(index, task, fake, {'anchors': []}, 'PRIMARY')
    assert len(fake.seen) == len(plan(index, small_limit(index))) > 1
    assert result.state == 'ABSENT' and result.coverage.exhaustive_fallback_completed
    assert result.coverage.inspected_components == len(index.components)
    assert all(len(json.dumps(d['original_json_excerpts'])) < whole_size(index) for d in fake.seen)


def first_root(data):
    document = ExcerptDocument(data['original_json_excerpts'])
    roots = [k for k in data['inspection_component_ids'] if k in document.spans and isinstance(document.resolve(k), dict)]
    return dict(kind='json', output_alias='a', pointer=roots[0]) if roots else None


def match_everything(data):
    ref = first_root(data)
    if ref is None: return 'ABSENT', {}
    return 'MATCHED', {r: [ref] for r in data['required_requirement_ids']}


def test_exhaustive_mode_merges_matches_from_every_chunk(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    fake = Runtime(store, small_limit(index), match_everything, early=False)
    result = match(index, task, fake, {'anchors': []}, 'PRIMARY')
    cited = {r.pointer for r in result.candidate_refs}
    assert result.state == 'MATCHED' and len(cited) >= 2 and result.coverage.exhaustive_fallback_completed
    owners = {next(i for i, c in enumerate(plan(index, small_limit(index))) if any(under(p, u) for u in c['units'])) for p in cited}
    assert len(owners) == len(cited)


def test_a_chunk_cannot_cite_original_json_from_another_chunk(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    chunks = plan(index, small_limit(index)); elsewhere = chunks[-1]['units'][0]
    fake = Runtime(store, small_limit(index), lambda data: ('MATCHED', {r: [dict(kind='json', output_alias='a', pointer=elsewhere)]
        for r in data['required_requirement_ids']}), early=False)
    with pytest.raises(jsonschema.ValidationError):
        match(index, task, fake, {'anchors': []}, 'PRIMARY')


def test_an_unresolved_chunk_never_becomes_absence(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    calls = []
    def answer(data):
        calls.append(1)
        return ('LOOKUP_UNRESOLVED' if len(calls) == 2 else 'ABSENT'), {r: [] for r in data['required_requirement_ids']}
    with pytest.raises(Hold, match='no exhaustive omission'):
        match(index, task, Runtime(store, small_limit(index), answer), {'anchors': []}, 'PRIMARY')


def test_small_documents_keep_the_single_complete_scan(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    fake = Runtime(store, whole_size(index) + 1, None)
    def request(role, operation, data, response_type, *, validate):
        assert data['scan_scope'] == 'COMPLETE_ORIGINAL_JSON'
        raw = dict(task_id=task.task_id, output_alias='a', state='ABSENT',
            inspected_component_ids={'manifest_sha256': data['inspection_manifest_sha256']},
            matches={r.requirement_id: [] for r in task.requirements}, explanation='Full original JSON inspected')
        result = decode_result(json.dumps(raw), MatchResponse, data); validate(result); return result
    fake.request = request
    assert match(index, task, fake, {'anchors': []}, 'PRIMARY').coverage.exhaustive_fallback_completed


def test_chunk_contract_and_handles_see_only_this_chunk(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    fake = Runtime(store, small_limit(index), lambda data: ('ABSENT', {r: [] for r in data['required_requirement_ids']}))
    match(index, task, fake, {'anchors': []}, 'PRIMARY')
    data = fake.seen[0]; roots = list(data['original_json_excerpts'])
    pointers = case_schema(MatchResponse, data)['$defs']['JsonRef']['properties']['pointer']['enum']
    assert pointers and all(any(under(p, u) for u in roots) for p in pointers)
    payload = pooled([dict(key='c', data=data)])
    payload.update(original_operation='source_match', budgeted_wire_format=WIRE_FORMAT, budgeted_response_format='json_object')
    from validator.scientific_result_v1.source_tasks.case_contracts import batch_schema
    codec = ReferenceCodec(batch_schema(MatchResponse, payload), payload)
    refs = codec.cases['c']
    assert refs.handles and all(any(under(h, u) for u in roots) for h in refs.handles.values())
    assert set(refs.texts) <= set(ExcerptDocument(data['original_json_excerpts']).spans)


def test_batches_stay_within_the_input_budget():
    pending = [dict(bytes=n) for n in (150, 90, 20, 300, 10)]
    assert [i['bytes'] for i in take(pending, 4, 250)] == [150, 90]
    assert [i['bytes'] for i in take(pending[3:], 4, 250)] == [300]  # one oversize case still goes alone
    assert len(take(pending, 4)) == 4


def test_search_stops_once_every_requirement_has_a_positive_witness(generated, tmp_path, monkeypatch):
    from validator.scientific_result_v1.source_tasks.replay import validate_search_manifests
    index, store, task = setup(generated, tmp_path, monkeypatch)
    fake = Runtime(store, small_limit(index), match_everything)
    result = match(index, task, fake, {'anchors': []}, 'PRIMARY')
    assert len(fake.seen) == 1 and result.state == 'MATCHED'
    assert not result.coverage.exhaustive_fallback_completed and 'no omission is certified' in result.explanation
    assert result.coverage.inspected_components == len(fake.seen[0]['inspection_component_ids']) < len(index.components)
    available = sorted(index.components, key=lambda s: s.encode())
    validate_search_manifests(store, result, available, experimental_hold=True)  # every budgeted receipt is held
    with pytest.raises(ValueError, match='incomplete'):
        validate_search_manifests(store, result, available)


def test_later_waves_ask_only_for_requirements_without_a_witness(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    second = task.requirements[0].model_copy(update={'requirement_id': 'second'})
    task = task.model_copy(update={'requirements': [*task.requirements, second]})
    def answer(data):
        ref = first_root(data)
        if len(fake.seen) == 1: return ('MATCHED', {'target': [ref]}) if ref else ('ABSENT', {})
        return ('MATCHED', {'second': [ref]}) if ref else ('ABSENT', {})
    fake = Runtime(store, small_limit(index), answer)
    result = match(index, task, fake, {'anchors': []}, 'PRIMARY')
    if first_root(fake.seen[0]) is None: pytest.skip('first ranked chunk holds no citable component')
    assert fake.seen[0]['required_requirement_ids'] == ['target', 'second']
    assert all(d['required_requirement_ids'] == ['second'] for d in fake.seen[1:])
    assert 1 < len(fake.seen) <= 3 and all(m.output_refs for m in result.matches)


def test_best_ranked_chunk_is_scanned_first(generated, tmp_path, monkeypatch):
    from validator.scientific_result_v1.source_tasks.scan_chunks import chunked_match
    index, store, task = setup(generated, tmp_path, monkeypatch)
    limit = small_limit(index); chunks = plan(index, limit)
    fake = Runtime(store, limit, match_everything)
    hint = chunks[-1]['components'][0]
    chunked_match(index, task, fake, 'PRIMARY', [hint], [r.requirement_id for r in task.requirements], limit)
    assert fake.seen[0]['scan_chunk']['ordinal'] == len(chunks) and fake.seen[0]['candidate_hints'] == [hint]


def end_to_end(generated, tmp_path, monkeypatch, decide):
    """A real chunked match through the coordinator, prepare_request, the DSPy runtime and its adapter.

    Only the HTTP transport is replaced: it answers every case it is actually sent, from that case's own excerpts.
    """
    import httpx
    from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime
    path, _, _ = generated; index = Index(Package(path, 'a')); store, _, ops = optimized(tmp_path, monkeypatch)
    limit = small_limit(index)
    from validator.scientific_result_v1.source_tasks import budgeted_validation
    small = {**CHUNKED_PROFILE, 'scan_chunk_bytes': limit}
    monkeypatch.setattr(budgeted_validation, 'CHUNKED_PROFILE', small)  # scoped Operations re-check the profile
    ops.budgeted_profile = small
    ops.runtimes = {role: SourceTaskRuntime(model=route.model, api_key='test', reasoning_effort='none') for role, route in ops.routes.items()}
    task, _ = packet_case(index, store, refs=[index.objects[0].original_ref])
    sent = []

    async def send(client, request, *args, **kwargs):
        body = json.loads(request.content); sent.append(body)
        message = json.loads(body['messages'][1]['content']); batch = message.get('request', message)
        items = {}
        for case in batch['cases']:
            data = unpack(batch, case['payload'])
            state, refs = decide(data)
            items[case['case_id']] = dict(task_id=data['task']['task_id'], output_alias='a', state=state,
                inspected_component_ids={'manifest_sha256': data['inspection_manifest_sha256']},
                matches={r: refs for r in data['required_requirement_ids']}, explanation='Chunk inspected')
        return httpx.Response(200, request=request, json={'id': 'offline', 'object': 'chat.completion', 'created': 1,
            'model': body['model'], 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': json.dumps({'items': items})}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    return index, task, ops, sent, limit


def unpack(batch, payload):
    from validator.scientific_result_v1.source_tasks.case_contracts import unpack_case
    return unpack_case(batch, {'payload': payload})


def test_end_to_end_absence_scans_every_chunk_through_real_dispatch(generated, tmp_path, monkeypatch):
    index, task, ops, sent, limit = end_to_end(generated, tmp_path, monkeypatch, lambda data: ('ABSENT', []))
    result = match(index, task, ops, {'anchors': []}, 'PRIMARY')
    chunks = plan(index, limit)
    seen = [c for body in sent for c in json.loads(body['messages'][1]['content'])['request']['cases']]
    assert len(seen) == len(chunks) > 1 and result.state == 'ABSENT'
    assert result.coverage.exhaustive_fallback_completed and result.coverage.inspected_components == len(index.components)
    for body in sent:  # v14 keeps the standard wire order (no prompt-cache layout)
        message = json.loads(body['messages'][1]['content'])
        assert list(message) == ['canonical_response_contract', 'request'] and 'session_id' not in body
        assert 'x-claims' not in json.dumps(message['canonical_response_contract']).replace('x-claims-case-map', '')


def test_end_to_end_early_stop_cites_the_first_chunk_with_a_witness(generated, tmp_path, monkeypatch):
    target = {}
    def decide(data):
        document = ExcerptDocument(data['original_json_excerpts'])
        roots = [k for k in data['inspection_component_ids'] if k in document.spans and isinstance(document.resolve(k), dict)]
        if data['scan_chunk']['ordinal'] != target.get('ordinal') or not roots: return 'ABSENT', []
        return 'MATCHED', [dict(kind='json', output_alias='a', pointer=roots[0])]
    index, task, ops, sent, limit = end_to_end(generated, tmp_path, monkeypatch, decide)
    chunks = plan(index, limit)
    target['ordinal'] = len(chunks)  # the witness sits in the last chunk in document order
    result = match(index, task, ops, {'anchors': []}, 'PRIMARY')
    cited = [r.pointer for r in result.candidate_refs]
    assert result.state == 'MATCHED' and cited and all(any(under(p, u) for u in chunks[-1]['units']) for p in cited)
    scanned = [c['payload']['scan_chunk']['ordinal'] for body in sent for c in json.loads(body['messages'][1]['content'])['request']['cases']]
    assert len(scanned) == len(set(scanned)) and len(chunks) in scanned
    assert result.coverage.exhaustive_fallback_completed == (len(scanned) == len(chunks))


def test_chunk_headers_are_identity_only_outside_the_chunk_and_bounded(generated):
    path, _, _ = generated; index = Index(Package(path, 'a')); chunks = plan(index, small_limit(index))
    keys, roots = chunks[-1]['components'], chunks[-1]['units']
    full = headers(index, keys, roots, 10 ** 9)
    assert full and all(not any(under(h['original_ref']['pointer'], u) for u in roots) for h in full.values())
    assert all(p['name'] in IDENTITY for h in full.values() for p in h['properties'])
    budget = len(canonical(next(iter(full.values())))) + 1
    capped = headers(index, keys, roots, budget)
    assert 0 < len(capped) < len(full) and sum(len(canonical(h)) for h in capped.values()) <= budget
