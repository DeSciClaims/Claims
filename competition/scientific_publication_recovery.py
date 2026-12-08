"""Owner-operated publication recovery from a completed, hash-pinned audit.

No automatic cache or scientific waiver: an operator supplies the exact retained
full-audit file hash. Current source, receipt, policy and pair identities must
still agree. Seed authorizations are independently verified and included. The
normal code/team/security/selection/signature/backend publication checks remain.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib,json
from pathlib import Path
from .publication import canonical_sha256
from . import scientific_lineage as lineage
from validator.scientific_result_v1.source_tasks.contracts import SampledSilverReceipt,ComparisonPlan,FileRef
from validator.scientific_result_v1.source_tasks.store import canonical,sha


def _pairs(rows):
    return canonical_sha256(sorted(rows,key=lambda r:(r['paper_id'],r['challenger_hotkey'])))


def _heads(store,keys):
    keys=list(dict.fromkeys(keys));logical=[k for k in keys if not k.startswith('paper:')]
    result=store.heads(logical) if logical else {}
    papers=[k for k in keys if k.startswith('paper:')]
    with ThreadPoolExecutor(max_workers=8)as pool:
        result.update(zip(papers,pool.map(store.head,papers)))
    return result


def _state(backend,rid,stage):
    from scripts.scientific_preparation_exclusion_reader import _get
    record=backend.get_round(rid)
    if record['status']!='final' or not lineage.enabled(record):
        raise ValueError('Publication resume requires an active scientific final')
    ledger=backend.list_stages(rid)
    if not ledger or ledger[-1]['stage']!=stage or stage not in {'final','week_one'}:
        raise ValueError('Publication resume stage changed')
    sample=[p for p in backend.list_sample(rid)if p['stage']==stage]
    pairs=backend.list_stage_pairs(rid,stage)
    exclusions=[r for r in _get(backend,rid)if r['stage']==stage]
    policy={k:record.get(k)for k in ('round_id','network','configuration_sha256','rules_sha256',
        'rules_revision','rules_revision_sha256','baseline_package_sha256','incumbent_hotkey')}
    return record,ledger[-1],sample,pairs,exclusions,canonical_sha256({
        'policy':policy,'stage':ledger[-1],'sample':sample,'pairs':_pairs(pairs),'exclusions':exclusions})


def reuse_terminal_inputs(backend,resume):
    """Reuse sealed job/evaluation reads inside this single guarded publication."""
    from . import scientific_scoring
    for name in ('list_paper_jobs','get_paper_evaluation'):
        original=getattr(backend,name);cache={}
        def read(rid,stage,pid,_original=original,_cache=cache,_name=name):
            if (rid,stage)!=(resume.round_id,resume.stage):
                raise ValueError('Publication input reuse scope changed')
            key=(rid,stage,pid)
            if key not in _cache:
                value=_original(rid,stage,pid)
                if ((_name=='list_paper_jobs' and (not value or any(j.get('status')!='completed'for j in value))) or
                    (_name=='get_paper_evaluation' and value is None)):
                    raise ValueError('Publication input is not terminal')
                _cache[key]=deepcopy(value)
            return deepcopy(_cache[key])
        setattr(backend,name,read)
    original_copy=scientific_scoring.scientific_copy_diagnostics;copies={}
    def copy(**kwargs):
        if (kwargs.get('round_id'),kwargs.get('stage'))!=(resume.round_id,resume.stage) or kwargs.get('backend') is not backend:
            raise ValueError('Publication diagnostic reuse scope changed')
        resume.check_current()
        key=canonical_sha256({k:v for k,v in kwargs.items()if k!='backend'})
        if key not in copies:copies[key]=original_copy(**kwargs)
        return deepcopy(copies[key])
    scientific_scoring.scientific_copy_diagnostics=copy


class AuditedPublicationResume:
    def __init__(self,*,backend,round_id,stage,audit_path,audit_sha256):
        path=Path(audit_path)
        if path.stat().st_mode&0o022:raise ValueError('Retained audit must not be group/world writable')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=audit_sha256:
            raise ValueError('Retained full-audit file hash changed')
        audit=json.loads(raw)
        if (audit.get('schema_version')!='claims_source_code_audit_v1' or
            (audit.get('round_id'),audit.get('stage'))!=(round_id,stage)):
            raise ValueError('Retained full-audit scope changed')
        old=audit.get('scientific_lineage',[])
        if not old or len({x['paper_id']for x in old})!=len(old):
            raise ValueError('Retained full audit has incomplete or duplicate lineage')
        self.backend=backend;self.round_id=round_id;self.stage=stage
        self.audit_sha256=audit_sha256
        record,active,sample,pairs,exclusions,self.state_sha256=_state(backend,round_id,stage)
        excluded={x['paper_id']:x for x in exclusions}
        if (audit.get('sample_sha256')!=canonical_sha256([p for p in sample if p['paper_id']not in excluded]) or
            {x['paper_id']for x in old}!={p['paper_id']for p in sample}):
            raise ValueError('Retained audit differs from the current complete sample')
        baseline=[e for e in active['entries']if e['role']in {'reference','incumbent'}]
        challengers=[e for e in active['entries']if e['role']=='challenger']
        if len(baseline)!=1 or not challengers:raise ValueError('Invalid current final entrants')
        if {(p['hotkey'],p['package_sha256'])for p in audit.get('packages',[])}!={(p['hotkey'],p['package_sha256'])for p in challengers}:
            raise ValueError('Retained code audit differs from current finalist packages')
        expected={(p['paper_id'],e['hotkey'])for p in sample for e in challengers}
        if ({(p['paper_id'],p['challenger_hotkey'])for p in pairs}!=expected or len(pairs)!=len(expected) or
            any(p['configuration_sha256']!=record['configuration_sha256'] or
                p['baseline_hotkey']!=baseline[0]['hotkey'] or p['baseline_package_sha256']!=baseline[0]['package_sha256'] or
                p['challenger_package_sha256']!=next(e['package_sha256']for e in challengers if e['hotkey']==p['challenger_hotkey'])for p in pairs)):
            raise ValueError('Current final pair grid is incomplete or changed')
        self.pairs_sha256=_pairs(pairs)
        from validator.scientific_result_v1.source_tasks import seed_continuation as contract
        plan_key='scientific-plan:'+round_id+':'+stage
        keys=[plan_key,'preparation-disposition:'+round_id]
        for item in old:
            pid=item['paper_id'];keys.append('prepared-source:'+round_id+':'+pid)
            if pid not in excluded:
                keys.extend(['paper:'+json.dumps([round_id,stage,pid]),
                    contract.key((contract.PROTOCOL,round_id,stage,pid),record['configuration_sha256'])])
        with lineage.evidence_store(backend)as store:
            self.heads=_heads(store,keys)
            head=self.heads[plan_key]
            if head is None:raise ValueError('Current final comparison plan is absent')
            data=json.loads(store.get_blob(head));plan_ref=data['comparison_plan']
            plan=store.load(FileRef.model_validate(plan_ref,strict=True),ComparisonPlan)
            if (plan.round_id,plan.stage)!=(round_id,stage):raise ValueError('Current plan scope changed')
            if any(x['comparison_plan_sha256']!=plan_ref['sha256']for x in old):
                raise ValueError('Retained full audit used a different comparison plan')
            from scripts.scientific_preparation_exclusion_reader import _validate,_validate_clock,_pairs as verify_excluded_pairs
            by_source={p['paper_id']:p for p in sample}
            for pid,row in excluded.items():
                if row['source_sha256']!=by_source[pid]['source_sha256']:raise ValueError('Excluded source changed')
                receipt=_validate(row,store.get_blob(row['receipt_sha256']),record)
                _validate_clock(store,receipt,record)
                verify_excluded_pairs(row,[p for p in pairs if p['paper_id']==pid],active['entries'],record['configuration_sha256'])
            def check(item):
                item=deepcopy(item);pid=item['paper_id']
                if pid in excluded:
                    expected={'paper_id':pid,'preparation_exclusion_sha256':excluded[pid]['receipt_sha256'],
                              'comparison_plan_sha256':plan_ref['sha256']}
                    if item!=expected:raise ValueError('Retained source exclusion changed')
                    return item
                digest=item['silver_receipt_sha256']
                if self.heads['paper:'+json.dumps([round_id,stage,pid])]!=digest:
                    raise ValueError('Current scientific receipt differs from completed audit')
                receipt=store.load(lineage.reference(store,digest),SampledSilverReceipt)
                binding=receipt.binding
                if (binding.round_id,binding.stage,binding.paper_id,binding.policy_sha256,binding.revision)!=(round_id,stage,pid,record['configuration_sha256'],item['revision']):
                    raise ValueError('Audited scientific receipt scope changed')
                lineage.compatible_plan(store,receipt,plan,data['precommitted_order'])
                seed=lineage.seed_continuation_sha256(store,receipt)
                if 'seed_continuation_sha256'in item and item['seed_continuation_sha256']!=seed:
                    raise ValueError('Audited seed authorization changed')
                if seed is not None:item['seed_continuation_sha256']=seed
                return item
            with ThreadPoolExecutor(max_workers=8)as pool:self.lineage=sorted(pool.map(check,old),key=lambda x:x['paper_id'])
            if _heads(store,keys)!=self.heads:raise ValueError('Publication inputs changed during resume preparation')
        self.check_current()

    def check_current(self):
        if _state(self.backend,self.round_id,self.stage)[-1]!=self.state_sha256:
            raise ValueError('Publication resume round, sample, entrants or scores changed')
        with lineage.evidence_store(self.backend)as store:
            if _heads(store,self.heads)!=self.heads:
                raise ValueError('Publication resume evidence heads changed')

    def verify_current_grid(self,round_id,stage,*,backend,pairs,round_record=None):
        underlying=backend
        while getattr(underlying,'backend',None) is not None:underlying=underlying.backend
        if underlying is not self.backend:
            raise ValueError('Publication resume backend changed')
        if (round_id,stage)!=(self.round_id,self.stage) or _pairs(pairs)!=self.pairs_sha256:
            raise ValueError('Publication resume cannot verify a different grid')
        if round_record is not None and (round_record.get('round_id')!=round_id or
            round_record.get('configuration_sha256')!=self.backend.get_round(round_id)['configuration_sha256']):
            raise ValueError('Publication resume snapshot changed')
        self.check_current()
        return deepcopy(self.lineage)
