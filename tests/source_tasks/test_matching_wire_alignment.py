"""One keyed matching contract from prompt through strict canonical decoding."""
import copy
import json
from types import SimpleNamespace

import jsonschema
import pytest

from validator.scientific_result_v1.source_tasks.budgeted_batches import (
    case_instructions, decode_result, pooled, structured_response,
)
from validator.scientific_result_v1.source_tasks.case_contracts import (
    WIRE_FORMAT, batch_schema, case_schema, validate_case,
)
from validator.scientific_result_v1.source_tasks.contracts import JsonRef, MatchResponse
from validator.scientific_result_v1.source_tasks.runtime import source_adapter, provider_request
from validator.scientific_result_v1.source_tasks.table_matching import resolve_table
from tests.source_tasks.test_budgeted_validation import optimized


def table_data():
    return {'task': {'task_id': 'inventory-d1-table1'}, 'output_alias': 'assigned-output',
        'scan_scope': 'TABLE_IDENTITY_ONLY', 'required_requirement_ids': ['table-identity'],
        'inspection_component_ids': ['/tables/0', '/tables/1'],
        'components': {f'/tables/{i}': {'declared_table_json': json.dumps({'title': title}),
            'original_ref': {'kind': 'json', 'output_alias': 'assigned-output', 'pointer': f'/tables/{i}'}}
            for i, title in enumerate(['Demographic characteristics', 'Results and complications'])},
        'authoritative_evidence': {'anchors': []}}


def result(data, refs=None, state='MATCHED'):
    return {'task_id': data['task']['task_id'], 'output_alias': data['output_alias'],
        'state': state, 'inspected_component_ids': data['inspection_component_ids'],
        'matches': {'table-identity': refs if refs is not None else [
            {'kind': 'json', 'output_alias': data['output_alias'], 'pointer': '/tables/1'}]},
        'explanation': 'Inspected both original declarations and selected the matching source table.'}


def test_same_correct_table_with_extra_wrapper_is_rejected_without_repair():
    data = table_data()
    canonical_schema = MatchResponse.model_json_schema()
    schema = case_schema(MatchResponse, data)
    direct = result(data)
    jsonschema.validate(direct, schema)
    canonical = decode_result(json.dumps(direct), MatchResponse, data)
    assert canonical.matches[0].requirement_id == 'table-identity'
    assert canonical.matches[0].output_refs[0].pointer == '/tables/1'
    assert canonical.output_alias == data['output_alias']
    wrapped = copy.deepcopy(direct)
    wrapped['matches']['table-identity'] = [{'output_refs': direct['matches']['table-identity']}]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(wrapped, schema)
    # Unused internal wrappers cannot confuse generation. Internal validation
    # still retains its full canonical contract and is not weakened.
    assert 'RequirementMatch' not in schema['$defs'] and 'CsvRef' not in schema['$defs']
    assert MatchResponse.model_json_schema() == canonical_schema
    assert 'RequirementMatch' in canonical_schema['$defs']


@pytest.mark.parametrize('bad', ['wrong_alias', 'field_pointer', 'root_string', 'missing_requirement'])
def test_keyed_contract_keeps_owner_pointer_and_requirement_guards(bad):
    data = table_data()
    answer = result(data)
    if bad == 'wrong_alias':
        answer['matches']['table-identity'][0]['output_alias'] = 'another-miner'
    elif bad == 'field_pointer':
        answer['matches']['table-identity'][0]['pointer'] = '/results/0/fields/0'
    elif bad == 'root_string':
        answer['matches']['table-identity'] = ['/tables/1']
    else:
        answer['matches'] = {}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(answer, case_schema(MatchResponse, data))


def test_absence_is_explicit_empty_array_and_decodes_to_internal_empty_match():
    data = table_data()
    answer = result(data, refs=[], state='ABSENT')
    jsonschema.validate(answer, case_schema(MatchResponse, data))
    canonical = decode_result(json.dumps(answer), MatchResponse, data)
    assert canonical.state == 'ABSENT'
    assert len(canonical.matches) == 1 and canonical.matches[0].output_refs == []


def test_actual_batch_prompt_schema_and_adapter_use_one_keyed_shape(tmp_path, monkeypatch):
    _, _, ops = optimized(tmp_path, monkeypatch)
    data = table_data()
    payload = pooled([{'key': 'case-one', 'data': data}])
    payload.update(original_operation='source_match', budgeted_wire_format=WIRE_FORMAT,
        budgeted_response_format='json_object', case_instructions=case_instructions('source_match', WIRE_FORMAT))
    prepared = ops.prepare_request('PRIMARY', 'budgeted_structured_batch', payload, structured_response(MatchResponse))
    messages = provider_request(prepared['instructions'], {**prepared['payload'], 'stage_schema': prepared['stage_schema']},
                                ops.routes['PRIMARY'])['messages']
    text = '\n'.join(m['content'] for m in messages)
    for conflicting in ['Each match\ncontains requirement_id and output_refs', 'explicit output_refs:[]',
                        'matches[].output_refs', 'RequirementMatch', 'canonical LIST', 'Older typed_json_items_v1']:
        assert conflicting not in text
    assert 'flat ARRAY' in text
    assert '"matches":{"table-identity":[]}' in prepared['payload']['case_instructions']
    assert 'SHORTLIST_ONLY_NOT_EXHAUSTIVE' in text
    assert 'TABLE_IDENTITY_ONLY overrides' in text
    assert 'Do not require numerical agreement' in text
    assert 'Every FAIL needs' in text
    answer = {'items': {'case-one': result(data)}}
    schema = batch_schema(MatchResponse, payload)
    jsonschema.validate(answer, schema)
    adapter = source_adapter(prepared['stage_schema'], ops.routes['PRIMARY'].model)
    parsed = adapter.parse(SimpleNamespace(), json.dumps(answer))
    assert len(parsed['items']) == 1
    validate_case(json.dumps(result(data)), MatchResponse, data, payload, 'case-one')
    # Selecting the legacy path explicitly preserves its existing prompt.
    assert 'Each match\ncontains requirement_id and output_refs' in case_instructions('source_match', 'typed_json_items_v1')


def test_primary_and_secondary_bind_table_through_real_batch_decoder(tmp_path, monkeypatch):
    _, _, ops = optimized(tmp_path, monkeypatch)
    owner = 'assigned-output'
    refs = [JsonRef(kind='json', output_alias=owner, pointer=f'/tables/{i}') for i in range(2)]
    declarations = [{'title': 'Demographic characteristics', 'columns': [{'role': 'label'}]},
                    {'title': 'Results and complications', 'columns': [{'role': 'label'}]}]
    objects = [SimpleNamespace(kind='TABLE', original_ref=ref, object_id=f'table{i}') for i, ref in enumerate(refs)]
    index = SimpleNamespace(objects=objects, originals={f'table{i}': (None, declaration) for i, declaration in enumerate(declarations)},
        package=SimpleNamespace(csv={'table0': [['label'], ['Demographic row']], 'table1': [['label'], ['Result row']]}),
        doc=SimpleNamespace(literal=lambda pointer: json.dumps(declarations[int(pointer.rsplit('/', 1)[1])])),
        alias=owner, document_uid_by_source={'S001': 'document1'})
    task = SimpleNamespace(task_id='inventory-d1-table1', model_dump=lambda **kwargs: {'task_id': 'inventory-d1-table1'})
    calls = []
    class Runtime:
        def generate(self, *, instructions, payload, **kwargs):
            calls.append(payload)
            assert 'Each match\ncontains requirement_id and output_refs' not in payload['case_instructions']
            assert 'explicit output_refs:[]' not in instructions
            return {'items': [{'case_id': case['case_id'], 'result': result({**case['payload'],
                'inspection_component_ids': ['/tables/0', '/tables/1']})} for case in payload['cases']]}
    ops.runtimes['PRIMARY'] = Runtime()
    ops.runtimes['SECONDARY'] = Runtime()
    assert resolve_table(index, ops, task, {'anchors': []}) == {'table1'}
    assert len(calls) == 2
