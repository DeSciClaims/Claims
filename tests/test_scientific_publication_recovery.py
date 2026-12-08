import copy,hashlib,json
from contextlib import contextmanager
from types import SimpleNamespace
import pytest
from competition.publication import canonical_sha256
from competition.scientific_publication_recovery import AuditedPublicationResume
from competition import scientific_lineage as lineage
from validator.scientific_result_v1.source_tasks.store import canonical,sha
from validator.scientific_result_v1.source_tasks.contracts import SampledSilverReceipt
from scripts import scientific_preparation_exclusion_reader as prep


@pytest.fixture
def setup(tmp_path,monkeypatch):
    record={'round_id':'round','status':'final','network':'mainnet','configuration_sha256':'c'*64,'rules_revision':4,
        'rules_public':{'policy':{'validation_protocol':'claims-source-task-v1'}}}
    entries=[{'hotkey':'base','package_sha256':'b'*64,'role':'incumbent'},
             {'hotkey':'miner','package_sha256':'a'*64,'role':'challenger'}]
    active={'stage':'final','entries':entries};sample=[{'stage':'final','paper_id':'paper','source_sha256':'e'*64}]
    pairs=[{'paper_id':'paper','challenger_hotkey':'miner','challenger_package_sha256':'a'*64,
        'baseline_hotkey':'base','baseline_package_sha256':'b'*64,'configuration_sha256':'c'*64,'challenger_score':.5}]
    backend=SimpleNamespace(get_round=lambda _:copy.deepcopy(record),list_stages=lambda _:[copy.deepcopy(active)],
        list_sample=lambda _:copy.deepcopy(sample),list_stage_pairs=lambda *_:copy.deepcopy(pairs))
    monkeypatch.setattr(prep,'_get',lambda *_:[])
    plan={'comparison_plan':{'sha256':'f'*64,'byte_length':2,'relative_path':'blobs/'+('f'*64),'media_type':'application/octet-stream'},'precommitted_order':[]}
    heads={'scientific-plan:round:final':'d'*64,'paper:'+json.dumps(['round','final','paper']):'a'*64,
           'prepared-source:round:paper':'e'*64}
    receipt=SimpleNamespace(binding=SimpleNamespace(round_id='round',stage='final',paper_id='paper',policy_sha256='c'*64,revision=1),state='HOLD')
    store=SimpleNamespace(head=lambda k:heads.get(k),heads=lambda keys:{k:heads.get(k)for k in keys},
        get_blob=lambda digest:json.dumps(plan).encode()if digest=='d'*64 else b'{}',
        load=lambda ref,model:receipt if model is SampledSilverReceipt else SimpleNamespace(round_id='round',stage='final'))
    @contextmanager
    def evidence(_):yield store
    monkeypatch.setattr(lineage,'evidence_store',evidence)
    monkeypatch.setattr(lineage,'compatible_plan',lambda *a,**kw:None)
    monkeypatch.setattr(lineage,'seed_continuation_sha256',lambda *a:'9'*64)
    audit={'schema_version':'claims_source_code_audit_v1','round_id':'round','stage':'final',
        'sample_sha256':canonical_sha256(sample),'packages':[{'hotkey':'miner','package_sha256':'a'*64}],
        'scientific_lineage':[{'paper_id':'paper','silver_receipt_sha256':'a'*64,'revision':1,'comparison_plan_sha256':'f'*64}]}
    path=tmp_path/'audit.json'
    def save():path.write_bytes(canonical(audit));path.chmod(0o600);return sha(path.read_bytes())
    def make():return AuditedPublicationResume(backend=backend,round_id='round',stage='final',audit_path=path,audit_sha256=save())
    return SimpleNamespace(record=record,active=active,sample=sample,pairs=pairs,backend=backend,heads=heads,
        receipt=receipt,store=store,audit=audit,path=path,save=save,make=make)


def test_resume_retains_prior_verification_and_adds_only_seed_reference(setup):
    before=copy.deepcopy(setup.audit);resume=setup.make()
    rows=resume.verify_current_grid('round','final',backend=setup.backend,pairs=setup.pairs)
    assert rows==[{**before['scientific_lineage'][0],'seed_continuation_sha256':'9'*64}]
    assert setup.audit==before
    rows[0]['revision']=999
    assert resume.verify_current_grid('round','final',backend=setup.backend,pairs=setup.pairs)[0]['revision']==1


@pytest.mark.parametrize('change',['policy','revision','sample','scores','entries','receipt_head','prepared_source','plan','authorization'])
def test_changed_current_inputs_cannot_reuse_completed_audit(setup,change):
    resume=setup.make()
    if change=='policy':setup.record['configuration_sha256']='0'*64
    if change=='revision':setup.record['rules_revision']=5
    if change=='sample':setup.sample[0]['source_sha256']='0'*64
    if change=='scores':setup.pairs[0]['challenger_score']=1
    if change=='entries':setup.active['entries'][1]['package_sha256']='0'*64
    key={'receipt_head':'paper:'+json.dumps(['round','final','paper']),'prepared_source':'prepared-source:round:paper',
         'plan':'scientific-plan:round:final','authorization':'preparation-disposition:round'}.get(change)
    if key:setup.heads[key]='0'*64
    with pytest.raises(ValueError):resume.check_current()


@pytest.mark.parametrize('change',['sample','missing_lineage','duplicate_lineage','wrong_package','wrong_receipt','wrong_plan','wrong_scope','wrong_seed'])
def test_incompatible_retained_audit_is_rejected(setup,change):
    if change=='sample':setup.audit['sample_sha256']='0'*64
    if change=='missing_lineage':setup.audit['scientific_lineage']=[]
    if change=='duplicate_lineage':setup.audit['scientific_lineage']*=2
    if change=='wrong_package':setup.audit['packages'][0]['package_sha256']='0'*64
    if change=='wrong_receipt':setup.audit['scientific_lineage'][0]['silver_receipt_sha256']='0'*64
    if change=='wrong_plan':setup.audit['scientific_lineage'][0]['comparison_plan_sha256']='0'*64
    if change=='wrong_scope':setup.audit['round_id']='other'
    if change=='wrong_seed':setup.audit['scientific_lineage'][0]['seed_continuation_sha256']='0'*64
    with pytest.raises(ValueError):setup.make()


def test_mutated_file_and_writable_audit_are_rejected(setup):
    digest=setup.save();setup.path.write_bytes(setup.path.read_bytes()+b' ')
    kwargs=dict(backend=setup.backend,round_id='round',stage='final',audit_path=setup.path,audit_sha256=digest)
    with pytest.raises(ValueError,match='file hash'):AuditedPublicationResume(**kwargs)
    setup.save();setup.path.chmod(0o666)
    with pytest.raises(ValueError,match='writable'):AuditedPublicationResume(**kwargs)


def test_resume_cannot_be_used_for_a_subset_or_another_round(setup):
    resume=setup.make()
    with pytest.raises(ValueError):resume.verify_current_grid('other','final',backend=setup.backend,pairs=setup.pairs)
    with pytest.raises(ValueError):resume.verify_current_grid('round','final',backend=setup.backend,pairs=[])


def test_resume_cannot_be_used_by_a_different_backend(setup):
    resume=setup.make()
    with pytest.raises(ValueError,match='backend changed'):
        resume.verify_current_grid('round','final',backend=SimpleNamespace(),pairs=setup.pairs)
    assert resume.verify_current_grid('round','final',backend=SimpleNamespace(backend=setup.backend),pairs=setup.pairs)


def test_terminal_inputs_and_copy_diagnostics_are_reused_only_while_guard_holds(monkeypatch):
    from competition.scientific_publication_recovery import reuse_terminal_inputs
    from competition import scientific_scoring
    calls=[];changed=[False]
    def check():
        if changed[0]:raise ValueError('inputs changed')
    backend=SimpleNamespace(list_paper_jobs=lambda *a:(calls.append('jobs')or[{'status':'completed'}]),
        get_paper_evaluation=lambda *a:(calls.append('evaluation')or{'receipt':'original'}))
    monkeypatch.setattr(scientific_scoring,'scientific_copy_diagnostics',lambda **kw:(calls.append('copies')or{'miner':{'is_copy':False}}))
    resume=SimpleNamespace(round_id='round',stage='final',check_current=check)
    reuse_terminal_inputs(backend,resume)
    for _ in range(2):
        backend.list_paper_jobs('round','final','paper')[0]['status']='mutated'
        backend.get_paper_evaluation('round','final','paper')['receipt']='mutated'
        scientific_scoring.scientific_copy_diagnostics(round_id='round',stage='final',backend=backend)['miner']['is_copy']=True
    assert calls==['jobs','evaluation','copies']
    assert backend.list_paper_jobs('round','final','paper')[0]['status']=='completed'
    with pytest.raises(ValueError):backend.list_paper_jobs('other','final','paper')
    changed[0]=True
    with pytest.raises(ValueError):scientific_scoring.scientific_copy_diagnostics(round_id='round',stage='final',backend=backend)


def test_nonterminal_inputs_are_not_cached(monkeypatch):
    from competition.scientific_publication_recovery import reuse_terminal_inputs
    from competition import scientific_scoring
    monkeypatch.setattr(scientific_scoring,'scientific_copy_diagnostics',lambda **kw:{})
    backend=SimpleNamespace(list_paper_jobs=lambda *a:[{'status':'leased'}],get_paper_evaluation=lambda *a:None)
    reuse_terminal_inputs(backend,SimpleNamespace(round_id='round',stage='final',check_current=lambda:None))
    with pytest.raises(ValueError,match='not terminal'):backend.list_paper_jobs('round','final','paper')
    with pytest.raises(ValueError,match='not terminal'):backend.get_paper_evaluation('round','final','paper')
