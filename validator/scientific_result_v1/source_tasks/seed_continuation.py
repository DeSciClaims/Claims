"""Strict owner-approved continuation of an original sampling commitment.

Builtin-only contract shared byte-for-byte with the backend. A continuation
preserves the original commitment and seed; it never manufactures a replacement.
"""
import copy
import hashlib
import json
import math
import re

KIND='claims_seed_policy_continuation_v1'
PROTOCOL='claims-source-task-v1'
FIELDS={'kind','scope','prepared_source','source_packet','source_frame','original_policy',
    'current_policy','original_commitment','secret_sha256','input_pool_sha256',
    'approved_by','approved_at','reason','preserve'}
PRESERVE={'seed':True,'source':True,'outputs':True,'deadlines':True}
TIMING_RESTART='claims_unbounded_judging_restart_v1'

def authorization(descriptor):
    if (descriptor or {}).get('kind') == TIMING_RESTART:
        return 'JUDGING_DEADLINE_POLICY_RESTART', {**PRESERVE, 'deadlines':False}
    return 'NONSCIENTIFIC_IMPLEMENTATION_TRANSITION', dict(PRESERVE)

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()

def sha(raw):return hashlib.sha256(raw).hexdigest()

def key(scope,policy_sha256):return 'seed-continuation:'+scope[1]+':'+sha(canonical([*scope,policy_sha256]))

def commitment(secret,scope,source_sha256,policy_sha256):
    if len(secret)!=32:raise ValueError('Sampling seed must retain its original 32 bytes')
    parts=[*scope,source_sha256,policy_sha256]
    raw=b''.join(len(p.encode()).to_bytes(8,'big')+p.encode() for p in parts)
    return sha(raw+secret)

def read(store,ref):
    if (not isinstance(ref,dict) or set(ref)!={'sha256','relative_path','byte_length','media_type'}
        or not re.fullmatch('[0-9a-f]{64}',str(ref['sha256']))
        or type(ref['byte_length']) is not int or ref['byte_length']<0):
        raise ValueError('Invalid continuation evidence reference')
    raw=store.get_blob(ref['sha256'])
    if sha(raw)!=ref['sha256'] or len(raw)!=ref['byte_length']:
        raise ValueError('Continuation evidence hash/length mismatch')
    return raw

def document(store,ref):return json.loads(read(store,ref))

def equivalent_settings(store,old_ref,new_ref,round_id):
    old=document(store,old_ref);new=document(store,new_ref)
    if old_ref['sha256']==new_ref['sha256']:raise ValueError('Continuation requires distinct original/current policies')
    descriptor=new['scientific_scoring'].get('sampling_policy_continuation') or {}
    if descriptor.get('kind') == TIMING_RESTART:
        if set(descriptor)!={'kind','original_policy','previous_policy'} or descriptor['original_policy']!=old_ref:
            raise ValueError('Judging restart lacks the original and preceding policies')
        previous_ref=descriptor['previous_policy']
        if previous_ref['sha256'] in {new_ref['sha256'],old_ref['sha256']}:
            if previous_ref!=old_ref:raise ValueError('Cyclic judging restart policy')
        else:
            previous=document(store,previous_ref)
            if (previous['scientific_scoring'].get('sampling_policy_continuation') or {}).get('kind') == TIMING_RESTART:
                raise ValueError('Nested judging restarts require a new explicit contract')
            equivalent_settings(store,old_ref,previous_ref,round_id)
        previous=document(store,previous_ref)
        expected={'kind':'claims_scientific_production_scoring_v1','round_id':round_id,
            'coverage_target':'4/5','coverage_threshold_behavior':'report_only','unresolved_credit':'zero',
            'retain_unresolved_denominators':True,'ranking_score':'conservative_lower_bound'}
        for config in (previous,new):
            if config['scientific_scoring'].get('production_scoring')!=expected:
                raise ValueError('Judging restart changed official scoring criteria')
        x=copy.deepcopy(previous);y=copy.deepcopy(new)
        for config in (x,y):
            spec=config['scientific_scoring'];settings=document(store,spec['settings'])
            if spec['settings_sha256']!=spec['settings']['sha256']:
                raise ValueError('Judging restart settings binding changed')
            identity=settings.pop('implementation_digest',None)
            if not re.fullmatch('[0-9a-f]{64}',str(identity)):raise ValueError('Missing scientific implementation identity')
            spec['settings']=settings;spec.pop('settings_sha256');spec.pop('sampling_policy_continuation',None)
            files=config['competition_policy_runtime']['source_sha256']
            if not re.fullmatch('[0-9a-f]{64}',str(files.get('scientific_factory.py'))):
                raise ValueError('Missing scientific factory identity')
            files['scientific_factory.py']='OWNER_APPROVED_JUDGING_CLOCK_TRANSITION'
        controls=y['scientific_scoring']['runtime_controls']
        if controls.pop('judging_deadline_policy',None)!='unbounded_v1':
            raise ValueError('Judging restart must explicitly remove the overall deadline')
        if canonical(x)!=canonical(y):raise ValueError('Judging restart changed policy outside timing and implementation identity')
        return
    official='production_scoring' in old['scientific_scoring'] or 'production_scoring' in new['scientific_scoring']
    if official:
        expected={'kind':'claims_scientific_production_scoring_v1','round_id':round_id,
            'coverage_target':'4/5','coverage_threshold_behavior':'report_only','unresolved_credit':'zero',
            'retain_unresolved_denominators':True,'ranking_score':'conservative_lower_bound'}
        for config in (old,new):
            spec=config['scientific_scoring']
            if (canonical(spec.get('production_scoring'))!=canonical(expected)
                or spec.get('first_round_scoring') is not None or spec.get('experimental_launch') is not None):
                raise ValueError('Continuation requires exact round-bound official scoring policies')
        descriptor=new['scientific_scoring'].get('sampling_policy_continuation')
        if (descriptor!={'kind':'claims_reference_helper_removal_v1','original_policy':old_ref}
            or old['scientific_scoring'].get('sampling_policy_continuation') is not None):
            raise ValueError('Continuation lacks the approved reference-helper removal origin')
    for config in (old,new):
        spec=config['scientific_scoring']
        if ((not official and (spec['first_round_scoring']['round_id']!=round_id
             or spec['experimental_launch']['round_id']!=round_id))
            or spec['settings']['sha256']!=spec['settings_sha256']):
            raise ValueError('Continuation requires exact round-bound scientific policies')
    a=document(store,old['scientific_scoring']['settings'])
    b=document(store,new['scientific_scoring']['settings'])
    for settings in (a,b):
        digest=settings.pop('implementation_digest',None)
        if not re.fullmatch('[0-9a-f]{64}',str(digest)):raise ValueError('Missing scientific implementation identity')
    if canonical(a)!=canonical(b):raise ValueError('Scientific settings changed; seed carry-forward is forbidden')
    x=copy.deepcopy(old);y=copy.deepcopy(new)
    if official:y['scientific_scoring'].pop('sampling_policy_continuation')
    for config in (x,y):
        files=config['competition_policy_runtime']['source_sha256']
        for name in (('scientific_factory.py','scientific_pool.py') if official else ('scientific_factory.py',)):
            if not re.fullmatch('[0-9a-f]{64}',str(files.get(name))):
                raise ValueError('Missing scientific implementation identity')
            files[name]='OWNER_APPROVED_IMPLEMENTATION_TRANSITION'
        spec=config['scientific_scoring'];spec['settings']=None;spec['settings_sha256']=None
    if canonical(x)!=canonical(y):raise ValueError('Policy changed outside the approved implementation identity fields')

def validate_record(store,ref,*,scope,source_packet_sha256,source_frame_sha256,
                    current_policy_sha256,input_pool_sha256,secret,original_commitment):
    value=document(store,ref)
    current=document(store,value['current_policy'])
    reason,preserve=authorization(current['scientific_scoring'].get('sampling_policy_continuation'))
    names=('protocol_id','round_id','stage','paper_id')
    if (set(value)!=FIELDS or value['kind']!=KIND or tuple(value['scope'].get(k) for k in names)!=tuple(scope)
        or set(value['scope'])!=set(names) or scope[0]!=PROTOCOL
        or scope[2] not in {'prescreen','screen','final','week_one'}
        or value['source_packet']['sha256']!=source_packet_sha256
        or value['source_frame']['sha256']!=source_frame_sha256
        or value['current_policy']['sha256']!=current_policy_sha256
        or value['input_pool_sha256']!=input_pool_sha256
        or value['original_commitment']!=original_commitment
        or value['secret_sha256']!=sha(secret) or len(secret)!=32
        or value['reason']!=reason
        or canonical(value['preserve'])!=canonical(preserve)
        or not isinstance(value['approved_by'],str) or not 1<=len(value['approved_by'])<=128
        or type(value['approved_at']) not in {int,float} or not math.isfinite(value['approved_at']) or value['approved_at']<=0):
        raise ValueError('Seed continuation scope, authorization or original inputs changed')
    prepared=document(store,value['prepared_source'])
    if store.head('prepared-source:'+scope[1]+':'+scope[3])!=value['prepared_source']['sha256']:
        raise ValueError('Seed continuation uses a superseded preparation')
    seed=prepared['seeds_by_stage'][scope[2]]
    if (prepared['source_packet']!=value['source_packet'] or prepared['source_frame']!=value['source_frame']
        or seed['secret']['sha256']!=value['secret_sha256'] or seed['commitment']!=original_commitment):
        raise ValueError('Seed continuation differs from the original committed preparation')
    equivalent_settings(store,value['original_policy'],value['current_policy'],scope[1])
    if commitment(secret,scope,source_packet_sha256,value['original_policy']['sha256'])!=original_commitment:
        raise ValueError('Original sampling commitment does not verify')
    packet=document(store,value['source_packet']);frame=document(store,value['source_frame'])
    if ((packet.get('protocol_id'),packet.get('round_id'),packet.get('paper_id'))!=(scope[0],scope[1],scope[3])
        or (frame.get('protocol_id'),frame.get('paper_id'),frame.get('source_packet_sha256'))
           !=(scope[0],scope[3],source_packet_sha256)):
        raise ValueError('Continuation source artifacts belong to another scope')
    return value

def verify(store,*,scope,source_packet_sha256,source_frame_sha256,current_policy_sha256,
           input_pool_sha256,secret,original_commitment):
    if commitment(secret,scope,source_packet_sha256,current_policy_sha256)==original_commitment:
        return None
    digest=store.head(key(scope,current_policy_sha256))
    if digest is None:raise ValueError('Seed commitment mismatch; no approved continuation')
    raw=store.get_blob(digest)
    ref={'sha256':digest,'relative_path':'blobs/'+digest,'byte_length':len(raw),'media_type':'application/json'}
    return validate_record(store,ref,scope=scope,source_packet_sha256=source_packet_sha256,
        source_frame_sha256=source_frame_sha256,current_policy_sha256=current_policy_sha256,
        input_pool_sha256=input_pool_sha256,secret=secret,original_commitment=original_commitment)
