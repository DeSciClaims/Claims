"""Verify the current common scientific generation before ranking or publication."""
from contextlib import contextmanager
import tempfile
import json
import os
from pathlib import Path
from validator.scientific_result_v1.source_tasks.contracts import ComparisonPlan,SourceGridManifest,FileRef
from validator.scientific_result_v1.source_tasks.store import sha,canonical
from validator.scientific_result_v1.source_tasks.replay import replay


def enabled(record):
    return record.get('rules_public',{}).get('policy',{}).get('validation_protocol')=='claims-source-task-v1'


@contextmanager
def evidence_store(backend):
    local=getattr(backend,'scientific_store',None)
    if local is not None:
        yield local
        return
    from validator.scientific_result_v1.source_tasks.remote import RemoteStore
    if not hasattr(backend,'base_url'):
        raise ValueError('Scientific replay requires retained evidence and current generation heads')
    root=os.environ.get('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT')
    if root:
        # Immutable blobs remain hash-checked; logical revision heads stay remote.
        yield RemoteStore(Path(root),backend)
        return
    with tempfile.TemporaryDirectory(prefix='claims-scientific-lineage-') as root:
        yield RemoteStore(root,backend)


def reference(store,digest):
    raw=store.get_blob(digest)
    return FileRef(relative_path='blobs/'+digest,sha256=digest,byte_length=len(raw),media_type='application/octet-stream')


def seed_continuation_sha256(store,receipt):
    """Return the exact, verified authorization used for the original seed."""
    from validator.scientific_result_v1.source_tasks import seed_continuation as contract
    binding=receipt.binding
    scope=tuple(getattr(binding,k) for k in ('protocol_id','round_id','stage','paper_id'))
    manifest=json.loads(store.read(receipt.sampling_manifest))
    value=contract.verify(store,scope=scope,source_packet_sha256=binding.source_packet_sha256,
        source_frame_sha256=binding.source_frame_sha256,current_policy_sha256=binding.policy_sha256,
        input_pool_sha256=binding.input_pool_sha256,secret=bytes.fromhex(manifest['revealed_seed_hex']),
        original_commitment=manifest['seed_commitment'])
    if value is None:return None
    digest=store.head(contract.key(scope,binding.policy_sha256))
    if digest is None or json.loads(store.get_blob(digest))!=value:
        raise ValueError('Seed continuation changed during publication verification')
    return digest


def compatible_plan(store,receipt,current,precommitted_order,*,allow_excluded=False):
    old=store.load(receipt.comparison_plan,ComparisonPlan)
    seen=set();child=current
    grid=store.load(current.source_grid,SourceGridManifest)
    active=set(grid.initial_paper_ids)|{r.replacement_paper_id for r in grid.replacements}
    active-={r.excluded_paper_id for r in grid.replacements}
    if receipt.binding.paper_id not in active and not allow_excluded:raise ValueError('Excluded scientific paper cannot return to the score denominator')
    while child!=old:
        if child.reason!='COMMON_REPLACEMENT' or child.parent_plan_sha256 is None:
            raise ValueError('Scientific score belongs to a superseded baseline or incompatible plan')
        if child.parent_plan_sha256 in seen:raise ValueError('Cyclic scientific plan lineage')
        seen.add(child.parent_plan_sha256)
        parent=store.load(reference(store,child.parent_plan_sha256),ComparisonPlan)
        child.validate_transition_from(parent,child.parent_plan_sha256)
        old_grid=store.load(parent.source_grid,SourceGridManifest)
        new_grid=store.load(child.source_grid,SourceGridManifest)
        new_grid.validate_transition_from(old_grid,precommitted_order,sha(canonical(precommitted_order)))
        child=parent


def verify_current_grid(round_id,stage,*,backend,pairs,round_record=None):
    # Independent publication already owns a verified immutable round snapshot.
    # Use that policy rather than assuming its local backend exposes get_round.
    record=backend.get_round(round_id) if round_record is None else round_record
    if not enabled(record):return []
    from .scientific_scoring import adapt_scientific_receipt,adapt_common_exclusion,adapt_first_round_score
    from .scientific_first_round import configured_policy
    first_round_policy=configured_policy(record.get('rules_public',{}).get('configuration',{}),round_id)
    evidence=[]
    with evidence_store(backend) as store:
        stage_head=store.head('scientific-plan:'+round_id+':'+stage)
        if stage_head is None:raise ValueError('Scientific stage has no current comparison plan')
        plan_data=json.loads(store.get_blob(stage_head))
        current=store.load(FileRef.model_validate(plan_data['comparison_plan'],strict=True),ComparisonPlan)
        aliases=plan_data['alias_by_hotkey'];hotkeys={v:k for k,v in aliases.items()}
        from .scientific_verification import parallel_map,heads,code_identity,Progress
        identity=code_identity(replay)
        groups={pid:[p for p in pairs if p['paper_id']==pid]for pid in sorted({p['paper_id']for p in pairs})}
        initial_heads=heads(store,['scientific-plan:'+round_id+':'+stage,*['paper:'+json.dumps([round_id,stage,pid])for pid in groups]])
        if initial_heads['scientific-plan:'+round_id+':'+stage]!=stage_head:
            raise ValueError('Scientific comparison plan changed during verification setup')
        def verify(paper_id):
            return _verify_cached_paper(round_id,stage,paper_id,backend=backend,record=record,plan_data=plan_data,
                current=current,aliases=aliases,hotkeys=hotkeys,pairs=groups[paper_id],
                first_round_policy=first_round_policy,identity=identity,plan_head=stage_head)
        from .scientific_verification import native_workers_supported,native_worker
        if native_workers_supported(backend,replay):
            snapshot={k:record[k]for k in ('round_id','configuration_sha256','rules_revision','rules_public')if k in record}
            def verify(paper_id):
                return native_worker({'round_id':round_id,'stage':stage,'paper_id':paper_id,
                    'backend':{'base_url':backend.base_url,'controller_token':backend.controller_token},
                    'record':snapshot,'plan_data':plan_data,'current':current.model_dump(mode='json'),
                    'pairs':groups[paper_id],'identity':identity,'plan_head':stage_head,'first_round_policy':first_round_policy})
        progress=Progress(store,round_id,stage,len(groups))
        try:
            results=parallel_map(verify,groups,on_complete=progress.completed)
        except Exception as exc:
            progress.fail(type(exc).__name__);raise
        observed=dict(initial_heads)
        for result,mutable,cache_hit in results:
            evidence.append(result)
            for key,value in mutable.items():
                if key in observed and observed[key]!=value:raise ValueError('Scientific heads changed during verification')
                observed[key]=value
        if heads(store,observed)!=observed:raise ValueError('Scientific inputs changed during grid verification')
        if round_record is None:
            fresh=backend.get_round(round_id)
            if any(fresh.get(k)!=record.get(k)for k in ('configuration_sha256','rules_revision','rules_sha256')):
                raise ValueError('Scientific round policy changed during verification')
        progress.finish()
    return evidence


def _verify_paper(round_id,stage,paper_id,*,backend,store,record,plan_data,current,aliases,hotkeys,pairs,first_round_policy,frozen):
    from .scientific_scoring import adapt_scientific_receipt,adapt_common_exclusion,adapt_first_round_score
    if frozen is None:raise ValueError('Scientific paper has no frozen score projection')
    silver=frozen['result_private']['silver']
    digest=silver['receipt_sha256']
    if store.head('paper:'+json.dumps([round_id,stage,paper_id]))!=digest:
        raise ValueError('Scientific score projection is stale; current common revision must be published first')
    ref=reference(store,digest);receipt=replay(store,ref)
    excluded='common_exclusion' in silver
    partial='first_round_score' in silver
    if partial and (first_round_policy is None or excluded):raise ValueError('Unauthorized first-round score projection')
    if (receipt.state!='FROZEN' and not excluded and not partial) or receipt.binding.policy_sha256!=record['configuration_sha256']:
        raise ValueError('Scientific paper is unresolved or uses a different policy')
    compatible_plan(store,receipt,current,plan_data['precommitted_order'],allow_excluded=excluded)
    if silver['sampled_receipt']!=receipt.model_dump(mode='json') or silver['output_alias_by_hotkey']!=aliases:
        raise ValueError('Scientific projection changed the original receipt or alias mapping')
    if excluded:
        exclusion_ref=FileRef.model_validate(silver['common_exclusion'],strict=True)
        grid=store.load(current.source_grid,SourceGridManifest)
        replacement=next((r for r in grid.replacements if r.excluded_paper_id==paper_id),None)
        if replacement is not None and replacement.exclusion_receipt!=exclusion_ref:raise ValueError('Excluded paper has different replacement evidence')
        expected=adapt_common_exclusion(receipt,ref,exclusion_ref,store=store,hotkey_by_alias=hotkeys,
            baseline_alias=current.baseline_alias,challenger_aliases=current.challenger_aliases)
    elif partial:
        expected=adapt_first_round_score(receipt,ref,FileRef.model_validate(silver['first_round_score'],strict=True),
            scoring_policy=first_round_policy,store=store,hotkey_by_alias=hotkeys,
            baseline_alias=current.baseline_alias,challenger_aliases=current.challenger_aliases)
    else:
        expected=adapt_scientific_receipt(receipt,ref,store=store,hotkey_by_alias=hotkeys,
            baseline_alias=current.baseline_alias,challenger_aliases=current.challenger_aliases)
    rows={r['challenger_hotkey']:r for r in expected.pair_rows}
    actual=[r for r in pairs if r['paper_id']==paper_id]
    if len(rows)!=len(actual):raise ValueError('Scientific pair grid is incomplete')
    for row in actual:
        original=rows[row['challenger_hotkey']]
        if any(row.get(k)!=v for k,v in original.items()):
            raise ValueError('Scientific pair scores/components differ from exact retained evidence')
    item={'paper_id':paper_id,'silver_receipt_sha256':digest,'revision':receipt.binding.revision,
        'comparison_plan_sha256':sha(canonical(current))}
    continuation=seed_continuation_sha256(store,receipt)
    if continuation is not None:item['seed_continuation_sha256']=continuation
    return item


def _verify_cached_paper(round_id,stage,paper_id,*,backend,record,plan_data,current,aliases,hotkeys,pairs,first_round_policy,identity,plan_head):
    from .scientific_verification import VerificationCache,TracedStore
    from copy import deepcopy
    with evidence_store(backend)as local:
        frozen=backend.get_paper_evaluation(round_id,stage,paper_id)
        if frozen is None:raise ValueError('Scientific paper has no frozen score projection')
        binding={'round_id':round_id,'stage':stage,'paper_id':paper_id,
            'configuration_sha256':record['configuration_sha256'],'rules_revision':record.get('rules_revision',1),
            'rules_sha256':sha(canonical(record.get('rules_public',{}))),
            'scoring_policy_sha256':sha(canonical(first_round_policy)),
            'plan_head':plan_head,'projection_sha256':sha(canonical(frozen)),
            'pairs_sha256':sha(canonical(sorted(pairs,key=lambda p:p['challenger_hotkey']))),
            'verifier_sha256':identity}
        cache=VerificationCache(local)
        # Unqualified runtime overlays keep full replay; their closure can change semantics.
        if getattr(replay,'__closure__',None):cache.directory=None
        with cache.locked(binding)as path:
            cached=cache.read(path,binding)
            if cached is not None:return deepcopy(cached['result']),cached['heads'],True
            traced=TracedStore(local)
            result=_verify_paper(round_id,stage,paper_id,backend=backend,store=traced,record=record,
                plan_data=plan_data,current=current,aliases=aliases,hotkeys=hotkeys,pairs=pairs,
                first_round_policy=first_round_policy,frozen=frozen)
            if traced.changed():
                raise ValueError('Scientific dependency changed during verification')
            cache.write(path,binding,traced,result)
            return result,traced.mutable,False
