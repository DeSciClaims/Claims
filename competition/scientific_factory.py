"""Built-in scientific round binding; private prepared sources never enter claim parsers."""
import json
import os
import threading
from pathlib import Path

from validator.scientific_result_v1.source_tasks.contracts import (
    ComparisonPlan,
    FileRef,
    FrozenSettings,
    ProviderParameters,
    SourceFrame,
    SourcePacket,
    SubmittedPackage,
)
from validator.scientific_result_v1.source_tasks.operations import Operations
from validator.scientific_result_v1.source_tasks.remote import RemoteStore
from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime
from validator.scientific_result_v1.source_tasks.store import canonical, sha
from validator.scientific_result_v1.source_tasks.failure_tolerance import policy as continuation_policy
from validator.scientific_result_v1.source_tasks.tokenization import BudgetTokenizer

from .scientific_policy import FrozenScientificEvaluationPolicy
from .scientific_pool import ScientificPoolService
from .scientific_validation import TrustedScientificDeliveryValidator

APPROVED_MODELS=frozenset({'deepseek/deepseek-v4-flash-0731','minimax/minimax-m3.1-flash','qwen/qwen3.8-flash','z-ai/glm-5.3-flash','moonshotai/kimi-k2.5'})
_REQUEST_GATES = {}


def _root():
    path=os.environ.get('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT')
    if not path:raise ValueError('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT is required')
    return Path(path)


def _source(store,round_id,paper_id):
    head=store.head('prepared-source:'+round_id+':'+paper_id)
    if head is None:raise ValueError('Source inventory and paper-secret commitments must be prepared before execution')
    value=json.loads(store.get_blob(head))
    value['source_packet']=store.load(FileRef.model_validate(value['source_packet'],strict=True),SourcePacket)
    value['source_frame']=store.load(FileRef.model_validate(value['source_frame'],strict=True),SourceFrame)
    return value


def create_delivery_validator(backend,spec):
    store=RemoteStore(_root(),backend)
    def source(job):
        ensure_stage_plan(store,backend,job['round_id'],job['stage'])
        prepared=_source(store,job['round_id'],job['paper_id'])
        return prepared['source_packet']
    return TrustedScientificDeliveryValidator(source,_root()/'delivery-reports',store.read)


def create_scientific_policy(row,backend,configuration):
    store=RemoteStore(_root(),backend);spec=configuration['scientific_scoring']
    from .scientific_first_round import configured_policy
    first_round_scoring=configured_policy(configuration,row['round_id'])
    from .scientific_production_scoring import configured_policy as official_policy
    official_scoring=official_policy(configuration,row['round_id'])
    settings=store.load(FileRef.model_validate(spec['settings'],strict=True),FrozenSettings)
    if spec.get('settings_sha256')!=sha(canonical(settings)):raise ValueError('Scientific settings binding differs')
    execution=json.loads(store.read(settings.execution_policy))
    if official_scoring is not None and execution.get('mode')!='official_scientific_production':
        raise ValueError('Official scoring requires the frozen production execution mode')
    optimized=spec.get('optimized_validation')
    if optimized is not None:
        from validator.scientific_result_v1.source_tasks.budgeted_validation import profile
        profile(optimized)
        if optimized.get('competition_eligible') is True and official_scoring is None:
            raise ValueError('Production validation profile requires official round scoring')
        if first_round_scoring is None or (official_scoring is None and spec.get('experimental_launch') is None):
            raise ValueError('Optimized validation requires explicit production scoring or experimental advisory activation')
    if execution.get('budgeted_validation')!=optimized:
        raise ValueError('Optimized validation differs from frozen execution policy')
    from validator.scientific_result_v1.source_tasks.identity import runtime_descriptor
    from .operational_runtime import active,implementation_matches
    tuning=active(row)
    for field,expected in runtime_descriptor().items():
        if getattr(settings,field)!=expected and not (
            field=='implementation_digest' and implementation_matches(row,getattr(settings,field),expected)):
            raise ValueError('Scientific runtime differs from frozen '+field)
    from validator.scientific_result_v1.source_tasks.technical_recovery import apply
    store,technical_recovery=apply(store,row)
    public_policy=row.get('rules_public',{}).get('policy',{})
    if public_policy.get('validation_protocol')!='claims-source-task-v1' or public_policy.get('winner_selection')!='silver_tiebreak':
        raise ValueError('Scientific round rules must freeze protocol dispatch and Silver-only selection')
    from .code_audit import SOURCE_AUDIT_POLICY
    if public_policy.get('code_audit')!=SOURCE_AUDIT_POLICY:raise ValueError('Scientific round must freeze the three-check code audit policy')
    from .round_evaluation import round_evaluation
    from .scientific_eligibility import required_eligible_papers
    evaluation=round_evaluation(row)
    if evaluation is not None:
        for stage in evaluation.stages:
            required_eligible_papers(configuration,row['network'],stage.name,stage.papers)
    mode=spec.get('mode')
    if mode not in {'testnet_smoke','production'} or (mode=='testnet_smoke' and row.get('network')!='testnet'):
        raise ValueError('Scientific activation mode is invalid')
    if mode=='production':
        from validator.scientific_result_v1.source_tasks.qualification import (
            activation_failures,
        )
        if spec.get('scientific_accuracy_policy')!='unmeasured_without_truth_corpus':
            raise ValueError('Scientific policy must disclose the waived truth-corpus requirement and unmeasured accuracy')
        launch = spec.get('experimental_launch')
        if official_scoring is not None:
            # The frozen, owner-approved normal-round policy is explicit authorization.
            # It does not manufacture a passed qualification report or change old rounds.
            if row.get('network')!='mainnet':raise ValueError('Official production scoring requires mainnet')
        elif launch is not None:
            if first_round_scoring is None or row.get('incumbent_hotkey') is not None:
                raise ValueError('Experimental launch requires the explicit first-round advisory policy and reference baseline')
            from .scientific_launch import validate_launch
            basis=json.loads(store.read(FileRef.model_validate(launch['basis_assessment'],strict=True)))
            validate_launch(launch,row['round_id'],basis)
        else:
            if not isinstance(spec.get('activation_receipt'),dict):raise ValueError('Production requires signed scientific qualification evidence')
            activation=json.loads(store.read(FileRef.model_validate(spec['activation_receipt'],strict=True)))
            from substrateinterface import Keypair
            signer=spec['qualification_signer'];signed=activation['report']
            if not Keypair(ss58_address=signer).verify(canonical(signed),bytes.fromhex(activation['signature_hex'])):raise ValueError('Scientific qualification signature invalid')
            failures=activation_failures(signed,truth_corpus_required=False)
            if failures:raise ValueError('Scientific production qualification incomplete: '+', '.join(failures))
    controls=spec.get('runtime_controls')
    if tuning is not None:
        if store.head('operational-runtime:'+row['round_id'])!=os.environ['CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_SHA256']:
            raise ValueError('Operational deployment record is not published')
        controls={**controls,**{k:v for k,v in tuning['runtime_settings'].items() if k not in {'scoring_max_workers','scoring_processes'}}}
    request_gate=None
    if controls is not None:
        from validator.scientific_result_v1.source_tasks.local_runtime_controls import validate
        validate(controls)
        if controls['kind']=='claims_scientific_runtime_controls_v1' and official_scoring is None:
            raise ValueError('Production runtime controls require official scoring')
        if first_round_scoring is None:raise ValueError('Explicit runtime controls require a round-bound failure-tolerant scoring policy')
        from .shared_request_gate import SharedRequestGate
        request_gate=_REQUEST_GATES.setdefault((str(_root()),row['configuration_sha256']),
            SharedRequestGate(_root()/('llm-request-slots' if tuning is None else
                'llm-request-slots-operational-'+os.environ['CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_SHA256']),
                controls['shared_max_llm_requests']))
    tokenizer=BudgetTokenizer();routes={r.role:r for r in settings.model_routes}
    params={role:store.load(route.provider_parameters,ProviderParameters) for role,route in routes.items()}
    preferences={}
    for role,route in routes.items():
        descriptor=json.loads(store.get_blob(route.route_sha256))
        snapshot=json.loads(store.read(FileRef.model_validate(descriptor['snapshot'],strict=True)))
        if route.provider == 'saygm':
            from validator.scientific_result_v1.source_tasks.provider_profiles import validate_saygm_route
            validate_saygm_route(store, route, params[role], execution, network=row['network'])
            preferences[role] = None
            continue
        if sha(canonical(snapshot))!=route.runtime_revision or snapshot['id']!=route.model:
            raise ValueError('Frozen route endpoint snapshot differs')
        providers=sorted({e['provider_name'] for e in snapshot['endpoints'] if 'structured_outputs' in e.get('supported_parameters',[])})
        if not providers:raise ValueError('No strict-schema provider advertised for judge model')
        preferences[role]={'require_parameters':True,'allow_fallbacks':True}
    for role,route in routes.items():
        p=params[role]
        if p.declared_context_window_tokens!=route.context_window_tokens:raise ValueError('Scientific route context descriptor differs')
        if route.provider != 'saygm' and (route.model not in APPROVED_MODELS or p.api_base!='https://openrouter.ai/api/v1'):raise ValueError('Scientific route is not approved')
        if (p.tokenizer_id,p.tokenizer_sha256)!=(tokenizer.id,tokenizer.implementation_sha256):raise ValueError('Scientific tokenizer identity differs')
    def prepared(round_id,stage,paper_id):
        source=_source(store,round_id,paper_id)
        ensure_stage_plan(store,backend,round_id,stage)
        head=store.head('scientific-plan:'+round_id+':'+stage)
        if head is None:raise ValueError('Frozen scientific comparison plan missing')
        plan_data=json.loads(store.get_blob(head))
        plan=store.load(FileRef.model_validate(plan_data['comparison_plan'],strict=True),ComparisonPlan)
        seed=source['seeds_by_stage'][stage]
        source.update(comparison_plan=plan,secret=store.read(FileRef.model_validate(seed['secret'],strict=True)),
            commitment=seed['commitment'],policy_sha256=row['configuration_sha256'],alias_by_hotkey=plan_data['alias_by_hotkey'],
            pipeline_digests=plan_data['pipeline_digests'],document_uid_by_source_ordinal=source['document_uid_by_source_ordinal'],precommitted_order=plan_data['precommitted_order'])
        if plan_data.get('reference_package') is not None:source['reference_package']=store.load(FileRef.model_validate(plan_data['reference_package'],strict=True),SubmittedPackage)
        return source
    def operations(round_id,stage,paper_id,policy_hash):
        import time
        runtimes={}
        for role,route in routes.items():
            if route.provider == 'saygm':
                from validator.scientific_result_v1.source_tasks.provider_profiles import saygm_runtime
                runtimes[role] = saygm_runtime(route, params[role])
                continue
            key=os.environ.get('CLAIMS_SCIENTIFIC_'+role+'_API_KEY') or os.environ.get('OPENROUTER_API_KEY')
            if not key:raise ValueError('Scientific judge API key missing for '+role)
            runtimes[role]=SourceTaskRuntime(model=route.model,api_key=key,api_base=params[role].api_base,max_tokens=route.max_output_tokens,
                timeout=route.request_timeout_seconds,request_deadline=route.request_timeout_seconds,
                reasoning_effort=params[role].reasoning_effort,provider_preferences=preferences[role])
        budget_policy=spec.get('recovery',{}).get('request_budget')
        if budget_policy is not None:
            from validator.scientific_result_v1.source_tasks.billing import (
                BudgetedRuntime,
                RecoveryBudget,
            )
            budget=RecoveryBudget(_root()/'budgets'/(sha(canonical([round_id,policy_hash]))+'.sqlite3'),
                limit_usd=budget_policy['limit_usd'],reserve_usd=budget_policy['per_request_reserve_usd'])
            runtimes={role:BudgetedRuntime(runtime,budget) for role,runtime in runtimes.items()}
        ops=Operations(store=store,routes=routes,runtimes=runtimes,tokenizers={r:tokenizer for r in routes},
            trace_dir=_root()/'traces'/sha(canonical([round_id,stage,paper_id])),deadline=time.time()+settings.sealed_evaluation_timeout_seconds,policy_hash=policy_hash,
            generation_timeout_seconds=settings.sealed_evaluation_timeout_seconds,
            failure_tolerance_policy=continuation_policy('4/5') if first_round_scoring is not None else None,
            diagnostic_runtime_controls=controls,gate=request_gate,budgeted_profile=optimized)
        if technical_recovery is not None and (stage,paper_id) in technical_recovery['paper_scopes']:
            ops.technical_recovery=technical_recovery
        return ops
    continuation=spec.get('sampling_policy_continuation')
    if continuation is not None:
        from validator.scientific_result_v1.source_tasks.seed_continuation import equivalent_settings
        current=store.put(configuration).model_dump(mode='json')
        equivalent_settings(store,continuation['original_policy'],current,row['round_id'])
    pool=ScientificPoolService(store,prepared,operations,first_round_scoring,continuation)
    return FrozenScientificEvaluationPolicy(row['round_id'],row['configuration_sha256'],configuration,pool,int(row.get('rules_revision',1)))


class PreparedScientificPaperInputs:
    def __init__(self,base,store):self.base=base;self.store=store
    def __getattr__(self,name):return getattr(self.base,name)
    def _main(self,stage,paper_id):
        self.base._load_sample()
        prepared=_source(self.store,self.base.round_id,paper_id)
        packet=prepared['source_packet']
        main=next(d for d in packet.documents if d.role=='MAIN')
        expected=self.base._sample.get((stage,paper_id))
        if expected is None or main.file.sha256!=expected:raise ValueError('Scientific source differs from released paper version')
        return main
    def pdf_source_for_paper(self,stage,paper_id):
        main=self._main(stage,paper_id)
        return 'scientific-blob:'+main.file.sha256,main.file.sha256
    def paper_metadata_for_paper(self,stage,paper_id):
        main=self._main(stage,paper_id)
        return {'paper_id':paper_id,'title':main.title}


class PreparedScientificPdfFetcher:
    def __init__(self,store):self.store=store
    def fetch(self,url,expected_sha256):
        if url!='scientific-blob:'+expected_sha256:raise ValueError('Scientific source URL/hash mismatch')
        return self.store.get_blob(expected_sha256)


def bind_scientific_worker_sources(base,backend):
    store=RemoteStore(_root(),backend)
    return PreparedScientificPaperInputs(base,store),PreparedScientificPdfFetcher(store)


def source_preparation_policy(configuration,current_policy_sha256):
    """Reuse source-only requests/clocks under the verified implementation transition."""
    continuation=configuration.get('scientific_scoring',{}).get('sampling_policy_continuation')
    return continuation['original_policy']['sha256'] if continuation is not None else current_policy_sha256


def create_source_preparer(row,backend,configuration,fetcher):
    """The former Bronze preparation slot prepares source tasks, never claim-unit truth."""
    from validator.scientific_result_v1.source_tasks.contracts import SourceDocument
    from validator.scientific_result_v1.source_tasks.operations import Hold
    from validator.scientific_result_v1.source_tasks.preparation import prepare_paper

    from .scientific_factory import create_scientific_policy
    policy=create_scientific_policy(row,backend,configuration);pool=policy.evaluate_pool
    def prepare(round_id):
        if round_id!=row['round_id']:raise ValueError('Scientific preparation round mismatch')
        ledger=backend.list_stages(round_id)
        if not ledger:return {'status':'waiting_for_scientific_stage','prepared_papers':[],'holds':[]}
        active_stage=ledger[-1]['stage']
        sample=backend.list_sample(round_id);groups={}
        for paper in sample:
            if paper['stage']=='rerun':continue
            groups.setdefault(paper['paper_id'],[]).append(paper['stage'])
        prepared=[];holds=[]
        def prepare_one(item):
            paper_id,stages=item
            if pool.store.head('prepared-source:'+round_id+':'+paper_id) is not None:return None
            meta=backend.get_scientific_source(round_id,paper_id)
            raw=(fetcher.fetch_download(meta['download_url'],meta['source_sha256']) if meta.get('download_url')
                 else fetcher.fetch(meta['source_url'],meta['source_sha256']))
            file=pool.store.put_existing_source(round_id,paper_id,raw)
            document=SourceDocument(document_uid='source-'+meta['source_sha256'],role='MAIN',title=paper_id,version=meta['source_sha256'],url=meta['source_url'] if not __import__('urllib.parse',fromlist=['urlsplit']).urlsplit(meta['source_url']).query else None,required=True,acquisition_status='SUPPLIED',availability='AVAILABLE',file=file)
            packet=SourcePacket(protocol_id='claims-source-task-v1',paper_id=paper_id,round_id=round_id,state='READY',documents=[document],errors=[])
            parsed=_root()/'parsed'/sha(canonical([round_id,paper_id,meta['source_sha256']]));parsed.mkdir(parents=True,exist_ok=True)
            ops=pool.operations_for_paper(round_id,stages[0],paper_id,row['configuration_sha256'])
            # Source preparation is measured separately from the immutable post-seal deadline.
            parser_options=configuration['scientific_scoring'].get('recovery',{}).get('source_parser',{})
            ops.ocr_scale=parser_options.get('ocr_scale',3.0)
            preparation_policy=source_preparation_policy(configuration,row['configuration_sha256'])
            # Preserve the committed sampling policy. A full timing restart
            # gives previously unprepared sources fresh bounded model attempts.
            ops.policy_hash=row['configuration_sha256'] if ops.unbounded_judging else preparation_policy
            preparation_scope=sha(canonical([round_id,paper_id,meta['source_sha256'],preparation_policy]))
            from validator.scientific_result_v1.source_tasks.timing import generation_deadline
            source_deadline=generation_deadline(pool.store,'source-preparation:'+preparation_scope,preparation_scope,
                timeout=None if ops.unbounded_judging else 7200)
            ops.deadline=source_deadline
            try:
                prepare_paper(store=pool.store,packet=packet,parsed_directories={document.document_uid:parsed},operations=ops,stages=stages,policy_sha256=preparation_policy)
                return ('PREPARED',paper_id)
            except Hold as exc:return ('HOLD',{'paper_id':paper_id,'category':exc.category,'reason':str(exc)})
        from concurrent.futures import ThreadPoolExecutor,as_completed
        from .execution_policy import execution_policy
        executor=ThreadPoolExecutor(max_workers=execution_policy(row).bronze_max_workers)
        futures=[executor.submit(prepare_one,item) for item in groups.items() if active_stage in item[1]]
        try:
            for future in as_completed(futures):
                result=future.result()
                if result is not None:
                    (prepared if result[0]=='PREPARED' else holds).append(result[1])
        except BaseException:
            executor.shutdown(wait=True,cancel_futures=True)
            raise
        else:executor.shutdown(wait=True)
        prepared.sort();holds.sort(key=lambda h:h['paper_id'])
        return {'status':'scientific_source_hold' if holds else 'scientific_sources_prepared','prepared_papers':prepared,'holds':holds}
    return prepare


def ensure_stage_plan(store,backend,round_id,stage):
    from validator.scientific_result_v1.source_tasks.contracts import SourceGridManifest
    key='scientific-plan:'+round_id+':'+stage
    if store.head(key) is not None:return
    record=backend.get_round(round_id)
    ledger=next((s for s in backend.list_stages(round_id) if s['stage']==stage),None)
    if ledger is None:raise ValueError('Scientific stage entrants are not frozen')
    entries=ledger['entries'];baselines=[e for e in entries if e['role'] in {'reference','incumbent'}]
    if len(baselines)!=1:raise ValueError('Scientific stage needs exactly one baseline')
    sample=[p for p in backend.list_sample(round_id) if p['stage']==stage]
    pool=backend.list_paper_pool(round_id,reference_release_id=record['reference_release_id'])
    order=[p['paper_id'] for p in sorted(pool,key=lambda p:p['paper_id'].encode())]
    grid=SourceGridManifest(protocol_id='claims-source-task-v1',round_id=round_id,stage=stage,revision=0,
        precommitted_order_sha256=sha(canonical(order)),initial_paper_ids=[p['paper_id'] for p in sample],replacements=[])
    aliases={e['hotkey']:'output-'+sha(canonical([round_id,stage,e['hotkey'],e['package_sha256']])) for e in entries}
    reference=aliases[baselines[0]['hotkey']] if baselines[0]['role']=='reference' else 'reference-'+record['reference_package_sha256']
    plan=ComparisonPlan(protocol_id='claims-source-task-v1',round_id=round_id,stage=stage,plan_revision=0,source_grid_revision=0,
        reference_fallback_used=False,baseline_alias=aliases[baselines[0]['hotkey']],challenger_aliases=[aliases[e['hotkey']] for e in entries if e['role']=='challenger'],
        reference_alias=reference,source_grid=store.put(grid),parent_plan_sha256=None,reason='INITIAL')
    value={'comparison_plan':store.put(plan).model_dump(mode='json'),'alias_by_hotkey':aliases,
        'pipeline_digests':{aliases[e['hotkey']]:e['package_sha256'] for e in entries},'precommitted_order':order}
    ref=store.put(value)
    from validator.scientific_result_v1.source_tasks.store import Conflict
    try:store.advance(key,None,ref.sha256)
    except Conflict:
        current=json.loads(store.get_blob(store.head(key)))
        if current!=value:raise
