"""Prompt-cache layout: same request content, shared blocks first, stable provider session."""
import copy
import json
from types import SimpleNamespace

import httpx

from tests.source_tasks.test_case_contracts import complete_context
from tests.source_tasks.test_reference_handles import batch, handle_answer
from validator.scientific_result_v1.source_tasks.runtime import (
    CACHE_LAYOUT, SourceTaskRuntime, cache_layout, provider_request, source_adapter)

ROUTE = SimpleNamespace(model='qwen/qwen3.8-flash', max_output_tokens=16384)


def wire_for(payload, schema, model='qwen/qwen3.8-flash'):
    return provider_request('Match.', {**payload, 'stage_schema': schema}, SimpleNamespace(model=model, max_output_tokens=16384))


def test_layout_reorders_without_changing_content():
    _, payload, _ = batch(complete_context(), complete_context())
    payload['shared_values']['tiny'] = 1
    ordered, lead = cache_layout(payload)
    assert ordered == payload and list(ordered)[0] == 'original_operation'
    keys = list(ordered)
    assert keys.index('shared_values') < keys.index('cases')
    sizes = [len(json.dumps(v)) for v in ordered['shared_values'].values()]
    assert sizes == sorted(sizes, reverse=True) and list(lead.values())[0] == next(iter(ordered['shared_values'].values()))


def test_calls_on_the_same_document_share_a_long_prefix_and_session():
    (a,), first, schema_a = batch(complete_context())
    other = copy.deepcopy(a); other['task']['task_id'] = 'another-task'; other['required_requirement_ids'] = ['requirement-1']
    (_,), second, schema_b = batch(other)
    for schema in (schema_a, schema_b): schema[CACHE_LAYOUT] = True
    one, two = wire_for(first, schema_a), wire_for(second, schema_b)
    text_one, text_two = one['messages'][1]['content'], two['messages'][1]['content']
    common = next((i for i, (x, y) in enumerate(zip(text_one, text_two)) if x != y), min(len(text_one), len(text_two)))
    document = json.loads(a['original_extraction_json'])
    assert common > len(json.dumps(document, separators=(',', ':'))) * 0.9
    assert one['session_id'] == two['session_id'] and one['session_id'].startswith('claims-')
    body = json.loads(text_one)
    assert list(body) == ['request', 'canonical_response_contract']  # case contract after shared data
    assert CACHE_LAYOUT not in text_one


def test_without_the_profile_flag_the_request_is_unchanged():
    _, payload, schema = batch(complete_context())
    wire = wire_for(payload, schema)
    assert 'session_id' not in wire and list(json.loads(wire['messages'][1]['content']))[0] == 'canonical_response_contract'


def test_strict_schema_route_never_sends_the_layout_marker():
    _, payload, schema = batch(complete_context(), response_format='json_schema')
    schema.pop('x-claims-budgeted-json-object', None); schema[CACHE_LAYOUT] = True
    wire = wire_for(payload, schema)
    assert CACHE_LAYOUT not in json.dumps(wire['response_format']) and wire['session_id']


def test_session_id_reaches_the_provider_through_dspy(tmp_path, monkeypatch):
    from validator.scientific_result_v1.source_tasks.budgeted_batches import structured_response
    from validator.scientific_result_v1.source_tasks.contracts import MatchResponse
    from tests.source_tasks.test_case_contracts import match_result
    (data,), payload, schema = batch(complete_context()); schema[CACHE_LAYOUT] = True
    model_payload = {**payload, 'stage_schema': schema}; sent = []
    async def send(client, request, *args, **kwargs):
        body = json.loads(request.content); sent.append(body)
        return httpx.Response(200, request=request, json={'id': 'offline', 'object': 'chat.completion', 'created': 1,
            'model': body['model'], 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': json.dumps({'items': {'case1': handle_answer(data, 'o2', '/value', '3.5')}})}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    runtime = SourceTaskRuntime(model='qwen/qwen3.8-flash', api_key='test', reasoning_effort='none')
    answer = runtime.generate(instructions='Match.', payload=model_payload, output_dir=tmp_path, stage='cache')
    assert structured_response(MatchResponse).model_validate(answer, strict=True).items[0].result == match_result(data, '/results/0/fields/0/value')
    expected = provider_request('Match.', model_payload,
        SimpleNamespace(model=runtime.model, max_output_tokens=runtime.max_tokens), reasoning_effort='none')
    assert sent[0].get('session_id') == expected['session_id']
    assert {key: sent[0][key] for key in expected} == expected


def test_layout_without_reference_handles_on_both_object_adapters():
    from validator.scientific_result_v1.source_tasks.runtime import BudgetedObjectAdapter, ObjectContractAdapter
    (a,), first, schema = batch(complete_context())
    schema.pop('x-claims-reference-handles'); schema[CACHE_LAYOUT] = True
    for model, kind in (('qwen/qwen3.8-flash', BudgetedObjectAdapter), ('deepseek/deepseek-v4-flash-0731', ObjectContractAdapter)):
        assert isinstance(source_adapter(schema, model), kind)
        wire = wire_for(first, schema, model)
        body = json.loads(wire['messages'][1]['content'])
        assert list(body) == ['request', 'canonical_response_contract'] and wire['session_id'].startswith('claims-')
        assert CACHE_LAYOUT not in wire['messages'][1]['content'] and 'response_handles' not in body['request']
        keys = list(body['request'])
        assert keys[0] == 'original_operation' and keys.index('shared_values') < keys.index('cases')
