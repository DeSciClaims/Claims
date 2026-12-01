"""Normal incumbent scoring is explicit, official and remains failure tolerant."""
import copy
import pytest
from competition.scientific_production_scoring import production_policy,KIND
from competition.scientific_first_round import configured_policy,validate_policy
from competition.scientific_eligibility import required_eligible_papers
from competition import scientific_factory as factory
from tests.test_competition_optimized_activation import activated
from validator.scientific_result_v1.source_tasks.budgeted_validation import PRODUCTION_PROFILE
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


def test_official_mainnet_accepts_incumbent_and_optimized_runtime(tmp_path,monkeypatch):
    row,config=activated(tmp_path,monkeypatch);store=factory.RemoteStore(None,None)
    snapshots={m:{'id':m,'architecture':{'input_modalities':['text']},'endpoints':[dict(provider_name='fixture',supported_parameters=['structured_outputs'],context_length=262144,max_completion_tokens=32768)]}for m in set(MODELS.values())}
    settings,ref=freeze_settings(store,route_snapshots=snapshots,execution_policy={'mode':'official_scientific_production','budgeted_validation':dict(PRODUCTION_PROFILE)},sealed_evaluation_timeout_seconds=7200)
    spec=config['scientific_scoring'];spec.pop('first_round_scoring');spec.pop('experimental_launch')
    spec['runtime_controls']['kind']='claims_scientific_runtime_controls_v1'
    spec.update(production_scoring=production_policy(row['round_id']),optimized_validation=dict(PRODUCTION_PROFILE),settings=ref.model_dump(mode='json'),settings_sha256=sha(canonical(settings)))
    row['incumbent_hotkey']='verified-previous-winner';row['configuration_sha256']=sha(canonical(config))
    result=factory.create_scientific_policy(row,object(),config)
    ops=result.evaluate_pool.operations_for_paper(row['round_id'],'prescreen','paper',row['configuration_sha256'])
    assert ops.budgeted_profile==PRODUCTION_PROFILE and ops.gate.limit==500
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
