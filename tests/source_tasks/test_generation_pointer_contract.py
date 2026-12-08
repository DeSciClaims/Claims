"""Smaller generation metadata keeps the original strict case whitelist."""
import copy,json
from types import SimpleNamespace
import jsonschema,pytest
from tests.source_tasks.test_case_contracts import complete_context,match_result
from validator.scientific_result_v1.source_tasks.budgeted_batches import pooled
from validator.scientific_result_v1.source_tasks.case_contracts import batch_schema,validate_case,WIRE_FORMAT
from validator.scientific_result_v1.source_tasks.contracts import MatchResponse
from validator.scientific_result_v1.source_tasks.runtime import generation_contract,provider_request


def fixture():
    data=complete_context();document=json.loads(data['original_extraction_json'])
    document['results'][0]['measurements']={str(n):n for n in range(400)}
    data['original_extraction_json']=json.dumps(document)
    payload=pooled([dict(key='case1',data=data)])
    payload.update(original_operation='source_match',budgeted_wire_format=WIRE_FORMAT,budgeted_response_format='json_object')
    schema=batch_schema(MatchResponse,payload);schema['x-claims-compact-pointer-generation']=True
    return data,payload,schema


def test_generation_is_smaller_and_does_not_mutate_canonical_case_schema():
    data,payload,schema=fixture();before=copy.deepcopy(schema)
    compact=generation_contract(schema)
    assert schema==before and len(json.dumps(compact))<len(json.dumps(schema))*.7
    valid=match_result(data);wire={'items':{'case1':valid}}
    jsonschema.validate(wire,compact)
    validate_case(json.dumps(valid),MatchResponse,data,payload,'case1')
    invalid=match_result(data,'/results/0/absent_property')
    jsonschema.validate({'items':{'case1':invalid}},compact)  # Syntax is generatable.
    with pytest.raises(jsonschema.ValidationError):
        validate_case(json.dumps(invalid),MatchResponse,data,payload,'case1')
    bad_alias=copy.deepcopy(valid);bad_alias['matches']['requirement-1'][0]['output_alias']='another-miner'
    with pytest.raises(jsonschema.ValidationError):jsonschema.validate({'items':{'case1':bad_alias}},compact)


def test_dispatch_and_preflight_render_the_compact_contract_only_when_enabled():
    _,payload,schema=fixture();route=SimpleNamespace(model='qwen/qwen3.8-flash',max_output_tokens=16384)
    wire=provider_request('Inspect original properties.',{**payload,'stage_schema':schema},route)
    actual=json.loads(wire['messages'][1]['content'])['canonical_response_contract']
    expected=generation_contract(schema);expected.pop('x-claims-budgeted-json-object',None)
    assert actual==expected
    legacy=copy.deepcopy(schema);legacy.pop('x-claims-compact-pointer-generation')
    # Without compaction the full enum is kept; only the local marker is removed.
    unmarked=json.loads(json.dumps(legacy).replace(', "x-claims-properties-only": true',''))
    assert generation_contract(legacy)==unmarked and unmarked!=legacy
    plain=copy.deepcopy(unmarked);assert generation_contract(plain) is plain
    with pytest.raises(ValueError):generation_contract({'x-claims-compact-pointer-generation':True})


def test_properties_only_rule_survives_compaction_and_marker_never_reaches_a_provider():
    _,payload,schema=fixture()
    assert '"x-claims-properties-only": true' in json.dumps(schema)
    compact=generation_contract(schema);text=json.dumps(compact)
    assert 'x-claims-properties-only' not in text
    assert 'never cite a component id from inspection_component_ids or candidate_hints by itself' in text
    route=SimpleNamespace(model='qwen/qwen3.8-flash',max_output_tokens=16384)
    wire=provider_request('Inspect original properties.',{**payload,'stage_schema':schema},route)
    assert 'x-claims-properties-only' not in json.dumps(wire)


def test_scientific_result_matches_get_no_properties_only_rule():
    data,_,_=fixture();data['task']={**data['task'],'scope_kind':'SCIENTIFIC_RESULT'}
    payload=pooled([dict(key='case1',data=data)])
    payload.update(original_operation='source_match',budgeted_wire_format=WIRE_FORMAT,budgeted_response_format='json_object')
    schema=batch_schema(MatchResponse,payload);schema['x-claims-compact-pointer-generation']=True
    text=json.dumps(generation_contract(schema))
    assert 'x-claims-properties-only' not in json.dumps(schema) and 'never cite a component id' not in text


def test_whitelist_is_unchanged_by_the_marker():
    data,payload,schema=fixture()
    # A complete component root is still rejected locally; its property still passes.
    with pytest.raises(jsonschema.ValidationError):
        validate_case(json.dumps(match_result(data,'/results/0/fields/0')),MatchResponse,data,payload,'case1')
    validate_case(json.dumps(match_result(data,'/results/0/fields/0/value')),MatchResponse,data,payload,'case1')
