"""Normal incumbent scoring is explicit, official and remains failure tolerant."""
import copy
import pytest
from competition.scientific_production_scoring import production_policy,KIND
from competition.scientific_first_round import configured_policy,validate_policy
from competition.scientific_eligibility import required_eligible_papers
from competition import scientific_factory as factory
from tests.test_competition_optimized_activation import activated
from validator.scientific_result_v1.source_tasks.budgeted_validation import PRODUCTION_PROFILE,PRODUCTION_V2_PROFILE
from validator.scientific_result_v1.source_tasks.configuration import freeze_settings,MODELS
from validator.scientific_result_v1.source_tasks.store import sha,canonical


def test_official_policy_is_round_bound_and_has_no_advisory_flag():
    policy=production_policy('round');config={'scientific_scoring':{'production_scoring':policy}}
    assert configured_policy(config,'round')==policy
    assert policy['coverage_threshold_behavior']=='report_only'
    assert policy['unresolved_credit']=='zero' and policy['retain_unresolved_denominators']
    assert 'advisory' not in canonical(policy).decode()
    for mutate in [{'round_id':'other'},{'unresolved_credit':'one'},{'retain_unresolved_denominators':False}]:
        with pytest.raises(ValueError):validate_policy({**policy,**mutate},'round')
    for old in ['first_round_scoring','experimental_launch']:
        mixed=copy.deepcopy(config);mixed['scientific_scoring'][old]={'round_id':'round'}
        with pytest.raises(ValueError):configured_policy(mixed,'round')


@pytest.mark.parametrize('production,timeout',[(PRODUCTION_PROFILE,120),(PRODUCTION_V2_PROFILE,150)],ids=['v1','v2_chunked_150s'])
def test_official_mainnet_accepts_incumbent_and_optimized_runtime(tmp_path,monkeypatch,production,timeout):
    row,config=activated(tmp_path,monkeypatch);store=factory.RemoteStore(None,None)
    snapshots={m:{'id':m,'architecture':{'input_modalities':['text']},'endpoints':[dict(provider_name='fixture',supported_parameters=['structured_outputs'],context_length=262144,max_completion_tokens=32768)]}for m in set(MODELS.values())}
    settings,ref=freeze_settings(store,route_snapshots=snapshots,execution_policy={'mode':'official_scientific_production','budgeted_validation':dict(production)},sealed_evaluation_timeout_seconds=7200,request_timeout_seconds=timeout)
    spec=config['scientific_scoring'];spec.pop('first_round_scoring');spec.pop('experimental_launch')
    spec['runtime_controls']['kind']='claims_scientific_runtime_controls_v1'
    spec.update(production_scoring=production_policy(row['round_id']),optimized_validation=dict(production),settings=ref.model_dump(mode='json'),settings_sha256=sha(canonical(settings)))
    row['incumbent_hotkey']='verified-previous-winner';row['configuration_sha256']=sha(canonical(config))
    result=factory.create_scientific_policy(row,object(),config)
    ops=result.evaluate_pool.operations_for_paper(row['round_id'],'prescreen','paper',row['configuration_sha256'])
    assert ops.budgeted_profile==production and ops.gate.limit==500
    assert {r.request_timeout_seconds for r in settings.model_routes}=={timeout}
    assert ops.failure_tolerance_policy['minimum_resolved_fraction']=='4/5'
    assert result.evaluate_pool.first_round_scoring['kind']==KIND
    spec.pop('production_scoring');row['configuration_sha256']=sha(canonical(config))
    with pytest.raises(ValueError,match='requires official'):factory.create_scientific_policy(row,object(),config)


@pytest.mark.parametrize('stage,planned,minimum',[('prescreen',20,10),('screen',120,60),('final',500,250)])
def test_official_half_sample_minimum_is_explicit(stage,planned,minimum):
    config={'scientific_scoring':{'production_scoring':production_policy('round'),'recovery':{'eligibility':{
        'schema_version':'claims_common_eligibility_v3','round_id':'round','minimum_fraction':{'numerator':1,'denominator':2},
        'minimum_papers_by_stage':{'prescreen':10,'screen':60,'final':250}}}}}
    assert required_eligible_papers(config,'mainnet',stage,planned)==minimum
    config['scientific_scoring']['recovery']['eligibility']['round_id']='other'
    with pytest.raises(ValueError):required_eligible_papers(config,'mainnet',stage,planned)


def test_v2_production_profile_is_the_chunked_profile_made_eligible():
    from validator.scientific_result_v1.source_tasks.budgeted_validation import CHUNKED_PROFILE,profile
    assert profile(PRODUCTION_V2_PROFILE)==PRODUCTION_V2_PROFILE and PRODUCTION_V2_PROFILE['competition_eligible'] is True
    assert {k:v for k,v in PRODUCTION_V2_PROFILE.items() if k not in {'kind','competition_eligible'}}=={k:v for k,v in CHUNKED_PROFILE.items() if k not in {'kind','competition_eligible'}}
    assert 'reference_handles' not in PRODUCTION_V2_PROFILE and 'prompt_cache_layout' not in PRODUCTION_V2_PROFILE


def test_reduced_official_stage_plan():
    from competition.round_evaluation import round_evaluation, stages_for_round
    config={'scientific_scoring':{'production_scoring':production_policy('round'),'recovery':{'eligibility':{'schema_version':'claims_common_eligibility_v4','round_id':'round','minimum_fraction':{'numerator':1,'denominator':2},'minimum_papers_by_stage':{'prescreen':10,'screen':30,'final':125}}}}}
    eligibility=config["scientific_scoring"]["recovery"]["eligibility"]
    eligibility.update(schema_version="claims_common_eligibility_v4",minimum_papers_by_stage={"prescreen":10,"screen":30,"final":125})
    record={"round_id":"round","network":"mainnet","incumbent_hotkey":"incumbent","rules_public":{"configuration":config,"policy":{"validation_protocol":"claims-source-task-v1","winner_selection":"silver_tiebreak","evaluation":{"schema_version":"claims_competition_evaluation_v1","mode":"production","required_challengers":1,"stages":[{"name":"prescreen","papers":20,"advance_top":12,"max_per_team":2},{"name":"screen","papers":60,"advance_top":3,"max_per_team":1},{"name":"final","papers":250}]}}}}
    assert round_evaluation(record)
    for stage,planned,minimum in [("prescreen",20,10),("screen",60,30),("final",250,125)]:
        assert required_eligible_papers(config,"mainnet",stage,planned)==minimum
    assert stages_for_round(record,3)==("final",)
    assert stages_for_round(record,12)==("screen","final")
    eligibility["round_id"]="other"
    with pytest.raises(ValueError): round_evaluation(record)
    eligibility["round_id"]="round"
    eligibility["schema_version"]="claims_common_eligibility_v3"
    with pytest.raises(ValueError): round_evaluation(record)
