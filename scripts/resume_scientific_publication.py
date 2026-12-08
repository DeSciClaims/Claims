"""One-shot publication from an explicitly selected completed audit.

The surrounding operator launcher supplies the existing frozen runtime and
approved preparation-exclusion adapter. No scientific evaluator is invoked.
Always run without --publish and inspect the report first.
"""
import argparse,json,os
from pathlib import Path
from datetime import datetime,UTC
from competition.intake_lock import CompetitionBackend
from competition import scientific_lineage
from competition.publication import canonical_sha256
from competition.scientific_publication_recovery import AuditedPublicationResume,reuse_terminal_inputs


def main():
    p=argparse.ArgumentParser();p.add_argument('--round-id',required=True);p.add_argument('--configuration-sha256',required=True)
    p.add_argument('--audit',required=True);p.add_argument('--audit-sha256',required=True)
    p.add_argument('--output',required=True);p.add_argument('--publish',action='store_true');args=p.parse_args()
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True,mode=0o700)
    def retain(name,value):
        raw=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
        target=output/name;temp=target.with_suffix('.tmp')
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'wb')as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(temp,target)
    backend=CompetitionBackend(base_url='https://api.claims111.ai',controller_token=os.environ['CLAIMS_COMPETITION_CONTROLLER_TOKEN'])
    record=backend.get_round(args.round_id)
    if record['configuration_sha256']!=args.configuration_sha256:raise ValueError('Frozen publication policy changed')
    resume=AuditedPublicationResume(backend=backend,round_id=args.round_id,stage='final',
        audit_path=args.audit,audit_sha256=args.audit_sha256)
    report={'at':datetime.now(UTC).isoformat(),'round_id':args.round_id,'configuration_sha256':args.configuration_sha256,
        'completed_audit_sha256':args.audit_sha256,'state_sha256':resume.state_sha256,
        'lineage_sha256':canonical_sha256(resume.lineage),'sampled_papers':len(resume.lineage),
        'scored_papers':sum('silver_receipt_sha256'in r for r in resume.lineage),
        'excluded_papers':sum('preparation_exclusion_sha256'in r for r in resume.lineage),
        'seed_continuation_references':sum('seed_continuation_sha256'in r for r in resume.lineage),
        'paid_model_calls':0,'scientific_scores_changed':False,'published':False}
    retain('preflight.json',report);print(json.dumps(report),flush=True)
    if not args.publish:return
    from competition import pilot_controller_factory,weekly_automation
    scientific_lineage.verify_current_grid=resume.verify_current_grid
    reuse_terminal_inputs(backend,resume)
    original_publish=backend.publish_round
    def publish(rid,receipt):
        resume.check_current()
        # Retain the exact signed request before network I/O so a transport
        # failure can be retried without rerunning completed audits.
        retain('signed-publication.json',receipt)
        return original_publish(rid,receipt)
    backend.publish_round=publish
    inputs=pilot_controller_factory.create_controller_inputs(record,backend)
    try:result=weekly_automation._publish_final(args.round_id,backend=backend,inputs=inputs,now=datetime.now(UTC))
    finally:
        close=getattr(inputs,'close',None)
        if callable(close):close()
    report.update(at=datetime.now(UTC).isoformat(),published=result.get('status')=='published',result=result)
    retain('result.json',report);print(json.dumps(report),flush=True)


if __name__=='__main__':main()
