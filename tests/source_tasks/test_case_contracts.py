"""Bindings, source scope and partial-result isolation for the recorded failures."""
import copy
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import jsonschema
import pytest

from tests.source_tasks.test_budgeted_validation import optimized, request, wire
from validator.scientific_result_v1.source_tasks.budgeted_batches import pooled, structured_response, decode_result
from validator.scientific_result_v1.source_tasks.case_contracts import batch_schema, case_schema, WIRE_FORMAT, portable_unions
from validator.scientific_result_v1.source_tasks.contracts import MatchResponse, JudgeResponse
from validator.scientific_result_v1.source_tasks.runtime import source_adapter, SourceTaskRuntime, provider_request
from validator.scientific_result_v1.source_tasks.store import canonical, sha


def complete_context():
    original = {'results': [{'context': 'adults', 'fields': [{'value': 3.5, 'unit': 'mg'}],
                             'closure': {'core_ids': ['field-1']}}]}
    ids = ['/results/0', '/results/0/fields/0', '/results/0/closure']
    return dict(task={'task_id': 'task-1', 'scope_kind': 'SOURCE_CONTEXT'}, output_alias='miner-1',
                scan_scope='COMPLETE_ORIGINAL_JSON', original_extraction_json=json.dumps(original),
                inspection_component_ids=ids, inspection_manifest_sha256=sha(canonical(ids)),
                required_requirement_ids=['requirement-1'], authoritative_evidence={'anchors': []})


def match_result(data, pointer='/results/0/context'):
    return dict(task_id=data['task']['task_id'], output_alias=data['output_alias'], state='MATCHED',
                inspected_component_ids={'manifest_sha256': data['inspection_manifest_sha256']},
                matches={'requirement-1': [dict(kind='json', output_alias=data['output_alias'], pointer=pointer)]},
                explanation='Inspected the complete original and matched its context property.')


def test_case_contract_reproduces_and_prevents_reference_alias_and_inspection_failures():
    data=complete_context();schema=case_schema(MatchResponse,data);valid=match_result(data)
    jsonschema.validate(valid,schema)
    for pointer in ('/results/0', '/results/0/fields/0', '/results/9/context'):
        with pytest.raises(jsonschema.ValidationError):jsonschema.validate(match_result(data,pointer),schema)
    # A closure can itself be a literal property as well as an indexed view.
    jsonschema.validate(match_result(data,'/results/0/closure'),schema)
    for mutate in ('missing_alias','wrong_alias','short_inspection','wrong_manifest'):
        bad=copy.deepcopy(valid)
        if mutate=='missing_alias':del bad['matches']['requirement-1'][0]['output_alias']
        if mutate=='wrong_alias':bad['matches']['requirement-1'][0]['output_alias']='other-miner'
        if mutate=='short_inspection':bad['inspected_component_ids']=['/results/0']
        if mutate=='wrong_manifest':bad['inspected_component_ids']={'manifest_sha256':'0'*64}
        with pytest.raises(jsonschema.ValidationError):jsonschema.validate(bad,schema)
    decoded=decode_result(json.dumps(valid),MatchResponse,data)
    assert decoded.inspected_component_ids==data['inspection_component_ids']


@pytest.mark.parametrize('model',['qwen/qwen3.8-flash','deepseek/deepseek-v4-flash-0731'])
def test_keyed_batch_keeps_present_invalid_children_and_reports_missing_cases(model):
    data=complete_context();payload=pooled([dict(key=key,data=data)for key in ('a','b','c')])
    payload.update(original_operation='source_match',budgeted_wire_format=WIRE_FORMAT,budgeted_response_format='json_object')
    schema=batch_schema(MatchResponse,payload);adapter=source_adapter(schema,model)
    complete={'items':{key:match_result(data)for key in ('a','b','c')}}
    jsonschema.validate(complete,schema)
    partial={'items':{'a':match_result(data),'b':'malformed child'}}
    with pytest.raises(jsonschema.ValidationError):jsonschema.validate(partial,schema)
    decoded=adapter.parse(None,json.dumps(partial))
    assert decoded['items']==[dict(case_id='a',result=partial['items']['a']),dict(case_id='b',result='malformed child')]
    assert all(item['case_id']!='c'for item in decoded['items'])
    fenced=adapter.parse(None,'```json\n'+json.dumps(complete,indent=2)+'\n```')
    assert fenced==adapter.parse(None,json.dumps(complete))
    for bad in ('```json\n{"items":{"a":{},"a":{}}}\n```','{"items":{"a":{},"a":{}}}',
                '{"items":{"unknown-case":{}}}','```json\n{"items":{"unknown-case":{}}}\n```'):
        with pytest.raises(ValueError):adapter.parse(None,bad)


def test_malformed_child_and_missing_case_do_not_discard_or_redispatch_valid_sibling(tmp_path,monkeypatch):
    _,_,ops=optimized(tmp_path,monkeypatch);calls=[]
    class Runtime:
        def generate(self,*,payload,**kwargs):
            cases={c['payload']['task']['task_id']:c for c in payload['cases']};calls.append(sorted(cases))
            items=[]
            if 'good' in cases:
                items.append(wire(cases['good'],dict(task_id='good',output_alias='a',state='ABSENT',
                    inspected_component_ids=['/results/0'],matches={'r':[]},explanation='No original match')))
            if 'malformed' in cases:items.append({'case_id':cases['malformed']['case_id'],'result':None})
            return {'items':items}
    ops.runtimes['PRIMARY']=Runtime()
    def call(name):return ops.scoped().request('PRIMARY','source_match',request('a',name),MatchResponse)
    with ThreadPoolExecutor(max_workers=3)as pool:
        tasks={key:pool.submit(call,key)for key in ('good','malformed','missing')}
        assert tasks['good'].result().state=='ABSENT'
        with pytest.raises(jsonschema.ValidationError)as invalid:tasks['malformed'].result()
        from validator.scientific_result_v1.source_tasks.failure_tolerance import failure
        assert failure(ops,invalid.value,'VERIFICATION').code=='RESPONSE_INVALID'
        with pytest.raises(ValueError,match='omitted'):tasks['missing'].result()
    # The valid sibling is never re-sent; the two rejected cases are re-sent together, once.
    assert calls==[['good','malformed','missing'],['malformed','missing']]
    assert call('good').state=='ABSENT'and len(calls)==2


def test_real_dspy_transport_decodes_keyed_cases_and_matches_preflight(tmp_path,monkeypatch):
    data=complete_context();payload=pooled([dict(key='case-1',data=data)])
    payload.update(original_operation='source_match',budgeted_wire_format=WIRE_FORMAT,budgeted_response_format='json_object')
    schema=batch_schema(MatchResponse,payload);model_payload={**payload,'stage_schema':schema};sent=[]
    async def send(client,request,*args,**kwargs):
        body=json.loads(request.content);sent.append(body)
        return httpx.Response(200,request=request,json={'id':'offline','object':'chat.completion','created':1,
            'model':body['model'],'choices':[{'index':0,'finish_reason':'stop','message':{
                'role':'assistant','content':json.dumps({'items':{'case-1':match_result(data)}})}}],
            'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2}})
    monkeypatch.setattr(httpx.AsyncClient,'send',send)
    runtime=SourceTaskRuntime(model='deepseek/deepseek-v4-flash-0731',api_key='test',reasoning_effort='none')
    answer=runtime.generate(instructions='Inspect each case independently.',payload=model_payload,output_dir=tmp_path,stage='batch-probe')
    parsed=structured_response(MatchResponse).model_validate(answer,strict=True)
    assert parsed.items[0].case_id=='case-1'and parsed.items[0].result==match_result(data)
    expected=provider_request('Inspect each case independently.',model_payload,
        SimpleNamespace(model=runtime.model,max_output_tokens=runtime.max_tokens),reasoning_effort='none')
    assert len(sent)==1 and {key:sent[0][key]for key in expected}==expected


def test_judge_counterexamples_require_the_explicit_correct_output_alias():
    data=dict(task={'task_id':'t'},packet={'packet_id':'p','output_alias':'miner-1'},
        required_dimensions=['NUMERIC_FIDELITY'],authoritative_evidence={'anchors':[{'anchor_id':'s'}]})
    result=dict(task_id='t',packet_id='p',outcome='ASSESSED',checks={'NUMERIC_FIDELITY':dict(
        dimension='NUMERIC_FIDELITY',status='FAIL',evidence_anchor_ids=['s'],counterexamples=[dict(
            code='VALUE',rule_ids=['V09'],description='Reported quantity differs.',evidence_anchor_ids=['s'],
            output_refs=[dict(kind='json',output_alias='miner-1',pointer='/results/0/fields/0/value')],
            missing_requirement_id=None)])},evidence_requests=[],target_issue=None,unresolved_reason=None,technical_error=None)
    schema=case_schema(JudgeResponse,data);jsonschema.validate(result,schema)
    for alias in (None,'other-miner'):
        invalid=copy.deepcopy(result);ref=invalid['checks']['NUMERIC_FIDELITY']['counterexamples'][0]['output_refs'][0]
        if alias is None:del ref['output_alias']
        else:ref['output_alias']=alias
        with pytest.raises(jsonschema.ValidationError):jsonschema.validate(invalid,schema)
    batch=pooled([dict(key='judge-1',data=data),dict(key='judge-2',data={**data,'task':{'task_id':'t2'}})])
    batch.update(original_operation='primary_verify',budgeted_wire_format=WIRE_FORMAT,budgeted_response_format='json_object')
    bound=batch_schema(JudgeResponse,batch)
    jsonschema.validate({'items':{'judge-1':result,'judge-2':{**result,'task_id':'t2'}}},bound)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({'items':{'judge-1':result,'judge-2':result}},bound)


def test_csv_only_packet_can_report_a_real_table_failure(monkeypatch):
    from validator.scientific_result_v1.source_tasks import transport
    monkeypatch.setattr(transport,'audit_packet',lambda _:SimpleNamespace(
        objects=[],relations=[],context_headers=[],csv_blocks=[SimpleNamespace(
            filename='data.csv',first_row=1,rows=[['3.5']],header=['Estimate'])]))
    data=dict(task={'task_id':'t'},packet={'protocol_id':'test','packet_id':'p','output_alias':'a'},
        required_dimensions=['TABLE_FIDELITY'],authoritative_evidence={'anchors':[{'anchor_id':'s'}]})
    result=dict(task_id='t',packet_id='p',outcome='ASSESSED',checks={'TABLE_FIDELITY':dict(
        dimension='TABLE_FIDELITY',status='FAIL',evidence_anchor_ids=['s'],counterexamples=[dict(
            code='VALUE',rule_ids=['V23'],description='CSV value differs from the source.',evidence_anchor_ids=['s'],
            output_refs=[dict(kind='csv',output_alias='a',filename='data.csv',row=1,column=0)],missing_requirement_id=None)])},
        evidence_requests=[],target_issue=None,unresolved_reason=None,technical_error=None)
    schema=case_schema(JudgeResponse,data);jsonschema.validate(result,schema)
    invalid=copy.deepcopy(result);invalid['checks']['TABLE_FIDELITY']['counterexamples'][0]['output_refs'][0]['row']=99
    with pytest.raises(jsonschema.ValidationError):jsonschema.validate(invalid,schema)


def test_portable_reference_unions_are_equivalent_and_overlapping_unions_are_rejected():
    schema={'$defs':{name:{'type':'object','properties':{'kind':{'const':name}},'required':['kind'],
        'additionalProperties':False}for name in ('json','csv')},'oneOf':[{'$ref':'#/$defs/'+name}for name in ('json','csv')],
        'discriminator':{'propertyName':'kind'}}
    original=copy.deepcopy(schema);converted=portable_unions(schema)
    assert 'oneOf'not in converted and 'discriminator'not in converted and schema==original
    for candidate in ({'kind':'json'},{'kind':'csv'}):
        jsonschema.validate(candidate,schema);jsonschema.validate(candidate,converted)
    for invalid in ({'kind':'unknown'},{'kind':'json','extra':True},{}):
        for contract in (schema,converted):
            with pytest.raises(jsonschema.ValidationError):jsonschema.validate(invalid,contract)
    with pytest.raises(ValueError,match='disjoint'):portable_unions({'oneOf':[{'type':'string'},{'type':'string'}]})


def test_family_failure_requires_two_distinct_result_roots_and_v10(monkeypatch):
    from validator.scientific_result_v1.source_tasks import transport
    roots=['/results/0','/results/1']
    objects=[SimpleNamespace(kind='RESULT',original_ref=SimpleNamespace(pointer=root),
        model_dump=lambda **_: {}) for root in roots]
    monkeypatch.setattr(transport,'audit_packet',lambda _:SimpleNamespace(
        objects=objects,relations=[],context_headers=[],csv_blocks=[]))
    data=dict(task={'task_id':'t'},packet={'protocol_id':'test','packet_id':'p','output_alias':'a'},
        required_dimensions=['GROUPING_CONFORMANCE'],authoritative_evidence={'anchors':[{'anchor_id':'s'}]})
    counter=dict(code='SOURCE_SEPARATE',rule_ids=['V10'],description='Two distinct results were merged.',
        evidence_anchor_ids=['s'],output_refs=[dict(kind='json',output_alias='a',pointer=p)for p in roots],
        missing_requirement_id=None)
    result=dict(task_id='t',packet_id='p',outcome='ASSESSED',checks={'GROUPING_CONFORMANCE':dict(
        dimension='GROUPING_CONFORMANCE',status='FAIL',evidence_anchor_ids=['s'],counterexamples=[counter])},
        evidence_requests=[],target_issue=None,unresolved_reason=None,technical_error=None)
    schema=case_schema(JudgeResponse,data);jsonschema.validate(result,schema)
    for refs,rules in ((counter['output_refs'][:1],['V10']),([counter['output_refs'][0]]*2,['V10']),
                       (counter['output_refs'],['V09'])):
        bad=copy.deepcopy(result);c=bad['checks']['GROUPING_CONFORMANCE']['counterexamples'][0]
        c.update(output_refs=refs,rule_ids=rules)
        with pytest.raises(jsonschema.ValidationError):jsonschema.validate(bad,schema)
    objects.pop()
    with pytest.raises(jsonschema.ValidationError):jsonschema.validate(result,case_schema(JudgeResponse,data))
