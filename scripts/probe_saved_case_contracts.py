"""Replay saved public-paper failed cases with case-bound DSPy contracts, without rescoring history."""
import argparse
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from validator.scientific_result_v1.source_tasks.budgeted_batches import pooled, structured_response, decode_result, witness_aliases
from validator.scientific_result_v1.source_tasks.case_contracts import unpack_case, validate_case, WIRE_FORMAT,portable_unions
from validator.scientific_result_v1.source_tasks.contracts import ModelRoute, MatchResponse, JudgeResponse
from validator.scientific_result_v1.source_tasks.operations import Operations, ROOT
from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime,StrictAdapter
from validator.scientific_result_v1.source_tasks.store import canonical, sha
from validator.scientific_result_v1.source_tasks.errors import safe_message


def read_cases(database, task_ids=()):
    cases=[]
    with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True)as c:
        def blob(digest):
            row=c.execute('select data from blobs where sha=?',(digest,)).fetchone()
            if row is None or sha(row[0])!=digest:raise ValueError('Changed diagnostic evidence')
            return json.loads(row[0])
        for (raw,)in c.execute("select b.data from heads h join blobs b on h.sha=b.sha where h.key like 'budgeted-case:%' order by h.key"):
            saved=json.loads(raw)
            if not saved.get('error') and not task_ids:continue
            payload=blob(saved['batch_payload']['sha256'])
            case=next(case for case in payload['cases']if case['case_id']==saved['case_id'])
            data=unpack_case(payload,case)
            if task_ids and data.get('task',{}).get('task_id') not in task_ids:continue
            receipt=next(blob(ref['sha256'])for ref in saved['run_refs']
                if (blob(ref['sha256']).get('parsed_response')or{}).get('sha256')==saved['batch_response_sha256'])
            original=blob(receipt['request']['sha256'])
            cases.append(dict(key=saved['case_id'],data=data,role=saved['role'],
                operation=saved['operation'],route=original['route']))
    return cases


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--journal',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--env-file',type=Path,required=True)
    p.add_argument('--transport',choices=['json_object','json_schema'],default='json_object')
    p.add_argument('--task-id',action='append',default=[]);p.add_argument('--portable-unions',action='store_true');p.add_argument('--start-at',type=int,default=0);args=p.parse_args()
    from dotenv import dotenv_values
    key=dotenv_values(args.env_file)['OPENROUTER_API_KEY']
    cases=read_cases(args.journal,args.task_id);args.output.mkdir(parents=True,exist_ok=True);reports=[]
    for operation in sorted({case['operation']for case in cases}):
        group=[case for case in cases if case['operation']==operation]
        for offset in range(args.start_at,len(group),4 if operation=='source_match' else 3):
            items=group[offset:offset+(4 if operation=='source_match' else 3)]
            role=items[0]['role'];route=ModelRoute.model_validate(items[0]['route'],strict=True)
            response_type=MatchResponse if operation=='source_match'else JudgeResponse
            payload=pooled(items);payload.update(original_operation=operation,
                case_instructions=(ROOT/(operation+'.txt')).read_text(),
                budgeted_response_format=args.transport,budgeted_wire_format=WIRE_FORMAT)
            ops=SimpleNamespace(routes={role:route},policy_hash=sha(b'case-contract-repair-diagnostic'),harness=None,diagnostic_profiles={})
            prepared=Operations.prepare_request(ops,role,'budgeted_structured_batch',payload,structured_response(response_type))
            runtime=SourceTaskRuntime(model=route.model,api_key=key,reasoning_effort='none')
            if args.transport=='json_schema':runtime.create_adapter=lambda schema:StrictAdapter(portable_unions(schema)if args.portable_unions else schema)
            batch={'operation':operation,'portable_unions':args.portable_unions,'cases':[]};directory=args.output/(operation+'-'+str(offset))
            try:
                answer=runtime.generate(instructions=prepared['instructions'],payload={**payload,'stage_schema':prepared['stage_schema']},
                    output_dir=directory,stage='saved-case-contract-probe')
                parsed=structured_response(response_type).model_validate(answer,strict=True)
                results={item.case_id:item.result for item in parsed.items}
                for item in items:
                    result={'case_id':item['key'],'passed':False}
                    try:
                        raw=canonical(results[item['key']]).decode()
                        validate_case(raw,response_type,item['data'],payload,item['key'])
                        decoded=decode_result(raw,response_type,item['data'],source_aliases=witness_aliases(payload,item['key']))
                        result.update(passed=True,outcome=decoded.state if response_type is MatchResponse else decoded.outcome)
                    except Exception as exc:result.update(error_type=type(exc).__name__,error=safe_message(exc,[key])[:1000])
                    batch['cases'].append(result)
            except Exception as exc:
                batch['error_type']=type(exc).__name__;batch['error']=safe_message(exc,[key])[:1000]
            batch['usage']=runtime.usage;reports.append(batch)
            (args.output/'summary.json').write_bytes(canonical(reports))
            print(json.dumps({k:v for k,v in batch.items()if k!='usage'}),flush=True)
    return reports


if __name__=='__main__':main()
