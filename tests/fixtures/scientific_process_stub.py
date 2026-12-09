"""Offline child used only by process-boundary integration tests."""
from pathlib import Path
import asyncio
import fcntl
import json
import os
import sys
import time
from contextlib import nullcontext

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from competition.scientific_processes import KIND
from competition.scientific_process_worker import defer_service_stop
from validator.scientific_result_v1.deadline import run_bounded
defer_service_stop()

request = json.loads(sys.stdin.readline())
root = Path(os.environ['CLAIMS_PROCESS_TEST_DIRECTORY'])
def event(what):
    with (root/'activity.jsonl').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(dict(event=what, pid=os.getpid(), time=time.time()))+'\n')
event('start')
if request['paper_id'] == 'crash':
    print('private-provider-detail', file=sys.stderr)
    raise SystemExit(3)

async def inspect_loop():
    await asyncio.sleep(.15)
    return id(asyncio.get_running_loop())
gate = nullcontext()
if os.environ.get('CLAIMS_PROCESS_TEST_GATE'):
    from competition.shared_request_gate import SharedRequestGate
    gate=SharedRequestGate(os.environ['CLAIMS_PROCESS_TEST_GATE'],2)
with gate:
    event('provider-start')
    loop_id = run_bounded(inspect_loop, 2)
    event('provider-end')
result = dict(status='scored', paper_id=request['paper_id'], pid=os.getpid(), loop_id=loop_id,
              sdk_cache=os.environ.get('DSPY_CACHEDIR'))
if request['paper_id'].startswith('wire'):
    from neurons.competition_service import _warm_scientific_transport
    _warm_scientific_transport()
    from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime
    runtime = SourceTaskRuntime(model=os.environ.get('CLAIMS_PROCESS_TEST_MODEL','deepseek/deepseek-v4-flash-0731'), api_key='offline-only',
                                api_base=os.environ['CLAIMS_PROCESS_TEST_API_BASE'])
    schema={'type':'object','properties':{'value':{'type':'integer'}},
            'required':['value'],'additionalProperties':False}
    result['answer'] = runtime.generate(instructions='Preserve this scientific contract.',
        payload={'stage_schema':schema,'scientific_input':'unchanged'},
        output_dir=root/str(os.getpid())/'PRIMARY', stage='process-wire-parity')
event('end')
print(json.dumps(dict(kind=KIND, request_id='wrong' if request['paper_id']=='wrong-binding'
                     else request['request_id'], pid=os.getpid(), result=result,
                     timings={'sdk_initialization_seconds':0,'scoring_seconds':.15})))
