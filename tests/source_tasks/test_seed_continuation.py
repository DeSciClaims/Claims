"""Original commitment is carried only under explicit, identical-science approval."""
import copy
import pytest
from validator.scientific_result_v1.source_tasks.store import Store,sha,canonical
from validator.scientific_result_v1.source_tasks.sampling import seed_commitment
from validator.scientific_result_v1.source_tasks import seed_continuation as contract


def fixture(tmp_path):
    store=Store(tmp_path/'evidence');scope=(contract.PROTOCOL,'round','final','paper');secret=b's'*32
    def put(v):return store.put(v).model_dump(mode='json')
    old_settings={'implementation_digest':'1'*64,'model_routes':[{'model':'fixed'}],
        'content_weight':7,'archive_weight':2,'source_parser_digest':'2'*64,'execution_policy':{'fixed':True}}
    new_settings={**old_settings,'implementation_digest':'3'*64}
    def config(settings,factory):
        ref=put(settings)
        return {'competition_policy_runtime':{'source_sha256':{'scientific_factory.py':factory,'other.py':'a'*64}},
            'scientific_scoring':{'settings':ref,'settings_sha256':ref['sha256'],
                'first_round_scoring':{'round_id':'round'},'experimental_launch':{'round_id':'round'}},
            'worker_policy':{'dollar_limit_usd':.1}}
    old=put(config(old_settings,'4'*64));new=put(config(new_settings,'5'*64))
    packet=put({'protocol_id':contract.PROTOCOL,'paper_id':'paper','round_id':'round'});frame=put({'protocol_id':contract.PROTOCOL,'paper_id':'paper','source_packet_sha256':packet['sha256']})
    secret_ref=store.put_named('private-seeds/original',secret).model_dump(mode='json')
    original=seed_commitment(secret,scope,packet['sha256'],old['sha256'])
    prepared=put({'source_packet':packet,'source_frame':frame,'seeds_by_stage':{'final':{'secret':secret_ref,'commitment':original}}})
    store.advance('prepared-source:round:paper',None,prepared['sha256'])
    value={'kind':contract.KIND,'scope':dict(zip(('protocol_id','round_id','stage','paper_id'),scope)),
        'prepared_source':prepared,'source_packet':packet,'source_frame':frame,'original_policy':old,
        'current_policy':new,'original_commitment':original,'secret_sha256':sha(secret),'input_pool_sha256':'6'*64,
        'approved_by':'owner-approved','approved_at':1,'reason':'NONSCIENTIFIC_IMPLEMENTATION_TRANSITION','preserve':contract.PRESERVE.copy()}
    kwargs={'scope':scope,'source_packet_sha256':packet['sha256'],'source_frame_sha256':frame['sha256'],
        'current_policy_sha256':new['sha256'],'input_pool_sha256':'6'*64,'secret':secret,'original_commitment':original}
    return store,value,kwargs


def approve(store,value,kwargs):
    ref=store.put(value);store.advance(contract.key(kwargs['scope'],kwargs['current_policy_sha256']),None,ref.sha256)
    return ref


def test_explicit_original_seed_and_commitment_are_preserved(tmp_path):
    store,value,kwargs=fixture(tmp_path)
    with pytest.raises(ValueError,match='no approved continuation'):contract.verify(store,**kwargs)
    before=canonical(value);approve(store,value,kwargs)
    assert contract.verify(store,**kwargs)==value
    assert canonical(value)==before
    assert contract.commitment(kwargs['secret'],kwargs['scope'],kwargs['source_packet_sha256'],value['original_policy']['sha256'])==value['original_commitment']
    assert contract.commitment(kwargs['secret'],kwargs['scope'],kwargs['source_packet_sha256'],kwargs['current_policy_sha256'])!=value['original_commitment']


def test_current_policy_commitments_remain_ordinary(tmp_path):
    store,value,kwargs=fixture(tmp_path)
    kwargs['original_commitment']=seed_commitment(kwargs['secret'],kwargs['scope'],kwargs['source_packet_sha256'],kwargs['current_policy_sha256'])
    assert contract.verify(store,**kwargs) is None


@pytest.mark.parametrize('field,value',[('secret',b'x'*32),('source_packet_sha256','a'*64),
    ('source_frame_sha256','b'*64),('current_policy_sha256','c'*64),('input_pool_sha256','d'*64),
    ('original_commitment','e'*64),('scope',(contract.PROTOCOL,'other','final','paper')),
    ('scope',(contract.PROTOCOL,'round','screen','paper'))])
def test_changed_original_inputs_are_rejected(tmp_path,field,value):
    store,record,kwargs=fixture(tmp_path);approve(store,record,kwargs);kwargs[field]=value
    with pytest.raises((ValueError,KeyError)):contract.verify(store,**kwargs)


@pytest.mark.parametrize('change',['model','weight','parser','execution','other_code','worker_budget'])
def test_scientific_or_other_policy_changes_are_rejected(tmp_path,change):
    store,value,kwargs=fixture(tmp_path)
    new=contract.document(store,value['current_policy']);settings=contract.document(store,new['scientific_scoring']['settings'])
    if change=='model':settings['model_routes'][0]['model']='different'
    elif change=='weight':settings['content_weight']=8
    elif change=='parser':settings['source_parser_digest']='b'*64
    elif change=='execution':settings['execution_policy']={'fixed':False}
    elif change=='other_code':new['competition_policy_runtime']['source_sha256']['other.py']='b'*64
    else:new['worker_policy']['dollar_limit_usd']=1
    ref=store.put(settings).model_dump(mode='json');new['scientific_scoring']['settings']=ref;new['scientific_scoring']['settings_sha256']=ref['sha256']
    value['current_policy']=store.put(new).model_dump(mode='json');kwargs['current_policy_sha256']=value['current_policy']['sha256'];approve(store,value,kwargs)
    with pytest.raises(ValueError,match='changed'):contract.verify(store,**kwargs)


def test_superseded_preparation_and_unapproved_record_changes_are_rejected(tmp_path):
    store,value,kwargs=fixture(tmp_path);approve(store,value,kwargs)
    replacement=store.put({'different':'preparation'})
    store.advance('prepared-source:round:paper',value['prepared_source']['sha256'],replacement.sha256)
    with pytest.raises(ValueError,match='superseded'):contract.verify(store,**kwargs)


@pytest.mark.parametrize('change',['extra','approval','clock','preserve'])
def test_closed_authorization_contract(tmp_path,change):
    store,value,kwargs=fixture(tmp_path)
    if change=='extra':value['skip_checks']=True
    elif change=='approval':value['approved_by']=''
    elif change=='clock':value['approved_at']=-1
    else:value['preserve']['outputs']=False
    approve(store,value,kwargs)
    with pytest.raises(ValueError):contract.verify(store,**kwargs)


def official_fixture(tmp_path):
    from competition.scientific_production_scoring import production_policy
    store,value,kwargs=fixture(tmp_path)
    old=contract.document(store,value['original_policy']);new=contract.document(store,value['current_policy'])
    for config in (old,new):
        spec=config['scientific_scoring'];spec.pop('first_round_scoring');spec.pop('experimental_launch')
        spec['production_scoring']=production_policy('round')
        config['competition_policy_runtime']['source_sha256']['scientific_pool.py']='7'*64
    old_ref=store.put(old).model_dump(mode='json')
    new['competition_policy_runtime']['source_sha256']['scientific_pool.py']='8'*64
    new['scientific_scoring']['sampling_policy_continuation']={'kind':'claims_reference_helper_removal_v1','original_policy':old_ref}
    new_ref=store.put(new).model_dump(mode='json')
    original=seed_commitment(kwargs['secret'],kwargs['scope'],kwargs['source_packet_sha256'],old_ref['sha256'])
    prepared=contract.document(store,value['prepared_source']);prepared['seeds_by_stage']['final']['commitment']=original
    prepared_ref=store.put(prepared).model_dump(mode='json')
    store.advance('prepared-source:round:paper',value['prepared_source']['sha256'],prepared_ref['sha256'])
    value.update(original_policy=old_ref,current_policy=new_ref,prepared_source=prepared_ref,original_commitment=original)
    kwargs.update(current_policy_sha256=new_ref['sha256'],original_commitment=original)
    return store,value,kwargs


def test_official_helper_removal_preserves_the_committed_seed_and_sealed_pool(tmp_path):
    store,value,kwargs=official_fixture(tmp_path);approve(store,value,kwargs)
    assert contract.verify(store,**kwargs)==value
    with pytest.raises(ValueError):contract.verify(store,**{**kwargs,'input_pool_sha256':'9'*64})


@pytest.mark.parametrize('change',['model','parser','worker','unrelated_code','wrong_origin','missing_approval'])
def test_official_continuation_rejects_other_policy_changes(tmp_path,change):
    store,value,kwargs=official_fixture(tmp_path);new=contract.document(store,value['current_policy'])
    settings=contract.document(store,new['scientific_scoring']['settings'])
    if change=='model':settings['model_routes'][0]['model']='different'
    elif change=='parser':settings['source_parser_digest']='9'*64
    elif change=='worker':new['worker_policy']['dollar_limit_usd']=1
    elif change=='unrelated_code':new['competition_policy_runtime']['source_sha256']['other.py']='9'*64
    elif change=='wrong_origin':new['scientific_scoring']['sampling_policy_continuation']['original_policy']=value['current_policy']
    else:new['scientific_scoring'].pop('sampling_policy_continuation')
    ref=store.put(settings).model_dump(mode='json');new['scientific_scoring'].update(settings=ref,settings_sha256=ref['sha256'])
    value['current_policy']=store.put(new).model_dump(mode='json');kwargs['current_policy_sha256']=value['current_policy']['sha256'];approve(store,value,kwargs)
    with pytest.raises(ValueError):contract.verify(store,**kwargs)


def test_automatic_continuation_binds_actual_packages_without_changing_preparation(tmp_path):
    from types import SimpleNamespace
    from validator.scientific_result_v1.source_tasks.sampling_continuation import retain_for_pool
    store,value,kwargs=official_fixture(tmp_path)
    packet=contract.document(store,value['source_packet']);frame=contract.document(store,value['source_frame'])
    packages=[SimpleNamespace(model_dump=lambda **_:dict(output_alias='incumbent',original='retained')),
              SimpleNamespace(model_dump=lambda **_:dict(output_alias='challenger',original='retained'))]
    kwargs['input_pool_sha256']=sha(canonical(sorted((p.model_dump(mode='json')for p in packages),key=lambda p:p['output_alias'])))
    descriptor={'kind':'claims_reference_helper_removal_v1','original_policy':value['original_policy']}
    before=store.head('prepared-source:round:paper')
    args=dict(round_id='round',stage='final',paper_id='paper',source_packet=packet,source_frame=frame,
        packages=packages,secret=kwargs['secret'],original_commitment=kwargs['original_commitment'],current_policy_sha256=kwargs['current_policy_sha256'])
    retain_for_pool(store,descriptor,**args)
    head=store.head(contract.key(kwargs['scope'],kwargs['current_policy_sha256']))
    result=contract.verify(store,**kwargs)
    assert result['input_pool_sha256']==kwargs['input_pool_sha256']
    assert store.head('prepared-source:round:paper')==before
    retain_for_pool(store,descriptor,**args)
    assert store.head(contract.key(kwargs['scope'],kwargs['current_policy_sha256']))==head


def timing_fixture(tmp_path):
    store,value,kwargs=official_fixture(tmp_path)
    previous=value['current_policy']
    new=contract.document(store,previous)
    new['scientific_scoring']['runtime_controls']={'judging_deadline_policy':'unbounded_v1'}
    old=contract.document(store,value['original_policy'])
    old['scientific_scoring']['runtime_controls']={}
    previous_doc=contract.document(store,previous);previous_doc['scientific_scoring']['runtime_controls']={}
    original=store.put(old).model_dump(mode='json')
    previous_doc['scientific_scoring']['sampling_policy_continuation']['original_policy']=original
    previous=store.put(previous_doc).model_dump(mode='json')
    descriptor={'kind':contract.TIMING_RESTART,'original_policy':original,'previous_policy':previous}
    new['scientific_scoring']['sampling_policy_continuation']=descriptor
    current=store.put(new).model_dump(mode='json')
    original_commitment=seed_commitment(kwargs['secret'],kwargs['scope'],kwargs['source_packet_sha256'],original['sha256'])
    prepared=contract.document(store,value['prepared_source']);prepared['seeds_by_stage']['final']['commitment']=original_commitment
    prepared_ref=store.put(prepared).model_dump(mode='json')
    store.advance('prepared-source:round:paper',value['prepared_source']['sha256'],prepared_ref['sha256'])
    reason,preserve=contract.authorization(descriptor)
    value.update(original_policy=original,current_policy=current,prepared_source=prepared_ref,
                 original_commitment=original_commitment,reason=reason,preserve=preserve)
    kwargs.update(current_policy_sha256=current['sha256'],original_commitment=original_commitment)
    return store,value,kwargs


def test_timing_restart_preserves_seed_outputs_and_explicitly_replaces_deadline(tmp_path):
    store,value,kwargs=timing_fixture(tmp_path);approve(store,value,kwargs)
    assert contract.verify(store,**kwargs)==value
    assert value['preserve']=={'seed':True,'source':True,'outputs':True,'deadlines':False}


@pytest.mark.parametrize('change',['models','worker','retry','missing_timing','preserve_deadline'])
def test_timing_restart_cannot_change_other_rules(tmp_path,change):
    store,value,kwargs=timing_fixture(tmp_path)
    new=contract.document(store,value['current_policy'])
    if change=='models':
        settings=contract.document(store,new['scientific_scoring']['settings']);settings['model_routes']=['other']
        ref=store.put(settings).model_dump(mode='json');new['scientific_scoring'].update(settings=ref,settings_sha256=ref['sha256'])
    elif change=='worker':new['worker_policy']['dollar_limit_usd']=1
    elif change=='retry':new['scientific_scoring']['runtime_controls']['max_provider_attempts']=10
    elif change=='missing_timing':new['scientific_scoring']['runtime_controls'].pop('judging_deadline_policy')
    else:value['preserve']['deadlines']=True
    value['current_policy']=store.put(new).model_dump(mode='json');kwargs['current_policy_sha256']=value['current_policy']['sha256']
    approve(store,value,kwargs)
    with pytest.raises(ValueError):contract.verify(store,**kwargs)
