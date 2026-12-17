"""Portable generation does not relax strict JSON, bindings, IDs or verdict rules."""
import json
from types import SimpleNamespace

import jsonschema
import pytest

from tests.source_tasks.test_request_sizing import lookup
from validator.scientific_result_v1.source_tasks.contracts import EvidenceBatchResponse
from validator.scientific_result_v1.source_tasks.response_schema import response_schema
from validator.scientific_result_v1.source_tasks.runtime import ObjectContractAdapter, source_adapter, provider_request


def fixture():
    data = lookup(3, 2)
    schema = response_schema(EvidenceBatchResponse, data)
    answer = {'request_id': data['request_id'], 'inspected_anchor_ids': data['inspected_anchor_ids'],
              'inspected_query_ids': data['inspected_query_ids'],
              'witnesses': {key: [data['inspected_anchor_ids'][0]] for key in data['inspected_query_ids']}}
    return data, schema, answer


def test_object_mode_accepts_one_fence_but_rejects_prose_multiple_values_and_duplicate_keys():
    _, schema, answer = fixture()
    adapter = ObjectContractAdapter(schema)
    raw = json.dumps(answer)
    assert adapter.parse(None, raw) == answer
    assert adapter.parse(None, '```json\n' + raw + '\n```') == answer
    for invalid in (raw + '\nExplanation.', raw + raw, '{"request_id":"a","request_id":"b"}',
                    'Answer:\n```json\n' + raw + '\n```', '```json\n' + raw + '\n```\nExplanation.',
                    '```json\n' + raw + raw + '\n```'):
        with pytest.raises(ValueError):
            adapter.parse(None, invalid)


def test_object_mode_accepts_one_whole_reply_fence_and_still_checks_the_schema():
    data, schema, answer = fixture()
    adapter = ObjectContractAdapter(schema)
    raw = json.dumps(answer, indent=2)
    assert adapter.parse(None, '```json\n' + raw + '\n```') == answer
    with pytest.raises(Exception):
        adapter.parse(None, '```json\n' + json.dumps({**answer, 'request_id': 'wrong'}) + '\n```')


def test_object_mode_checks_original_schema_before_any_wire_decoding():
    data, schema, answer = fixture()
    adapter = ObjectContractAdapter(schema)
    for invalid in ({**answer, 'request_id': 'wrong'},
                    {**answer, 'inspected_anchor_ids': []},
                    {**answer, 'witnesses': {'query-0': ['invented-source'], 'query-1': []}},
                    {**answer, 'witnesses': {'query-0': []}},
                    {**answer, 'unexpected': True}):
        with pytest.raises(jsonschema.ValidationError):
            adapter.parse(None, json.dumps(invalid))
    wire = provider_request('Check source witnesses.', {**data, 'stage_schema': schema},
        SimpleNamespace(model='deepseek/deepseek-v4-flash-0731', max_output_tokens=16384))
    assert wire['response_format'] == {'type': 'json_object'}
    payload = json.loads(wire['messages'][1]['content'])
    assert payload == {'canonical_response_contract': schema, 'request': data}
    assert wire['provider'] == {'require_parameters': True, 'allow_fallbacks': True}


def test_transport_selection_is_model_bound_and_keeps_other_routes_unchanged():
    _, schema, _ = fixture()
    for name in ('deepseek/deepseek-v4-flash-0731', 'openrouter/deepseek/deepseek-v4-flash-0731'):
        assert isinstance(source_adapter(schema, name), ObjectContractAdapter)
    for name in (None, 'qwen/qwen3.8-flash', 'moonshotai/kimi-k2.5'):
        assert source_adapter(schema, name).response_format()['type'] == 'json_schema'


@pytest.mark.parametrize('constraint, invalid', [
    ({'uniqueItems': True}, ['witness', 'witness']),
    ({'contains': {'const': 'witness'}}, ['other']),
])
def test_qwen_moves_unsupported_nested_constraints_into_the_prompt(constraint, invalid):
    schema = {
        'type': 'object', 'required': ['refs'], 'additionalProperties': False,
        'properties': {'refs': {'$ref': '#/$defs/References'}},
        '$defs': {'References': {'type': 'array', 'items': {'type': 'string'}, **constraint}},
    }
    model = 'openrouter/qwen/qwen3.8-flash'
    adapter = source_adapter(schema, model)
    assert isinstance(adapter, ObjectContractAdapter)
    wire = provider_request('Return the original witnesses.', {'stage_schema': schema},
                            SimpleNamespace(model=model, max_output_tokens=16384))
    assert wire['response_format'] == {'type': 'json_object'}
    assert json.loads(wire['messages'][1]['content'])['canonical_response_contract'] == schema
    assert adapter.parse(None, '{"refs":["witness"]}') == {'refs': ['witness']}
    with pytest.raises(jsonschema.ValidationError):
        adapter.parse(None, json.dumps({'refs': invalid}))
    assert source_adapter(schema, 'moonshotai/kimi-k2.5').response_format()['type'] == 'json_schema'


def test_qwen_keeps_native_schema_when_a_property_is_only_named_contains():
    schema = {'type': 'object', 'properties': {'contains': {'type': 'string'}}}
    assert source_adapter(schema, 'qwen/qwen3.8-flash').response_format()['type'] == 'json_schema'


def test_object_transport_keeps_verdict_evidence_and_counterexample_requirements():
    from validator.scientific_result_v1.source_tasks.contracts import DimensionCheck
    adapter = ObjectContractAdapter(DimensionCheck.model_json_schema())
    valid = {'dimension': 'NUMERIC_FIDELITY', 'status': 'PASS',
             'evidence_anchor_ids': ['source'], 'counterexamples': []}
    assert adapter.parse(None, json.dumps(valid)) == valid
    for invalid in ({**valid, 'status': 'FAIL'}, {**valid, 'evidence_anchor_ids': []}):
        with pytest.raises(jsonschema.ValidationError):
            adapter.parse(None, json.dumps(invalid))
