import argparse
import io
import json
import sys
from datetime import UTC,datetime,timedelta
from types import SimpleNamespace

import pytest

from scripts import benchmark_package_cpu_autonomous as auto
from validator.scientific_result_v1.source_tasks.packages import SCHEMA_HASH
from competition.ssh_worker import _tar_bytes


def paths(tmp_path,monkeypatch):
    monkeypatch.setattr(auto,'STATE',tmp_path/'autonomous')
    monkeypatch.setattr(auto.base,'ROOT',tmp_path)


def test_status_upload_is_metadata_only_and_requires_https(monkeypatch):
    seen=[]
    class Reply(io.BytesIO):pass
    def send(request,timeout):
        seen.append(request)
        return Reply(b'')
    monkeypatch.setattr(auto.urllib.request,'build_opener',lambda *a:SimpleNamespace(open=send))
    body=json.dumps({'sequence':1,'jobs':[]}).encode()
    auto.put_status('https://private.example/scoped-object?signature=fixture',body)
    assert seen[0].method=='PUT'and seen[0].data==body
    assert seen[0].get_header('Content-type')=='application/json'
    with pytest.raises(ValueError):auto.put_status('http://private.example/object',body)


def test_local_queue_executes_each_guest_once_without_ssh_then_gates(tmp_path,monkeypatch):
    paths(tmp_path,monkeypatch)
    args=argparse.Namespace(trial='local_test',worker='worker2')
    root=auto.directory(args.trial);root.mkdir(parents=True)
    jobs=[]
    for i in range(3):
        paper='P'+str(i);jid=auto.base.identity(args.trial,paper)
        name=jid+'.tar';(root/name).write_bytes(_tar_bytes({'request.json':b'{}'}))
        jobs.append({'job_id':jid,'paper_id':paper,'file':name,
                     'key_url':'https://private.example/key/'+jid})
    auto.base.dump(root/'worker.json',{'level':'low','jobs':jobs,'status_url':'https://private.example/object',
                                     'schema_sha256':SCHEMA_HASH})
    trial=auto.base.trial_root(args);trial.mkdir(parents=True)
    guard={'concurrency':2,'seconds':12,'status':'running'}
    monkeypatch.setattr(auto.base,'worker_start',lambda _:auto.base.dump(trial/'state.json',guard))
    stopped=[]
    def stop(_):
        stopped.append(True);auto.base.dump(trial/'state.json',guard|{'status':'finished'})
    monkeypatch.setattr(auto.base,'worker_stop',stop)
    monkeypatch.setattr(auto,'status_uploader',lambda *a:None)
    key={'value':'sk-bf-fixture-secret','expires_at':(datetime.now(UTC)+timedelta(hours=1)).isoformat()}
    monkeypatch.setattr(auto,'https_get',lambda *a:json.dumps(key).encode())
    monkeypatch.setattr(auto.base,'ssh',lambda *a:pytest.fail('No local network dependency during execution'))
    executed=[]
    def run(command,**kwargs):
        content=auto.base.bounded_tar(io.BytesIO(kwargs['input']),1_000_000)
        assert 'ssh'not in command and content['paper-key']==b'sk-bf-fixture-secret'
        paper=command[command.index('--paper')+1];executed.append(paper)
        jid=auto.base.identity(args.trial,paper)
        auto.base.dump(trial/(jid+'.result.json'),{'job_id':jid,'status':'completed',
            'artifact':{'fixture':True},'benchmark':{'seconds':8}})
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(auto.subprocess,'run',run)
    def gate(artifact,directory,paper):
        assert stopped and len(executed)==3
        return []
    monkeypatch.setattr(auto.base,'gate_output',gate)
    monkeypatch.setattr(auto.base,'output_profile',lambda _:{'result_fields':2})
    original=auto.os.umask(0o022)
    try:auto.run_worker(args)
    finally:auto.os.umask(original)
    status=auto.base.read(root/'progress.json')
    assert status['phase']=='finished'and len(status['jobs'])==3
    assert all(j['valid']for j in status['jobs'])and sorted(executed)==['P0','P1','P2']
    assert not list(root.glob('*.tar'))and 'fixture-secret'not in json.dumps(status)


@pytest.mark.parametrize('over_cap',[False,True])
def test_controller_accounts_and_revokes_once_using_metadata_receipt(tmp_path,monkeypatch,over_cap):
    paths(tmp_path,monkeypatch)
    args=argparse.Namespace(trial='local_test',worker='worker2')
    root=auto.directory(args.trial);root.mkdir(parents=True)
    jid=auto.base.identity(args.trial,'P01')
    (tmp_path/'registry').mkdir()
    auto.base.dump(tmp_path/'registry'/(jid+'.json'),{'job_id':jid,'paper_id':'P01','trial':args.trial,
        'key_id':'owned-id','expires_at':(datetime.now(UTC)+timedelta(hours=1)).isoformat(),
        'token_limit':2000000,'dollar_limit':.1})
    auto.base.dump(root/'controller.json',{'bucket':'private','object_key':'benchmark/status',
                                         'jobs':[{'job_id':jid}]})
    metadata={'trial':args.trial,'sequence':3,'phase':'finished','batch_seconds':12,
        'worker':'worker2','level':'low','concurrency':15,'harness_mode':'worker_local_queue_v1',
        'jobs':[{'job_id':jid,'paper_id':'P01','status':'completed','valid':True,'worker_seconds':8}]}
    revocations=[];reads=[]
    def usage(key):
        reads.append(key.key_id)
        return SimpleNamespace(tokens=100,dollar_cost_usd=.005,over_cap=over_cap)
    gateway=SimpleNamespace(check_budget=usage,revoke=lambda k:revocations.append(k.key_id))
    monkeypatch.setattr(auto.base,'controller_setup',lambda:gateway)
    monkeypatch.setattr(auto,'storage',lambda:SimpleNamespace(get_object=lambda **k:{'Body':io.BytesIO(json.dumps(metadata).encode())}))
    auto.watch_controller(args)
    report=auto.base.read(root/'summary.json')
    assert reads==['owned-id']and revocations==['owned-id']
    assert report['jobs'][0]['key_revoked']and report['jobs'][0]['cost_usd']==.005
    assert report['jobs'][0]['valid']is (not over_cap)
    assert report['jobs'][0]['status']==('cap_violation'if over_cap else'completed')


def test_broker_issues_only_requested_keys_once_and_deletes_delivery_on_ack(tmp_path,monkeypatch):
    paths(tmp_path,monkeypatch);(tmp_path/'registry').mkdir()
    ids=['a'*64,'b'*64]
    for i,jid in enumerate(ids):
        auto.base.dump(tmp_path/'registry'/(jid+'.json'),{'job_id':jid,'paper_id':'P'+str(i),
            'key_round_id':'diagnostic','hotkey':'fixture','allowed_models':['approved/model'],
            'token_limit':2000000,'dollar_limit':.1,'delivery_object_key':'owned/'+jid})
    minted=[];puts=[];deletes=[]
    def create(**kwargs):
        minted.append(kwargs)
        assert 3500<(kwargs['expires_at']-datetime.now(UTC)).total_seconds()<=3600
        return SimpleNamespace(key_id='owned-key-id',value='sk-bf-fixture',expires_at=kwargs['expires_at'])
    objects=SimpleNamespace(put_object=lambda **kw:puts.append(kw),delete_object=lambda **kw:deletes.append(kw))
    gateway=SimpleNamespace(create_paper_key=create)
    spec={'bucket':'private','jobs':[{'job_id':jid}for jid in ids]}
    pending={};published=set();removed=set()
    status={'requested':[ids[0]],'received':[]}
    for _ in range(2):auto.provision_requested(gateway,objects,spec,status,pending,published,removed)
    assert len(minted)==1 and len(puts)==1
    assert not auto.base.read(tmp_path/'registry'/(ids[1]+'.json')).get('key_id')
    status['received']=[ids[0]]
    auto.provision_requested(gateway,objects,spec,status,pending,published,removed)
    assert len(minted)==1 and len(deletes)==1 and not pending


@pytest.mark.parametrize('report_error',[False,True])
def test_controller_resume_preserves_completed_batch_even_if_rendering_fails(tmp_path,monkeypatch,report_error):
    paths(tmp_path,monkeypatch)
    args=argparse.Namespace(trial='sequence',worker='worker2')
    root=auto.directory(args.trial);root.mkdir(parents=True)
    entry={'trial':'completed_batch','worker':'worker2','level':'low'}
    auto.base.dump(root/'sequence.json',{'bucket':'private','control_key':'owned/status','entries':[entry]})
    batch=auto.directory(entry['trial']);batch.mkdir(parents=True)
    auto.base.dump(batch/'summary.json',{'usable_for_concurrency_comparison':True})
    monkeypatch.setattr(auto.base,'controller_setup',lambda:None)
    monkeypatch.setattr(auto,'storage',lambda:SimpleNamespace(put_object=lambda **kwargs:None))
    monkeypatch.setattr(auto,'seed',lambda *a:pytest.fail('Never reissue completed jobs'))
    def render(_):
        if report_error:raise KeyError('report-only field')
        return {}
    monkeypatch.setitem(sys.modules,'summary',SimpleNamespace(summarize=render))
    auto.controller_sequence(args)
    result=auto.base.read(root/'control.json')
    assert result['phase']=='finished'and result['completed']==['completed_batch']
    if report_error:assert auto.base.read(root/'report-diagnostic.json')['error_type']=='KeyError'


def test_worker_matrix_resume_skips_completed_execution(tmp_path,monkeypatch):
    paths(tmp_path,monkeypatch)
    args=argparse.Namespace(trial='sequence',worker='worker2')
    root=auto.directory(args.trial);root.mkdir(parents=True)
    entries=[{'trial':'already_done','worker':'worker2','level':'low','seed_url':'https://private/old'},
             {'trial':'next_batch','worker':'worker2','level':'high','seed_url':'https://private/next'}]
    auto.base.dump(root/'matrix.json',{'entries':entries,'control_url':'https://private/control'})
    prior=auto.directory('already_done');prior.mkdir(parents=True)
    auto.base.dump(prior/'progress.json',{'phase':'finished'})
    class StopAfterNext(BaseException):pass
    def read_url(url,limit):
        if url=='https://private/control':return b'{"phase":"running"}'
        if url=='https://private/next':raise StopAfterNext
        pytest.fail('Completed batch must not be fetched or executed again')
    monkeypatch.setattr(auto,'https_get',read_url)
    with pytest.raises(StopAfterNext):auto.worker_matrix(args)
