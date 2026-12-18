import json
from types import SimpleNamespace

import pytest

from validator.scientific_result_v1.source_tasks.runtime import response_json
from validator.scientific_result_v1.sources import strict_json


@pytest.mark.parametrize('fence', ['```json\n', '```\n', '\r\n```json\r\n'])
def test_transport_fence_preserves_json_without_relaxing_miner_files(fence):
    raw=fence+'{"x":false,"n":1.2300}\n```\n'
    assert response_json(raw)=={'x':False,'n':1.23}
    with pytest.raises(ValueError):strict_json(raw)


@pytest.mark.parametrize('raw', [
    'Explanation\n```json\n{}\n```', '```json\n{}\n```\nExplanation',
    '```json\n{}\n```\n```json\n{}\n```', '```json\n{}{}\n```',
    '```json\n{"x":1,"x":2}\n```', '```json\n{"x":NaN}\n```',
    '```json\n{"x":1e400}\n```', '```json\n{"x":1}\n',
    '```python\n{}\n```', '```json\n{"x":\n```',
])
def test_transport_fence_rejects_ambiguous_or_malformed_content(raw):
    with pytest.raises(ValueError):response_json(raw)


def recovery_case(tmp_path,monkeypatch,*,wrong_tile=False,outer_metadata=False,list_reply=False):
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.contracts import JudgeRunReceipt
    from validator.scientific_result_v1.source_tasks.operations import Hold
    from validator.scientific_result_v1.source_tasks.preparation import prepare_paper

    store,packet,ops=fixture(tmp_path,monkeypatch)
    paid=[]
    class FencedRuntime:
        usage=[]
        def generate(self,*,payload,output_dir,stage,**kwargs):
            paid.append(stage);call=str(len(paid));output_dir.mkdir(parents=True,exist_ok=True)
            answer={'items':{t['tile_id']:{'eligible':True,'reason':'Reported result'}for t in payload['tiles']}}
            if wrong_tile:answer['items']['invented']=answer['items'].pop(next(iter(answer['items'])))
            if outer_metadata:answer['validation_feedback']='echoed transport metadata'
            if list_reply:
                answer=[{'tile_id':key,**value} for key,value in answer['items'].items()]
            text=json.dumps(answer)
            (output_dir/(call+'.response.txt')).write_text(text if outer_metadata or list_reply else '```json\n'+text+'\n```')
            self.usage.append({'stage':stage,'call_id':call,'event':'request_complete','usage':{'cost':.001,'prompt_tokens':20,'completion_tokens':30}})
            raise ValueError('Expecting value: line 1 column 1 (char 0)')
    ops.runtimes['SECONDARY']=FencedRuntime()
    kwargs=dict(store=store,packet=packet,parsed_directories={},operations=ops,stages=['screen'],policy_sha256='1'*64)
    with pytest.raises(Hold):prepare_paper(**kwargs)
    failed=[(ref,store.load(ref,JudgeRunReceipt))for ref in ops.run_refs if store.load(ref,JudgeRunReceipt).error]
    assert len(paid)==2 and len(failed)==2
    original=failed[0][1].run_id.rsplit(':',1)[0]
    # Local Store fixtures use SQL reservations; expose the authoritative head
    # used by production's RemoteStore without modifying those original attempts.
    ledger=store.put({'attempts':[{'response':None,'error':'format'}]*2})
    store.advance('model-operation:'+original,None,ledger.sha256)
    metadata=store.put({'saved_json_envelope_recovery':{'kind':'claims_saved_eligibility_list_recovery_v1' if list_reply else 'claims_saved_json_envelope_recovery_v1','requests':{original:failed[0][0].model_dump(mode='json')}}})
    ops.technical_recovery={'authorization_sha256':'a'*64,'authorized_requests':frozenset([original]),'incident_metadata_sha256':metadata.sha256}
    return store,packet,ops,kwargs,failed,paid,original,ledger.sha256


def test_complete_saved_list_recovers_with_original_bytes_and_zero_dispatch(tmp_path,monkeypatch):
    from validator.scientific_result_v1.source_tasks.contracts import FileRef,JudgeRunReceipt,SourceFrame
    from validator.scientific_result_v1.source_tasks.docling_frame import validate_docling_frame
    from validator.scientific_result_v1.source_tasks.preparation import prepare_paper
    from validator.scientific_result_v1.source_tasks.operations import retained_usage
    store,packet,ops,kwargs,failed,paid,original,head=recovery_case(tmp_path,monkeypatch,list_reply=True)
    def forbidden(**kwargs):raise AssertionError('Saved list recovery must not dispatch')
    ops.runtimes['SECONDARY']=SimpleNamespace(generate=forbidden,usage=[])
    saved,_=prepare_paper(**kwargs)
    frame=store.load(FileRef.model_validate(saved['source_frame'],strict=True),SourceFrame)
    assert validate_docling_frame(store,frame,packet)
    assert store.head('model-operation:'+original)==head and len(paid)==2
    recovered=[store.load(ref,JudgeRunReceipt)for ref in ops.run_refs if store.load(ref,JudgeRunReceipt).role=='SECONDARY' and store.load(ref,JudgeRunReceipt).error is None]
    assert len(recovered)==1 and recovered[0].raw_response==failed[0][1].raw_response
    new=next(v for v in retained_usage(store,ops.run_refs) if v['pass_id']==recovered[0].run_id)
    assert new['cost_usd']==0 and new['dispatch_outcome']=='not_dispatched'


@pytest.mark.parametrize('body', [[], [{'tile_id':'a','eligible':True,'reason':'x'}]*2,
    [{'tile_id':'invented','eligible':True,'reason':'x'}],
    [{'tile_id':'a','eligible':True,'reason':'x','extra':1}],
    [{'tile_id':'a','eligible':'false','reason':'x'}]])
def test_saved_list_rejects_missing_duplicate_unknown_and_changed_types(body):
    import jsonschema
    from validator.scientific_result_v1.source_tasks.technical_recovery import complete_eligibility_list
    schema={'type':'object','additionalProperties':False,'x-claims-eligibility-map':True,'required':['items'],
        'properties':{'items':{'type':'object','additionalProperties':False,'required':['a'],
        'properties':{'a':{'type':'object','additionalProperties':False,'required':['eligible','reason'],
        'properties':{'eligible':{'type':'boolean'},'reason':{'type':'string'}}}}}}}
    with pytest.raises((ValueError,jsonschema.ValidationError)):complete_eligibility_list({'operation':'source_eligibility','stage_schema':schema},body)


@pytest.mark.parametrize('wrapped',[False,True])
def test_saved_list_preserves_false_and_reason_verbatim(wrapped):
    from validator.scientific_result_v1.source_tasks.technical_recovery import complete_eligibility_list
    schema={'type':'object','additionalProperties':False,'x-claims-eligibility-map':True,'required':['items'],
        'properties':{'items':{'type':'object','additionalProperties':False,'required':['a'],
        'properties':{'a':{'type':'object','additionalProperties':False,'required':['eligible','reason'],
        'properties':{'eligible':{'type':'boolean'},'reason':{'type':'string'}}}}}}}
    body=[{'tile_id':'a','eligible':False,'reason':'No numerical finding; methods only.'}]
    answer=complete_eligibility_list({'operation':'source_eligibility','stage_schema':schema},{'items':body} if wrapped else body)
    assert answer=={'items':{'a':{'eligible':False,'reason':'No numerical finding; methods only.'}}}


def test_saved_source_response_recovers_without_provider_calls_and_replays(tmp_path,monkeypatch):
    from validator.scientific_result_v1.source_tasks.contracts import FileRef,JudgeRunReceipt,SourceFrame
    from validator.scientific_result_v1.source_tasks.docling_frame import validate_docling_frame
    from validator.scientific_result_v1.source_tasks.preparation import prepare_paper
    from validator.scientific_result_v1.source_tasks.operations import retained_usage
    store,packet,ops,kwargs,failed,paid,original,head=recovery_case(tmp_path,monkeypatch)
    def forbidden(**kwargs):raise AssertionError('Recovery must not make another provider call')
    ops.runtimes['SECONDARY']=SimpleNamespace(generate=forbidden,usage=[])
    saved,_=prepare_paper(**kwargs)
    assert len(paid)==2
    assert store.head('model-operation:'+original)==head
    for ref,run in failed:assert store.load(ref,JudgeRunReceipt)==run
    frame=store.load(FileRef.model_validate(saved['source_frame'],strict=True),SourceFrame)
    assert validate_docling_frame(store,frame,packet)
    recovered=[store.load(ref,JudgeRunReceipt)for ref in ops.run_refs if store.load(ref,JudgeRunReceipt).role=='SECONDARY'and store.load(ref,JudgeRunReceipt).error is None]
    assert len(recovered)==1 and recovered[0].raw_response==failed[0][1].raw_response
    assert recovered[0].run_id.rsplit(':',1)[0]!=original
    usage=retained_usage(store,ops.run_refs)
    new=next(v for v in usage if v['pass_id']==recovered[0].run_id)
    assert new['cost_usd']==0 and new['dispatch_outcome']=='not_dispatched'
    assert sum(v['cost_usd']or 0 for v in usage)==.002
    original_request=json.loads(store.read(failed[0][1].request))
    fresh=ops.scoped()
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    assert fresh.request('SECONDARY','source_eligibility',original_request['payload'],EligibilityResponse).items
    assert {run.run_id for _,run in failed}<=set(fresh.used)
    assert sum(v['cost_usd']or 0 for v in retained_usage(store,fresh.run_refs))==.002
    assert prepare_paper(**kwargs)[0]==saved


def test_saved_fence_cannot_repair_missing_or_unknown_source_tiles(tmp_path,monkeypatch):
    from validator.scientific_result_v1.source_tasks.operations import Hold
    from validator.scientific_result_v1.source_tasks.preparation import prepare_paper
    store,packet,ops,kwargs,_,paid,original,head=recovery_case(tmp_path,monkeypatch,wrong_tile=True)
    def forbidden(**kwargs):raise AssertionError('No extra provider attempt authorized')
    ops.runtimes['SECONDARY']=SimpleNamespace(generate=forbidden,usage=[])
    with pytest.raises(Hold):prepare_paper(**kwargs)
    assert store.head('prepared-source:'+packet.round_id+':'+packet.paper_id)is None
    assert store.head('model-operation:'+original)==head and len(paid)==2


def test_saved_recovery_rejects_a_different_request_or_role(tmp_path,monkeypatch):
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    from validator.scientific_result_v1.source_tasks.technical_recovery import saved_json_response
    store,_,ops,_,failed,_,original,_=recovery_case(tmp_path,monkeypatch)
    request=json.loads(store.read(failed[0][1].request))
    request['technical_recovery']={'authorization_sha256':'a'*64,'original_request_sha256':original}
    request['role']='SOURCE_READER'
    with pytest.raises(ValueError,match='changed original'):
        saved_json_response(ops,request,EligibilityResponse)


def test_object_eligibility_uses_the_same_outer_envelope_policy_as_strict_adapter():
    import jsonschema
    from validator.scientific_result_v1.source_tasks.runtime import ObjectContractAdapter,StrictAdapter
    item={'type':'object','additionalProperties':False,'required':['eligible','reason'],
          'properties':{'eligible':{'type':'boolean'},'reason':{'type':'string'}}}
    items={'type':'object','additionalProperties':False,'required':['t1'],'properties':{'t1':item}}
    schema={'type':'object','additionalProperties':False,'x-claims-eligibility-map':True,
            'properties':{'items':items},'required':['items']}
    body={'items':{'t1':{'eligible':False,'reason':'No reported result'}},'validation_feedback':'echo'}
    for adapter in [ObjectContractAdapter(schema),StrictAdapter(schema)]:
        assert adapter.parse(None,json.dumps(body))=={'items':[{'tile_id':'t1','eligible':False,'reason':'No reported result'}]}
        body['items']['t1']['unknown']='still rejected'
        with pytest.raises(jsonschema.ValidationError):adapter.parse(None,json.dumps(body))
        del body['items']['t1']['unknown']


def test_saved_outer_metadata_recovery_and_parent_cached_recovery(tmp_path,monkeypatch):
    from validator.scientific_result_v1.source_tasks.preparation import prepare_paper
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    store,_,ops,kwargs,failed,paid,_,_=recovery_case(tmp_path,monkeypatch,outer_metadata=True)
    def forbidden(**kwargs):raise AssertionError('No new model call')
    ops.runtimes['SECONDARY']=SimpleNamespace(generate=forbidden,usage=[])
    prepare_paper(**kwargs)
    parent=ops.technical_recovery
    fresh=ops.scoped();fresh.technical_recovery={**parent,'authorization_sha256':'b'*64,'parents':(parent,)}
    request=json.loads(store.read(failed[0][1].request))
    answer=fresh.request('SECONDARY','source_eligibility',request['payload'],EligibilityResponse)
    assert answer.items and len(paid)==2
    assert {run.run_id for _,run in failed}<=set(fresh.used)
