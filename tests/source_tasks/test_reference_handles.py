"""Case-local reference handles + quote check: smaller contract, same strict whitelist."""
import copy
import json
from types import SimpleNamespace

import httpx
import jsonschema
import pytest

from tests.source_tasks.test_case_contracts import complete_context, match_result
from validator.scientific_result_v1.source_tasks.budgeted_batches import pooled, structured_response
from validator.scientific_result_v1.source_tasks.case_contracts import batch_schema, validate_case, WIRE_FORMAT
from validator.scientific_result_v1.source_tasks.contracts import MatchResponse
from validator.scientific_result_v1.source_tasks.reference_handles import (
    ReferenceCodec, ERROR_KEY, INSTRUCTIONS, reference_error)
from validator.scientific_result_v1.source_tasks.runtime import (
    source_adapter, ReferenceHandleAdapter, SourceTaskRuntime, provider_request)


def batch(*datas, large=False, response_format='json_object'):
    datas = [copy.deepcopy(d) for d in datas]
    if large:
        for data in datas:
            document = json.loads(data['original_extraction_json'])
            document['results'][0]['measurements'] = {str(n): n for n in range(400)}
            data['original_extraction_json'] = json.dumps(document)
    payload = pooled([dict(key='case' + str(i), data=d) for i, d in enumerate(datas, 1)])
    payload.update(original_operation='source_match', budgeted_wire_format=WIRE_FORMAT,
                   budgeted_response_format=response_format)
    schema = batch_schema(MatchResponse, payload)
    schema['x-claims-compact-pointer-generation'] = True
    schema['x-claims-reference-handles'] = True
    return datas, payload, schema


def handle_answer(data, handle, path, quote):
    answer = match_result(data)
    answer['matches']['requirement-1'] = [dict(kind='json', handle=handle, path=path, quote=quote)]
    return answer


def adapter_for(payload, schema, model='qwen/qwen3.8-flash'):
    adapter = source_adapter(schema, model)
    assert isinstance(adapter, ReferenceHandleAdapter)
    adapter.format(SimpleNamespace(__doc__='Match.'), [], {'stage_request': {**payload, 'stage_schema': schema}})
    return adapter


def test_handle_table_encodes_the_properties_only_rule():
    _, payload, schema = batch(complete_context())
    shown = ReferenceCodec(schema, payload).display()
    by_ref = {ref: shown['cite_sets'][name] for ref, name in shown['cases']['case1'].values()}
    # SOURCE_CONTEXT: neither the result nor the field component may be cited whole.
    assert by_ref['/results/0/fields/0'] == ['/unit', '/value']
    assert '' not in by_ref['/results/0'] and '/context' in by_ref['/results/0']


def test_contract_drops_pointer_whitelists_and_is_much_smaller():
    _, payload, schema = batch(complete_context(), large=True)
    codec = ReferenceCodec(schema, payload)
    text = json.dumps(codec.schema)
    assert '/results/0/measurements/399' not in text
    assert not any(k in text for k in ('x-claims-properties-only', 'x-claims-reference-handles', 'x-claims-compact'))
    assert len(text) < len(json.dumps(schema)) * 0.5
    assert len(json.dumps(codec.display())) < 2000


def test_correct_handle_and_quote_decode_to_the_canonical_reference():
    (data,), payload, schema = batch(complete_context())
    adapter = adapter_for(payload, schema)
    parsed = adapter.parse(None, json.dumps({'items': {'case1': handle_answer(data, 'o2', '/value', '3.5')}}))
    result = parsed['items'][0]['result']
    assert result == match_result(data, '/results/0/fields/0/value')
    validate_case(json.dumps(result), MatchResponse, data, payload, 'case1')  # unchanged full whitelist


@pytest.mark.parametrize('handle,path,quote,expected', [
    ('o2', '', '3.5', 'cannot be cited as a whole object'),          # excluded component root
    ('o2', '/value', 'mg', 'is not in o2/value'),                     # quote from the wrong property
    ('o2', '/value', '3', 'is not in o2/value'),                      # partial number must not match 3.5
    ('o2', '/value', 'adults', 'It appears under o1'),                # handle slip: quote belongs elsewhere
    ('o9', '/value', '3.5', 'not defined for this case'),
    ('o2', '/notes', '3.5', 'not under its citable paths'),
    ('o2', '/value', ' ', 'short non-empty verbatim excerpt'),
])
def test_rejections_are_specific_and_never_repaired(handle, path, quote, expected):
    (data,), payload, schema = batch(complete_context())
    adapter = adapter_for(payload, schema)
    parsed = adapter.parse(None, json.dumps({'items': {'case1': handle_answer(data, handle, path, quote)}}))
    result = parsed['items'][0]['result']
    assert set(result) == {ERROR_KEY} and expected in result[ERROR_KEY]
    assert expected in reference_error(json.dumps(result))


def test_typed_pointers_are_no_longer_accepted():
    (data,), payload, schema = batch(complete_context())
    adapter = adapter_for(payload, schema)
    parsed = adapter.parse(None, json.dumps({'items': {'case1': match_result(data, '/results/0/fields/0/value')}}))
    assert 'do not write output_alias or pointer' in parsed['items'][0]['result'][ERROR_KEY]


def test_one_rejected_case_does_not_affect_its_sibling():
    (a, b), payload, schema = batch(complete_context(), complete_context())
    adapter = adapter_for(payload, schema)
    parsed = adapter.parse(None, json.dumps({'items': {
        'case1': handle_answer(a, 'o2', '/value', 'wrong'), 'case2': handle_answer(b, 'o2', '/unit', 'mg')}}))
    results = {item['case_id']: item['result'] for item in parsed['items']}
    assert ERROR_KEY in results['case1']
    assert results['case2'] == match_result(b, '/results/0/fields/0/unit')


def test_strict_schema_route_sends_the_handle_contract_and_table():
    _, payload, schema = batch(complete_context(), response_format='json_schema')
    schema.pop('x-claims-budgeted-json-object', None)
    adapter = adapter_for(payload, schema)
    fmt = adapter.response_format()
    assert fmt['type'] == 'json_schema' and fmt['json_schema']['schema'] == adapter.codec.schema
    wire = provider_request('Match.', {**payload, 'stage_schema': schema},
                            SimpleNamespace(model='qwen/qwen3.8-flash', max_output_tokens=16384))
    assert INSTRUCTIONS.strip() in wire['messages'][0]['content']
    assert 'response_handles' in json.loads(wire['messages'][1]['content'])


def test_handle_contract_accepts_its_own_wire_answer():
    (data,), payload, schema = batch(complete_context())
    codec = ReferenceCodec(schema, payload)
    jsonschema.validate({'items': {'case1': handle_answer(data, 'o2', '/value', '3.5')}}, codec.schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({'items': {'case1': match_result(data, '/results/0/fields/0/value')}}, codec.schema)


def test_real_dspy_transport_round_trip_matches_preflight(tmp_path, monkeypatch):
    (data,), payload, schema = batch(complete_context())
    model_payload = {**payload, 'stage_schema': schema}; sent = []
    async def send(client, request, *args, **kwargs):
        body = json.loads(request.content); sent.append(body)
        return httpx.Response(200, request=request, json={'id': 'offline', 'object': 'chat.completion', 'created': 1,
            'model': body['model'], 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': json.dumps({'items': {'case1': handle_answer(data, 'o2', '/value', '3.5')}})}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    runtime = SourceTaskRuntime(model='deepseek/deepseek-v4-flash-0731', api_key='test', reasoning_effort='none')
    answer = runtime.generate(instructions='Match.', payload=model_payload, output_dir=tmp_path, stage='handles')
    parsed = structured_response(MatchResponse).model_validate(answer, strict=True)
    assert parsed.items[0].result == match_result(data, '/results/0/fields/0/value')
    body = json.loads(sent[0]['messages'][1]['content'])
    assert 'response_handles' in body['request'] and 'x-claims-reference-handles' not in json.dumps(body['canonical_response_contract'])
    expected = provider_request('Match.', model_payload,
        SimpleNamespace(model=runtime.model, max_output_tokens=runtime.max_tokens), reasoning_effort='none')
    assert {key: sent[0][key] for key in expected} == expected


def test_cite_lists_are_shared_across_handles_and_cases():
    _, payload, schema = batch(complete_context(), complete_context())
    shown = ReferenceCodec(schema, payload).display()
    used = [name for case in shown['cases'].values() for _, name in case.values()]
    assert len(shown['cite_sets']) == len(set(used)) < len(used)
    assert shown['cases']['case1'] == shown['cases']['case2']


def test_many_handles_use_a_pattern_not_a_repeated_enum():
    data = complete_context(); document = json.loads(data['original_extraction_json'])
    document['results'] = [copy.deepcopy(document['results'][0]) for _ in range(80)]
    data['original_extraction_json'] = json.dumps(document)
    ids = [f'/results/{i}' for i in range(80)] + [f'/results/{i}/fields/0' for i in range(80)]
    from validator.scientific_result_v1.source_tasks.store import canonical, sha
    data.update(inspection_component_ids=ids, inspection_manifest_sha256=sha(canonical(ids)))
    _, payload, schema = batch(data)
    codec = ReferenceCodec(schema, payload)
    text = json.dumps(codec.schema)
    assert '"o150"' not in text and '^o[1-9][0-9]*$' in text and len(codec.cases['case1'].handles) == 160
    jsonschema.validate({'items': {'case1': handle_answer(data, 'o150', '/value', '3.5')}}, codec.schema)
