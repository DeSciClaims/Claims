"""Copy-slips and stray envelope keys must not discard otherwise valid judge answers."""
import copy
import json
from types import SimpleNamespace

import jsonschema
import pytest

from validator.scientific_result_v1.source_tasks.budgeted_batches import decode_result, pooled
from validator.scientific_result_v1.source_tasks.case_contracts import (
    WIRE_FORMAT, batch_identities, case_schema, copy_garble, restore_echoes, validate_case,
)
from validator.scientific_result_v1.source_tasks.contracts import MatchResponse
from validator.scientific_result_v1.source_tasks.runtime import StrictAdapter, keyed_envelope
from tests.source_tasks.test_matching_wire_alignment import result, table_data

ALIAS = 'output-2b05fb5871213c5b687a2bab4d28f998c1ebd52b14c5ed0349c3b01fc1414812'
# A judge copying a long alias back can repeat a short hex chunk.
GARBLED = 'output-2b05fb5871213c5b3c5b687a2bab4d28f998c1ebd52b14c5ed0349c3b01fc1414812'
OTHER = 'output-41d6b958e1e475fc95c79d988b3fd64b3ec57e15b441b656914c363513bd4bf8'


def case(alias=ALIAS, tables=3):
    data = table_data()
    data['output_alias'] = alias
    data['inspection_component_ids'] = sorted(f'/tables/{i}' for i in range(tables))  # lexical: 0,1,10,11,...
    data['components'] = {f'/tables/{i}': {'declared_table_json': json.dumps({'title': f'T{i}'}),
        'original_ref': {'kind': 'json', 'output_alias': alias, 'pointer': f'/tables/{i}'}} for i in range(tables)}
    return data


def batch(*datas):
    payload = pooled([{'key': f'case-{i}', 'data': d} for i, d in enumerate(datas)])
    payload.update(original_operation='source_match', budgeted_wire_format=WIRE_FORMAT)
    return payload


def test_garbled_alias_is_restored_everywhere_and_decodes():
    data = case(); payload = batch(data)
    answer = result(data)
    answer['output_alias'] = GARBLED
    answer['matches']['table-identity'][0]['output_alias'] = GARBLED
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(answer, case_schema(MatchResponse, data))
    restored = []
    raw = validate_case(json.dumps(answer), MatchResponse, data, payload, 'case-0', restorations=restored)
    assert sorted(restored) == ['/matches/table-identity/0/output_alias', '/output_alias']
    decoded = decode_result(raw, MatchResponse, data)
    assert decoded.output_alias == ALIAS and decoded.matches[0].output_refs[0].output_alias == ALIAS


def test_numeric_order_of_inspected_ids_is_restored_to_lexical_order():
    data = case(tables=12); payload = batch(data)
    answer = result(data)
    answer['inspected_component_ids'] = [f'/tables/{i}' for i in range(12)]  # 0..11, numeric order
    assert answer['inspected_component_ids'] != data['inspection_component_ids']
    raw = validate_case(json.dumps(answer), MatchResponse, data, payload, 'case-0')
    assert json.loads(raw)['inspected_component_ids'] == data['inspection_component_ids']


@pytest.mark.parametrize('bad', ['other_case_alias', 'unrelated_alias', 'missing_id', 'extra_id'])
def test_real_identity_or_content_errors_still_fail(bad):
    data = case(); other = case(alias=OTHER); payload = batch(data, other)
    answer = result(data)
    if bad == 'other_case_alias':  # answer attached to another output in the same batch
        answer['matches']['table-identity'][0]['output_alias'] = OTHER
    elif bad == 'unrelated_alias':  # not a near-copy: a different identity, never a slip
        answer['output_alias'] = 'another-output'
    elif bad == 'missing_id':
        answer['inspected_component_ids'] = data['inspection_component_ids'][:-1]
    else:
        answer['inspected_component_ids'] = data['inspection_component_ids'] + ['/tables/99']
    with pytest.raises(jsonschema.ValidationError):
        validate_case(json.dumps(answer), MatchResponse, data, payload, 'case-0')


def test_exact_answer_is_returned_unchanged():
    data = case(); payload = batch(data)
    raw = json.dumps(result(data))
    assert validate_case(raw, MatchResponse, data, payload, 'case-0') is raw


def test_restoration_never_touches_non_identity_strings():
    schema = {'type': 'object', 'properties': {'explanation': {'type': 'string', 'const': 'x' * 70},
                                               'output_alias': {'type': 'string', 'const': ALIAS}}}
    value, restored = restore_echoes({'explanation': 'x' * 69, 'output_alias': GARBLED}, schema, set())
    assert value == {'explanation': 'x' * 69, 'output_alias': ALIAS} and restored == ['/output_alias']
    assert copy_garble(GARBLED, ALIAS) and not copy_garble(OTHER, ALIAS)
    assert {ALIAS, OTHER} <= batch_identities(batch(case(), case(alias=OTHER)))


def case_map_schema():
    return {'x-claims-case-map': True, 'type': 'object',
            'properties': {'items': {'type': 'object', 'properties': {'case-0': {'type': 'object'}}}}}


@pytest.mark.parametrize('extra', ['validation_feedback', '_meta', 'state'])
def test_stray_top_level_key_beside_items_no_longer_fails_the_batch(extra):
    text = json.dumps({'items': {'case-0': {'state': 'MATCHED'}}, extra: 'ignored'})
    parsed = StrictAdapter(case_map_schema()).parse(SimpleNamespace(), text)
    assert parsed == {'items': [{'case_id': 'case-0', 'result': {'state': 'MATCHED'}}]}


@pytest.mark.parametrize('body', [{}, {'analysis': 'no items'}, {'items': {'case-9': {}}}, {'items': []}])
def test_missing_items_or_unknown_case_still_fails(body):
    with pytest.raises(ValueError, match='unknown case or invalid envelope'):
        StrictAdapter(case_map_schema()).parse(SimpleNamespace(), json.dumps(body))
    assert keyed_envelope(body) == body


def test_source_eligibility_extra_key_no_longer_kills_the_run():
    item = {'type': 'object', 'properties': {'eligible': {'type': 'boolean'}}, 'required': ['eligible'],
            'additionalProperties': False}
    schema = {'x-claims-eligibility-map': True, 'type': 'object', 'additionalProperties': False, 'required': ['items'],
              'properties': {'items': {'type': 'object', 'properties': {'t1': item}, 'required': ['t1'],
                                       'additionalProperties': False}}}
    text = json.dumps({'items': {'t1': {'eligible': True}}, 'validation_feedback': 'echoed'})
    assert StrictAdapter(schema).parse(SimpleNamespace(), text) == {'items': [{'tile_id': 't1', 'eligible': True}]}
    bad = json.dumps({'items': {'t1': {'eligible': True, 'note': 'x'}}})
    with pytest.raises(jsonschema.ValidationError):  # case content stays strict
        StrictAdapter(schema).parse(SimpleNamespace(), bad)


def test_retry_feedback_names_the_bad_value_without_the_allowed_list():
    from validator.scientific_result_v1.source_tasks.budgeted_batches import case_feedback
    allowed = [f'/results/{i}/fields/0' for i in range(500)]
    schema = {'type': 'object', 'properties': {'refs': {'type': 'array', 'items': {'type': 'string', 'enum': allowed}}}}
    with pytest.raises(jsonschema.ValidationError) as caught:
        jsonschema.validate({'refs': ['/results/1743/fields/0/value']}, schema)
    reason = case_feedback(caught.value)['reason']
    assert '/results/1743/fields/0/value' in reason and '/refs/0' in reason
    assert '/results/499/fields/0' not in reason and len(reason) < 400
    assert case_feedback(ValueError('Batch omitted this case; other cases remain usable'))['reason'].startswith('Batch omitted')


def _pointer_failure(cited, allowed):
    schema = {'type': 'object', 'properties': {'matches': {'type': 'array', 'items': {'type': 'object',
              'properties': {'pointer': {'type': 'string', 'enum': allowed}}}}}}
    with pytest.raises(jsonschema.ValidationError) as caught:
        jsonschema.validate({'matches': [{'pointer': cited}]}, schema)
    return caught.value


def test_retry_feedback_for_an_excluded_component_root_lists_its_properties():
    from validator.scientific_result_v1.source_tasks.budgeted_batches import case_feedback
    allowed = ['/shared_context/4/fields/2/value', '/shared_context/4/fields/2/unit', '/shared_context/4/fields/2/value/0',
               *[f'/shared_context/{i}/fields/0/value' for i in range(300)]]
    reason = case_feedback(_pointer_failure('/shared_context/4/fields/2', allowed))['reason']
    assert 'complete component' in reason and 'cite pointers of objects supplied' not in reason
    assert '"/shared_context/4/fields/2/unit"' in reason and '"/shared_context/4/fields/2/value"' in reason
    assert '/shared_context/5/' not in reason and len(reason) < 700


def test_retry_feedback_for_an_invented_sub_path_lists_real_paths_of_that_object_only():
    from validator.scientific_result_v1.source_tasks.budgeted_batches import case_feedback
    allowed = ['/results/3', '/results/3/fields/0/value', '/results/3/fields/1/value', '/results/7/fields/0/value']
    reason = case_feedback(_pointer_failure('/results/3/fields/0/value/r02/cells/c06', allowed))['reason']
    assert 'not a path' in reason and '"/results/3/fields/0/value"' in reason and '/results/7' not in reason
    # Never suggests other top-level objects when the cited object is not supplied at all.
    reason = case_feedback(_pointer_failure('/results/9/fields/0', allowed))['reason']
    assert '/results/3' not in reason and '/results/7' not in reason and 'another case' in reason


def test_failed_resend_keeps_the_original_rejection_and_costs_one_call(tmp_path, monkeypatch):
    from tests.source_tasks.test_budgeted_validation import optimized, request, wire
    _, _, ops = optimized(tmp_path, monkeypatch); calls = []
    class Runtime:
        def generate(self, *, payload, **kwargs):
            calls.append(1)
            if len(calls) > 1: raise TimeoutError('provider down')
            return {'items': [wire(c, dict(task_id=c['payload']['task']['task_id'], output_alias='a', state='ABSENT',
                inspected_component_ids=['/results/0'], matches=[dict(requirement_id='r', output_refs=[])],
                explanation='x')) for c in payload['cases']]}
    ops.runtimes['PRIMARY'] = Runtime()
    def validate(response): raise ValueError('Wrong retained witness')
    with pytest.raises(ValueError, match='Wrong retained witness'):
        ops.scoped().request('PRIMARY', 'source_match', request('a', 't'), MatchResponse, validate=validate)
    assert len(calls) == 2  # original batch + exactly one re-send; the re-send is never retried


def test_archive_note_states_the_sampled_rows_so_the_sample_is_not_scored_as_the_export():
    from types import SimpleNamespace
    from validator.scientific_result_v1.source_tasks.evaluator import archive_scope_note
    base = 'Selected complete five-row source block; do not require an F per CSV cell.'
    tail = archive_scope_note(SimpleNamespace(first_data_row=5, stop_data_row=7))  # last 2 rows of a 7-row table
    assert tail.startswith(base) and 'source data rows 6 through 7' in tail
    assert 'deliberately omitted' in tail and 'row_count' in tail and 'not defects' in tail
    assert archive_scope_note(SimpleNamespace(first_data_row=None, stop_data_row=None)) == base
