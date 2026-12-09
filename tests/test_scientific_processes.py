from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import json
import os
import sys

import pytest
from competition.scientific_processes import (KIND, PaperProcessError,
                                             ScientificPaperProcesses, validate_request)

STUB=Path(__file__).parent/'fixtures/scientific_process_stub.py'


def request(**changes):
    return dict(kind=KIND,request_id='1'*32,round_id='round',stage='screen',paper_id='paper',
                backend_url='https://backend.example',configuration_sha256='c'*64,
                rules_revision=4,**changes)


def runner(tmp_path,monkeypatch,workers=2):
    monkeypatch.setenv('CLAIMS_PROCESS_TEST_DIRECTORY',str(tmp_path))
    return ScientificPaperProcesses(round_id='round',configuration_sha256='c'*64,
        rules_revision=4,backend_url='https://backend.example',workers=workers,
        evidence_root=tmp_path,command=[sys.executable,str(STUB)])


def call(score,paper):
    return score(round_id='round',stage='screen',paper_id=paper,
                 expected_configuration_sha256='c'*64,expected_rules_revision=4)


def test_fresh_interpreters_have_independent_io_loops_and_bounded_admission(tmp_path,monkeypatch):
    score=runner(tmp_path,monkeypatch)
    with ThreadPoolExecutor(max_workers=4)as pool:
        results=list(pool.map(lambda paper:call(score,paper),['a','b','c','d']))
    assert len({r['pid']for r in results})==4
    assert len({r['sdk_cache']for r in results})==4
    assert all(Path(r['sdk_cache']).is_relative_to(score.directory)for r in results)
    assert all(r['pid']!=os.getpid()and r['loop_id'] for r in results)
    activity=[json.loads(line)for line in(tmp_path/'activity.jsonl').read_text().splitlines()]
    running=peak=0
    for event in activity:
        if event['event']not in {'start','end'}:continue
        running+=1 if event['event']=='start'else-1;peak=max(peak,running)
    assert running==0 and peak==2
    events=[json.loads(line)for line in(score.directory/'events.jsonl').read_text().splitlines()]
    assert sum(e['event']=='finished'for e in events)==4
    assert max(e.get('queue_seconds',0)for e in events)>.1


@pytest.mark.parametrize('paper',['crash','wrong-binding'])
def test_child_failure_does_not_retry_or_invent_a_miner_score(tmp_path,monkeypatch,paper):
    score=runner(tmp_path,monkeypatch,workers=1)
    with pytest.raises(PaperProcessError)as exc:call(score,paper)
    assert 'private-provider-detail'not in str(exc.value)
    activity=[json.loads(line)for line in(tmp_path/'activity.jsonl').read_text().splitlines()]
    assert sum(e['event']=='start'for e in activity)==1
    assert len(list(score.directory.glob('*.stderr.log')))==1
    assert all((p.stat().st_mode&0o777)==0o600 for p in score.directory.glob('*.stderr.log'))
    assert call(score,'next')['status']=='scored'  # failed child released its slot


@pytest.mark.parametrize('changes',[
    {'backend_url':'https://user:password@backend.example'},
    {'backend_url':'https://backend.example?token=secret'},
    {'backend_url':'http://remote.example'}, {'rules_revision':True},
    {'configuration_sha256':'wrong'}, {'stage':'unknown'}, {'request_id':'wrong'},
])
def test_request_rejects_credential_urls_and_invalid_frozen_scope(changes):
    value=request();value.update(changes)
    with pytest.raises(ValueError):validate_request(value)


def test_parent_refuses_stale_policy_before_starting_a_child(tmp_path,monkeypatch):
    score=runner(tmp_path,monkeypatch)
    with pytest.raises(ValueError,match='frozen controller'):
        score(round_id='round',stage='screen',paper_id='p',
              expected_configuration_sha256='d'*64,expected_rules_revision=4)
    assert not(tmp_path/'activity.jsonl').exists()


def test_child_uses_native_cached_scorer_and_current_frozen_bindings(monkeypatch):
    from competition import scientific_process_worker as worker
    from competition import intake_lock,scientific_factory,paper_score_controller,execution_policy
    monkeypatch.setenv('CLAIMS_COMPETITION_CONTROLLER_TOKEN','existing-protected-token')
    row={'round_id':'round','configuration_sha256':'c'*64,'rules_revision':4,'status':'screening',
         'rules_public':{'configuration':{'scientific_scoring':{'protocol_id':'claims-source-task-v1'}}}}
    backend=SimpleNamespace(get_round=lambda rid:row,
                            list_stages=lambda rid:[{'stage':'screen'}])
    monkeypatch.setattr(intake_lock,'CompetitionBackend',lambda **kw:backend)
    # A resumed/frozen score must return without invoking any model function.
    def no_models(**kwargs):raise AssertionError('Cached score made a model call')
    policy=SimpleNamespace(evaluate_for_stage=lambda stage:no_models)
    monkeypatch.setattr(scientific_factory,'create_scientific_policy',lambda *args:policy)
    monkeypatch.setattr(execution_policy,'execution_policy',lambda row:SimpleNamespace(decision_max_workers=20))
    calls=[]
    def native(rid,stage,pid,**kwargs):
        calls.append((rid,stage,pid,kwargs))
        return {'status':'scored','paper_id':pid,'scores':13,'pairs':12}
    monkeypatch.setattr(paper_score_controller,'score_ready_paper',native)
    assert worker.score_request(request())['scores']==13
    args=calls[0];assert args[:3]==('round','screen','paper')
    assert args[3]['expected_configuration_sha256']=='c'*64
    assert args[3]['expected_rules_revision']==4
    assert args[3]['bronze_artifact']=={'validation_protocol':'claims-source-task-v1','paper_id':'paper'}
    assert args[3]['evaluate'].validation_protocol=='claims-source-task-v1'
    row['rules_revision']=5
    with pytest.raises(ValueError,match='round changed'):worker.score_request(request())
    assert len(calls)==1


def test_shared_request_gate_remains_host_wide_across_judge_processes(tmp_path,monkeypatch):
    score=runner(tmp_path,monkeypatch,workers=4)
    monkeypatch.setenv('CLAIMS_PROCESS_TEST_GATE',str(tmp_path/'shared-slots'))
    with ThreadPoolExecutor(max_workers=4)as pool:
        list(pool.map(lambda paper:call(score,paper),['a','b','c','d']))
    active=peak=0
    for line in(tmp_path/'activity.jsonl').read_text().splitlines():
        event=json.loads(line)['event']
        if event not in {'provider-start','provider-end'}:continue
        active+=1 if event=='provider-start'else-1;peak=max(peak,active)
    assert active==0 and peak==2


@pytest.mark.parametrize('model',['deepseek/deepseek-v4-flash-0731','qwen/qwen3.8-flash','moonshotai/kimi-k2.5'])
def test_real_dspy_sdk_wire_is_identical_in_separate_processes(tmp_path,monkeypatch,model):
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import threading
    sent=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            sent.append(body)
            raw=json.dumps({'id':'offline-http','object':'chat.completion','created':1,
                'model':body['model'],'choices':[{'index':0,'finish_reason':'stop',
                'message':{'role':'assistant','content':'{"value":7}'}}],
                'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2}}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base='http://127.0.0.1:'+str(server.server_port)+'/v1'
    monkeypatch.setenv('CLAIMS_PROCESS_TEST_API_BASE',base)
    monkeypatch.setenv('CLAIMS_PROCESS_TEST_MODEL',model)
    score=runner(tmp_path,monkeypatch)
    try:
        from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime
        runtime=SourceTaskRuntime(model=model,api_key='offline-only',api_base=base)
        schema={'type':'object','properties':{'value':{'type':'integer'}},
                'required':['value'],'additionalProperties':False}
        direct=runtime.generate(instructions='Preserve this scientific contract.',
            payload={'stage_schema':schema,'scientific_input':'unchanged'},
            output_dir=tmp_path/'direct'/'PRIMARY',stage='process-wire-parity')
        with ThreadPoolExecutor(max_workers=2)as pool:
            results=list(pool.map(lambda paper:call(score,paper),['wire-a','wire-b']))
        assert len({r['pid']for r in results})==2
        assert direct=={'value':7} and all(r['answer']==direct for r in results)
        assert len(sent)==3 and sent[0]==sent[1]==sent[2]
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)


def test_service_stop_does_not_interrupt_a_judgment_in_the_child(tmp_path,monkeypatch):
    import signal,time
    score=runner(tmp_path,monkeypatch,workers=1)
    with ThreadPoolExecutor(max_workers=1)as pool:
        future=pool.submit(call,score,'signal-test')
        activity=tmp_path/'activity.jsonl';until=time.monotonic()+5
        while not activity.exists():
            assert time.monotonic()<until;time.sleep(.01)
        pid=json.loads(activity.read_text().splitlines()[0])['pid']
        os.kill(pid,signal.SIGINT)
        assert future.result(timeout=5)['status']=='scored'


def test_controller_delegates_only_scoring_and_keeps_stage_advancement(monkeypatch):
    from datetime import datetime,UTC
    from competition import weekly_automation as weekly
    done=set();calls=[]
    record={'round_id':'round','configuration_sha256':'c'*64,'rules_revision':4}
    backend=SimpleNamespace(get_round=lambda rid:record,
        list_stages=lambda rid:[{'stage':'screen','entries':[
            {'hotkey':'baseline','role':'incumbent'},{'hotkey':'miner','role':'challenger'}]}],
        list_sample=lambda rid:[{'stage':'screen','paper_id':'paper'}],
        list_stage_pairs=lambda *args:[{'paper_id':p,'challenger_hotkey':'miner'}for p in done],
        ready_papers=lambda *args,**kwargs:[]if done else['paper'])
    def score(**kwargs):calls.append(kwargs);done.add(kwargs['paper_id']);return{'status':'scored'}
    def parent_model(*args,**kwargs):pytest.fail('Parent must not run a judge')
    inputs=SimpleNamespace(process_paper_scorer=score,rules_revision=4,
        evaluation=SimpleNamespace(configuration_sha256='c'*64,
            configuration={'scientific_scoring':{'protocol_id':'claims-source-task-v1'}}),
        bronze_for_paper=parent_model,evaluate_for_stage=parent_model)
    advances=[]
    def advance(*args,**kwargs):advances.append(True);return{'status':'waiting_for_scores'}
    monkeypatch.setattr(weekly,'advance_ready_stage',advance)
    now=datetime.now(UTC)
    result=weekly._score_active_stage('round',backend=backend,inputs=inputs,now=now,gold_close=now)
    assert result['scored_papers_this_tick']==1 and len(advances)==2
    assert calls==[{'round_id':'round','stage':'screen','paper_id':'paper',
                   'expected_configuration_sha256':'c'*64,'expected_rules_revision':4}]
