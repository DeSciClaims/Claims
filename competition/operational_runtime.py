"""Owner-pinned scheduling/audit deployment, without a scientific rules restart.

The protected service environment pins the exact hash of a read-only deployment
record. The same record is published as scientific evidence. Original policy,
model-request keys, sampling, deadlines and completed scores remain unchanged.
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat

from .publication import canonical_sha256

KIND='claims_scientific_operational_runtime_v1'
COMPETITION_FILES={'operational_runtime.py','execution_policy.py','scientific_factory.py',
    'shared_request_gate.py','pilot_controller_factory.py','worker_service.py',
    'weekly_automation.py','controller_inputs.py','scientific_processes.py','scientific_process_worker.py','scientific_verification.py'}
SCIENTIFIC_FILES={'source_tasks/operations.py','source_tasks/remote.py',
    'source_tasks/local_journal.py','source_tasks/local_runtime_controls.py',
    'source_tasks/evidence_transport.py','source_tasks/technical_recovery.py',
    'source_tasks/runtime.py','source_tasks/replay.py','source_tasks/evaluator.py','source_tasks/sharding.py'}
# This exact verifier-only optimization retains every comparison and validation.
# Arbitrary replay changes remain outside an operational deployment exception.
REPLAY_HASH_REUSE=(
    '7c454feb389d4a08320543c5fcf19bdf919456eff96765aaadd8ee2e69effb1f',
    '95f68c8b77a0ef3f7ffa02b4d9f2e809d524e280059c840bfacf4333148008e3')
REPLAY_CARD_RECOVERY=(REPLAY_HASH_REUSE[0],
    '3bb39ce801212d6dffd5c2ee0fb97b09a2a3035a1fb546396113705a0d69d01f')
TASK_METADATA_CHANGES={
    'source_tasks/evaluator.py':('1c85b90ab7fc42cc22daabf86332e64bab158d2b6b63138f8c2f7d5f6429d04a',
        'da4675c6d36dead1828916c006ceb0dd65bcbfe4fa69648c2307c116f955646f'),
    'source_tasks/sharding.py':('34193dbf7b63b08d2adef77a8cb1ecee4a4af18a963d43b12823f3a75fb7c48b',
        '8b7b41925271c4b2000463bf00e2da4637e9a7eea576bd0332c90cecae62b4b6')}
VERIFICATION_PREDECESSOR_CHANGE=(
    '52891326d3fe146045bddb0dfca167c3d845ea8a08bdf5b3ca8417f34cbd929e',
    '4fe8b18a61c0a9ddd421fe77e63128f17a0f21cf3cb8bc2d257c2a1e7de173cb')


@lru_cache(maxsize=2)
def _read(path,digest):
    path=Path(path)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_mode&0o022
            or info.st_uid not in {0,os.geteuid()} or info.st_size>1_000_000):
            raise ValueError('Unsafe operational runtime record')
        with os.fdopen(os.dup(fd),'rb') as f:raw=f.read()
    finally:os.close(fd)
    if hashlib.sha256(raw).hexdigest()!=digest:
        raise ValueError('Operational runtime hash mismatch')
    value=json.loads(raw)
    required={'kind','round_id','configuration_sha256','rules_revision','approved_by',
        'approved_at','reason','runtime_settings','before_implementation_digest',
        'after_implementation_digest','competition_source_changes','scientific_source_changes'}
    if set(value)!=required or value['kind']!=KIND:
        raise ValueError('Invalid operational runtime record')
    controls=value['runtime_settings']
    required_controls={'scoring_max_workers','max_submissions_per_paper','shared_max_llm_requests'}
    if (not required_controls<=set(controls) or set(controls)-required_controls-{'scoring_processes'}
        or any(type(n) is not int for n in controls.values())
        or not 1<=controls['scoring_max_workers']<=30
        or not 1<=controls['max_submissions_per_paper']<=12
        or not 1<=controls['shared_max_llm_requests']<=1000):
        raise ValueError('Operational runtime changed fields outside scheduling')
    if 'scoring_processes' in controls and not 1<=controls['scoring_processes']<=min(8,controls['scoring_max_workers']):
        raise ValueError('Scientific process count exceeds paper scheduling capacity')
    for field in ['configuration_sha256','before_implementation_digest','after_implementation_digest']:
        d=value[field]
        if not isinstance(d,str) or len(d)!=64 or any(c not in '0123456789abcdef' for c in d):
            raise ValueError('Invalid operational runtime identity')
    for section,allowed,root in [('competition_source_changes',COMPETITION_FILES,Path(__file__).parent),
            ('scientific_source_changes',SCIENTIFIC_FILES,Path(__file__).parents[1]/'validator/scientific_result_v1')]:
        changes=value[section]
        if not isinstance(changes,dict) or not set(changes)<=allowed:
            raise ValueError('Operational runtime changed a scientific scoring component')
        for name,change in changes.items():
            if set(change)!={'before','after'} or hashlib.sha256((root/name).read_bytes()).hexdigest()!=change['after']:
                raise ValueError('Operational runtime source hash mismatch')
            pair=(change['before'],change['after'])
            if section=='scientific_source_changes':
                if name=='source_tasks/replay.py' and pair not in {REPLAY_HASH_REUSE,REPLAY_CARD_RECOVERY}:
                    raise ValueError('Operational replay change is not an approved exact verifier transition')
                if name in TASK_METADATA_CHANGES and pair!=TASK_METADATA_CHANGES[name]:
                    raise ValueError('Operational task metadata change is not the approved exact transition')
            if section=='competition_source_changes' and name=='scientific_verification.py' and pair!=VERIFICATION_PREDECESSOR_CHANGE:
                raise ValueError('Operational checkpoint change is not the approved exact transition')
    return value


def active(record):
    path=os.environ.get('CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_FILE')
    digest=os.environ.get('CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_SHA256')
    if not path and not digest:return None
    if not path or not digest:raise ValueError('Operational runtime requires a pinned file and hash')
    value=_read(path,digest)
    if value['round_id']!=record.get('round_id'):return None
    if (value['configuration_sha256']!=record.get('configuration_sha256')
        or value['rules_revision']!=record.get('rules_revision',1)):
        raise ValueError('Operational runtime belongs to another scientific policy')
    return value


def compatible(round_id,configuration,*,rules_revision=1):
    from .policy_runtime import policy_runtime_config
    frozen=configuration.get('competition_policy_runtime',{}).get('source_sha256',{})
    current=policy_runtime_config()['source_sha256']
    if frozen==current:return True
    value=active({'round_id':round_id,'configuration_sha256':canonical_sha256(configuration),
                  'rules_revision':rules_revision})
    if value is None:return False
    changes={name:{'before':frozen.get(name),'after':current.get(name)}
             for name in set(frozen)|set(current) if frozen.get(name)!=current.get(name)}
    return changes==value['competition_source_changes']


def implementation_matches(record,before,after):
    value=active(record)
    return value is not None and (before,after)==(
        value['before_implementation_digest'],value['after_implementation_digest'])
