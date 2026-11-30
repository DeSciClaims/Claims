"""Read-only replay of public-paper source eligibility with exact tile-key contracts."""
import argparse
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from validator.scientific_result_v1.source_tasks.contracts import ModelRoute
from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
from validator.scientific_result_v1.source_tasks.operations import Operations
from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime
from validator.scientific_result_v1.source_tasks.store import canonical,sha
from validator.scientific_result_v1.source_tasks.errors import safe_message


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--journal',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--env-file',type=Path,required=True);args=p.parse_args()
    from dotenv import dotenv_values
    key=dotenv_values(args.env_file)['OPENROUTER_API_KEY'];selected={}
    with sqlite3.connect(args.journal.resolve().as_uri()+'?mode=ro',uri=True)as c:
        for(raw,)in c.execute("select b.data from heads h join blobs b on h.sha=b.sha where h.key like 'model-completion:%'"):
            completion=json.loads(raw);role=completion['receipt']['role']
            digest=completion['receipt']['request']['sha256'];row=c.execute('select data from blobs where sha=?',(digest,)).fetchone()
            if row is None or sha(row[0])!=digest:raise ValueError('Changed retained request')
            request=json.loads(row[0])
            if request['operation']=='source_eligibility'and role not in selected:selected[role]=request
    reports=[];args.output.mkdir(parents=True,exist_ok=True)
    for role in ('SOURCE_READER','SECONDARY','ARBITER'):
        request=selected[role];route=ModelRoute.model_validate(request['route'],strict=True)
        ops=SimpleNamespace(routes={role:route},policy_hash=sha(b'eligibility-contract-repair'),harness=None,diagnostic_profiles={})
        prepared=Operations.prepare_request(ops,role,'source_eligibility',request['payload'],EligibilityResponse)
        runtime=SourceTaskRuntime(model=route.model,api_key=key,reasoning_effort='none');report={'role':role,'model':route.model,'passed':False}
        try:
            answer=runtime.generate(instructions=prepared['instructions'],payload={**prepared['payload'],'stage_schema':prepared['stage_schema']},output_dir=args.output/role,stage='eligibility-contract-probe')
            result=EligibilityResponse.model_validate(answer,strict=True)
            expected=[tile['tile_id']for tile in request['payload']['tiles']]
            if [item.tile_id for item in result.items]!=expected:raise ValueError('Eligibility tile coverage changed')
            report.update(passed=True,tiles=len(expected),eligible=sum(item.eligible for item in result.items))
        except Exception as exc:report.update(error_type=type(exc).__name__,error=safe_message(exc,[key])[:1000])
        report['usage']=runtime.usage;reports.append(report)
        (args.output/'summary.json').write_bytes(canonical(reports))
        print(json.dumps({k:v for k,v in report.items()if k!='usage'}),flush=True)


if __name__=='__main__':main()
