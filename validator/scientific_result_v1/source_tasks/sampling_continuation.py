"""Retain the original paper seed under an explicit implementation-only amendment."""
import json,time
from . import seed_continuation as contract
from .store import canonical,sha,Conflict


def reference(store,digest):
    raw=store.get_blob(digest)
    return {'relative_path':'blobs/'+digest,'sha256':digest,'byte_length':len(raw),'media_type':'application/octet-stream'}


def retain_for_pool(store,descriptor,*,round_id,stage,paper_id,source_packet,source_frame,
                    packages,secret,original_commitment,current_policy_sha256):
    scope=(contract.PROTOCOL,round_id,stage,paper_id)
    source_hash=sha(canonical(source_packet));frame_hash=sha(canonical(source_frame))
    if contract.commitment(secret,scope,source_hash,current_policy_sha256)==original_commitment:return
    key=contract.key(scope,current_policy_sha256)
    digest=store.head(key)
    pool=sha(canonical(sorted((p.model_dump(mode='json')for p in packages),key=lambda p:p['output_alias'])))
    kwargs=dict(scope=scope,source_packet_sha256=source_hash,source_frame_sha256=frame_hash,
        current_policy_sha256=current_policy_sha256,input_pool_sha256=pool,secret=secret,
        original_commitment=original_commitment)
    if digest is not None:
        contract.validate_record(store,reference(store,digest),**kwargs);return
    original=descriptor['original_policy'];current=reference(store,current_policy_sha256)
    contract.equivalent_settings(store,original,current,round_id)
    prepared=store.head('prepared-source:'+round_id+':'+paper_id)
    if prepared is None:raise ValueError('Continuation requires the original committed source preparation')
    saved=json.loads(store.get_blob(prepared));seed=saved['seeds_by_stage'][stage]
    if seed['commitment']!=original_commitment or seed['secret']['sha256']!=sha(secret):
        raise ValueError('Continuation cannot change the original seed or commitment')
    reason,preserve=contract.authorization(descriptor)
    value={'kind':contract.KIND,'scope':dict(zip(('protocol_id','round_id','stage','paper_id'),scope)),
        'prepared_source':reference(store,prepared),'source_packet':saved['source_packet'],
        'source_frame':saved['source_frame'],'original_policy':original,'current_policy':current,
        'original_commitment':original_commitment,'secret_sha256':sha(secret),'input_pool_sha256':pool,
        'approved_by':'owner-approved-round-policy','approved_at':time.time(),
        'reason':reason,'preserve':preserve}
    ref=store.put(value);contract.validate_record(store,ref.model_dump(mode='json'),**kwargs)
    try:store.advance(key,None,ref.sha256)
    except Conflict:
        winner=store.head(key)
        if winner is None:raise
        contract.validate_record(store,reference(store,winner),**kwargs)
