import copy
import hashlib
import json
from pathlib import Path
import pytest
from competition import operational_runtime as runtime
from competition.policy_runtime import policy_runtime_config
from competition.execution_policy import execution_policy
from competition.publication import canonical_sha256


def setup(tmp_path,monkeypatch):
    current=policy_runtime_config()['source_sha256']
    frozen={**current,'execution_policy.py':'a'*64}
    configuration={'competition_policy_runtime':{'source_sha256':frozen},'worker_policy':{'budget':0.1}}
    record={'round_id':'round','rules_revision':4,'configuration_sha256':canonical_sha256(configuration),
        'rules_public':{'policy':{'execution':{'schema_version':'claims_competition_execution_v1',
            'bronze_max_workers':10,'scoring_max_workers':10,'decision_max_workers':20}}}}
    value={'kind':runtime.KIND,'round_id':'round','rules_revision':4,'configuration_sha256':record['configuration_sha256'],
        'approved_by':'owner','approved_at':'2026-12-05T00:00:00Z','reason':'Scheduling and audit transport only',
        'runtime_settings':{'scoring_max_workers':30,'max_submissions_per_paper':12,'shared_max_llm_requests':1000},
        'before_implementation_digest':'b'*64,'after_implementation_digest':'c'*64,
        'competition_source_changes':{'execution_policy.py':{'before':'a'*64,'after':current['execution_policy.py']}},
        'scientific_source_changes':{}}
    path=tmp_path/'operational.json'
    def save(value):
        raw=json.dumps(value,sort_keys=True,separators=(',',':')).encode();path.write_bytes(raw);path.chmod(0o600)
        monkeypatch.setenv('CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_FILE',str(path))
        monkeypatch.setenv('CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_SHA256',hashlib.sha256(raw).hexdigest())
        runtime._read.cache_clear()
    save(value)
    return record,configuration,value,save,path


def test_operational_override_preserves_original_rules_and_identity(tmp_path,monkeypatch):
    row,config,value,_,_=setup(tmp_path,monkeypatch);before=copy.deepcopy((row,config))
    assert execution_policy(row).scoring_max_workers==30
    assert execution_policy(row).bronze_max_workers==10
    assert runtime.compatible('round',config,rules_revision=4)
    assert runtime.implementation_matches(row,'b'*64,'c'*64)
    assert not runtime.implementation_matches(row,'b'*64,'d'*64)
    assert (row,config)==before
    assert runtime.active({**row,'round_id':'another'}) is None
    assert execution_policy({**row,'round_id':'another'}).scoring_max_workers==10


def test_override_cannot_change_scientific_policy_or_unapproved_code(tmp_path,monkeypatch):
    row,config,value,save,path=setup(tmp_path,monkeypatch)
    with pytest.raises(ValueError,match='another scientific policy'):
        runtime.active({**row,'configuration_sha256':'0'*64})
    with pytest.raises(ValueError,match='another scientific policy'):
        runtime.active({**row,'rules_revision':5})
    value['runtime_settings']['max_provider_attempts']=1;save(value)
    with pytest.raises(ValueError,match='outside scheduling'):runtime.active(row)
    del value['runtime_settings']['max_provider_attempts']
    value['competition_source_changes']['scoring.py']={'before':'a'*64,'after':'b'*64};save(value)
    with pytest.raises(ValueError,match='scoring component'):runtime.active(row)


def test_record_requires_pinned_hash_and_safe_permissions(tmp_path,monkeypatch):
    row,_,_,_,path=setup(tmp_path,monkeypatch)
    path.write_text('{}');runtime._read.cache_clear()
    with pytest.raises(ValueError,match='hash mismatch'):runtime.active(row)
    path.chmod(0o666)
    with pytest.raises(ValueError,match='Unsafe'):runtime.active(row)


def test_process_mode_is_opt_in_hash_pinned_and_bounded(tmp_path,monkeypatch):
    row,_,value,save,_=setup(tmp_path,monkeypatch)
    assert 'scoring_processes'not in runtime.active(row)['runtime_settings']
    value['runtime_settings']['scoring_processes']=4;save(value)
    assert runtime.active(row)['runtime_settings']['scoring_processes']==4
    for count in (0,9,True):
        value['runtime_settings']['scoring_processes']=count;save(value)
        with pytest.raises(ValueError):runtime.active(row)
    value['runtime_settings'].update(scoring_processes=4,scoring_max_workers=3);save(value)
    with pytest.raises(ValueError,match='scheduling capacity'):runtime.active(row)


def test_only_exact_reviewed_verifier_change_is_operationally_compatible(tmp_path,monkeypatch):
    row,_,value,save,_=setup(tmp_path,monkeypatch)
    before,after=runtime.REPLAY_CARD_RECOVERY
    value['scientific_source_changes']={'source_tasks/replay.py':{'before':before,'after':after}}
    save(value)
    assert runtime.active(row)['scientific_source_changes']==value['scientific_source_changes']
    value['scientific_source_changes']['source_tasks/replay.py']['before']='a'*64
    save(value)
    with pytest.raises(ValueError,match='approved exact verifier'):runtime.active(row)


@pytest.mark.parametrize('section,name',[
    ('scientific_source_changes','source_tasks/evaluator.py'),
    ('scientific_source_changes','source_tasks/sharding.py'),
    ('competition_source_changes','scientific_verification.py')])
def test_only_exact_task_metadata_and_checkpoint_changes_are_compatible(tmp_path,monkeypatch,section,name):
    row,_,value,save,_=setup(tmp_path,monkeypatch)
    pair=runtime.TASK_METADATA_CHANGES[name] if section=='scientific_source_changes' else runtime.VERIFICATION_PREDECESSOR_CHANGE
    value[section][name]={'before':pair[0],'after':pair[1]}
    save(value)
    assert runtime.active(row)
    value[section][name]['before']='a'*64
    save(value)
    with pytest.raises(ValueError,match='approved exact'):runtime.active(row)
