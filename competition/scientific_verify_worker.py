"""Isolated mechanical replay worker; never launches a controller or LLM call."""
import json
import sys


def run(value):
    from .intake_lock import CompetitionBackend
    from .scientific_lineage import _verify_cached_paper,replay
    from .scientific_verification import code_identity
    from validator.scientific_result_v1.source_tasks.contracts import ComparisonPlan
    if value['identity']!=code_identity(replay):raise ValueError('Scientific worker implementation differs from parent')
    current=ComparisonPlan.model_validate_json(json.dumps(value['current']),strict=True)
    aliases=value['plan_data']['alias_by_hotkey']
    evidence,heads,hit=_verify_cached_paper(value['round_id'],value['stage'],value['paper_id'],
        backend=CompetitionBackend(**value['backend']),record=value['record'],plan_data=value['plan_data'],
        current=current,aliases=aliases,hotkeys={v:k for k,v in aliases.items()},pairs=value['pairs'],
        first_round_policy=value['first_round_policy'],identity=value['identity'],plan_head=value['plan_head'])
    return {'evidence':evidence,'heads':heads,'cache_hit':hit}


if __name__=='__main__':
    try:
        raw=sys.stdin.buffer.read(16*1024*1024+1)
        if len(raw)>16*1024*1024:raise ValueError('Scientific worker control payload too large')
        print(json.dumps(run(json.loads(raw)),sort_keys=True))
    except Exception as exc:
        # No credentials, payloads or private source passages in worker errors.
        print(json.dumps({'error_type':type(exc).__name__}))
        raise SystemExit(1)
