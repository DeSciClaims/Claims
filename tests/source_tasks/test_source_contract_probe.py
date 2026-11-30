"""The compatibility experiment changes transport, never response acceptance."""
import copy
import json
from types import SimpleNamespace

import httpx
import jsonschema
import pytest

from scripts.probe_scientific_source_contract import fixture, generation_schema, VARIANTS, probe_runtime
from validator.scientific_result_v1.source_tasks.contracts import SourceTaskBatch
from validator.scientific_result_v1.source_tasks.response_schema import response_schema
from validator.scientific_result_v1.source_tasks.runtime import provider_request, source_generation_schema, SourceContractAdapter


def answer():
    return {'tile_id': 'synthetic-tile-1', 'outcome': 'READY', 'evidence_requests': [],
            'unresolved_reason': None, 'cards': [{
                'scope_kind': 'SCIENTIFIC_RESULT', 'local_key': 'blood-pressure',
                'task_kind': 'CONTENT', 'evidence_anchor_ids': ['synthetic-text-1'],
                'source_scope_note': 'Unadjusted means after six weeks.',
                'requirements': [{
                    'requirement_id': 'treatment-mean', 'statement': 'Treatment mean is 120 mmHg.',
                    'analysis_scope': '20 adults assigned to treatment, six weeks',
                    'adjustment_scope': 'unadjusted', 'qualifications': [],
                    'evidence_anchor_ids': ['synthetic-text-1'], 'encoding_constraints': []}]}]}


@pytest.mark.parametrize('variant', VARIANTS)
def test_transport_variants_retain_original_acceptance_and_actual_dspy_wire(tmp_path, monkeypatch, variant):
    instructions, data = fixture()
    original = response_schema(SourceTaskBatch, data)
    untouched = copy.deepcopy(original)
    schema = generation_schema(original, variant)
    payload = {**data, 'stage_schema': schema}
    sent = []
    async def send(client, request, *args, **kwargs):
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(200, request=request, json={
            'id': 'offline', 'object': 'chat.completion', 'created': 1, 'model': body['model'],
            'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': json.dumps(answer())}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    runtime = probe_runtime(variant, model='qwen/qwen3.8-flash', api_key='test', reasoning_effort='none')
    result = runtime.generate(instructions=instructions, payload=payload, output_dir=tmp_path, stage='probe')
    jsonschema.validate(result, original)
    SourceTaskBatch.model_validate(result, strict=True)
    route = SimpleNamespace(model=runtime.model, max_output_tokens=runtime.max_tokens)
    expected = provider_request(instructions, payload, route, reasoning_effort='none')
    if variant not in {'json_object', 'portable_source_contract'}:
        expected['response_format']['json_schema']['schema'] = schema
    assert len(sent) == 1 and {k: sent[0][k] for k in expected} == expected
    assert sent[0]['provider'] == {'require_parameters': True, 'allow_fallbacks': True}
    assert original == untouched
    # A transport relaxation must never excuse wrong source IDs or illegal outcomes.
    for change in ({'tile_id': 'wrong-tile'}, {'outcome': 'NEED_EVIDENCE'}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({**result, **change}, original)


def test_source_adapter_rejects_invalid_outcome_even_when_generation_shape_accepts_it():
    _, data = fixture()
    original = response_schema(SourceTaskBatch, data)
    wire = source_generation_schema(original)
    assert 'anyOf' not in wire and wire['properties']['tile_id']['const'] == data['tile_id']
    invalid = {**answer(), 'outcome': 'NEED_EVIDENCE'}
    jsonschema.validate(invalid, wire)
    with pytest.raises(jsonschema.ValidationError):
        SourceContractAdapter(original).parse(None, json.dumps(invalid))


def test_source_review_portability_preserves_local_inspection_and_correction_rules():
    from validator.scientific_result_v1.source_tasks.contracts import SourceReviewResponse
    data = {'request_id': 'request', 'proposal_kind': 'CARD_BATCH', 'proposal_hash': 'a' * 64,
            'checked_anchor_ids': ['anchor'], 'checked_item_ids': ['item']}
    schema = response_schema(SourceReviewResponse, data)
    wire = source_generation_schema(schema)
    assert 'anyOf' not in wire and 'anyOf' not in wire['$defs']['SourceTaskBatch']
    valid = {**data, 'outcome': 'ACCEPT', 'issues': [], 'corrected_proposal': None,
             'evidence_requests': [], 'unresolved_reason': None}
    adapter = SourceContractAdapter(schema)
    assert adapter.parse(None, json.dumps(valid)) == valid
    for change in ({'checked_item_ids': []}, {'outcome': 'REVISE'}, {'proposal_hash': 'b' * 64}):
        with pytest.raises(jsonschema.ValidationError):
            adapter.parse(None, json.dumps({**valid, **change}))
