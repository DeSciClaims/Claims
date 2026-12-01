from copy import deepcopy
from contextlib import nullcontext,contextmanager
import hashlib
import json
import io
import tarfile
import shlex
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts import benchmark_package_cpu as bench


@pytest.mark.parametrize('worker,cpu,low,high', [('worker2',16000,15,40),('worker1',4000,3,10)])
def test_comparison_only_changes_admission(worker,cpu,low,high):
    config={'memory_per_job_bytes':4*1024**3, 'host_reserved_memory_bytes':8*1024**3,
            'max_parallel_jobs':40,'cpu_per_job_millis':1000,'host_reserved_cpu_millis':1000}
    before=deepcopy(config)
    for level,count in [('low',low),('high',high)]:
        changed,meta=bench.profile(config,worker=worker,level=level,actual_cpu=cpu)
        assert meta['concurrency']==count
        assert meta['hard_cpu_millis_per_job']==1000
        assert changed['default_cpu_threads']==1
        assert changed['memory_per_job_bytes']==config['memory_per_job_bytes']
        assert changed['host_reserved_memory_bytes']==config['host_reserved_memory_bytes']
        assert (cpu-1000)//changed['cpu_per_job_millis']==count
        assert meta['aggregate_cpu_millis']==cpu-1000
    assert config==before
    with pytest.raises(ValueError,match='geometry'):
        bench.profile(config,worker=worker,level='high',actual_cpu=cpu-1000)


def test_throughput_counts_valid_outputs_not_fast_failures():
    jobs=[{'status':'completed','valid':True,'worker_seconds':100,'cost_usd':.04},
          {'status':'completed','valid':False,'worker_seconds':10,'cost_usd':.01},
          {'status':'timeout','valid':False,'worker_seconds':200}]
    result=bench.summarize(jobs,300)
    assert result['valid_outputs_per_hour']==12
    assert result['completed']==2 and result['failed_or_invalid']==2
    assert result['recorded_cost_usd']==.05
    assert result['failure_counts']['timeout']==1


def test_benchmark_command_preserves_sandbox_and_restores_patch():
    calls=[]
    invoke=lambda *a,**k:calls.append((a,k))
    original_cpu=lambda _:['production-quota']
    control=SimpleNamespace(subprocess=SimpleNamespace(run=invoke),cpu_properties=original_cpu)
    metrics={}
    with pytest.raises(RuntimeError):
        with bench.benchmark_commands(control,'isolated.slice',metrics):
            command=['systemd-run','--unit=claims-job-test','--property=MemoryMax=4294967296',
                     '--property=NoNewPrivileges=yes','env','-i','guest']
            control.subprocess.run(command,timeout=2600)
            assert control.cpu_properties({})==['--property=CPUQuota=100%']
            raise RuntimeError('transport interruption')
    assert control.subprocess.run is invoke and control.cpu_properties is original_cpu
    changed=calls[0][0][0]
    assert '--slice=isolated.slice' in changed
    assert all(value in changed for value in command)
    assert calls[0][1]['timeout']==2600
    assert metrics['unit']=='claims-job-test'


def test_finish_revokes_key_when_transport_delivers_nothing(tmp_path,monkeypatch,capsys):
    monkeypatch.setattr(bench,'ROOT',tmp_path)
    monkeypatch.setattr(bench,'controller_setup',lambda:gateway)
    args=SimpleNamespace(trial='worker2_low_0',paper='P01')
    jid=bench.identity(args.trial,args.paper)
    (tmp_path/'registry').mkdir()
    record={'key_id':'id-only','expires_at':'2026-12-01T12:00:00+00:00',
            'token_limit':2000000,'dollar_limit':.1}
    bench.dump(tmp_path/'registry'/(jid+'.json'),record)
    revoked=[]
    gateway=SimpleNamespace(check_budget=lambda k:SimpleNamespace(tokens=0,dollar_cost_usd=0,over_cap=False),
                            revoke=lambda k:revoked.append(k.key_id))
    monkeypatch.setattr(bench.sys,'stdin',SimpleNamespace(buffer=__import__('io').BytesIO(b'')))
    bench.controller_finish(args)
    result=json.loads(capsys.readouterr().out)
    assert result['status']=='transport_failed' and result['valid'] is False
    assert result['key_revoked'] and revoked==['id-only']
    assert 'value' not in json.dumps(result)


def test_worker_refuses_duplicate_paid_launch(tmp_path,monkeypatch):
    monkeypatch.setattr(bench,'ROOT',tmp_path)
    args=SimpleNamespace(worker='worker2',trial='worker2_low_0',paper='P01')
    root=bench.trial_root(args);root.mkdir(parents=True)
    bench.dump(root/'state.json',{'status':'running','guard_pid':123})
    bench.dump(root/'config.json',{})
    jid=bench.identity(args.trial,args.paper)
    (root/(jid+'.started')).touch()
    files={'input.json':json.dumps({'package_sha256':
        'ceeddfde9d7afe6808d316ef066443acea729c98796eeb16323020a9202e0c23'}).encode(),
        'request.json':b'{"paper":{"paper_id":"P01"}}'}
    phantom=hashlib.sha256(('exclusive-benchmark:'+args.trial).encode()).hexdigest()
    control=SimpleNamespace(_read_bundle=lambda _: (jid,files),LOCK_DIR=tmp_path/'global-locks',
        _allocation_lock=lambda _:nullcontext(),
        _inspect_slots=lambda *a,**k:([],[{'package':phantom}]))
    monkeypatch.setattr(bench,'load_worker',lambda _: (control,{}))
    monkeypatch.setattr(bench.os,'kill',lambda *a:None)
    monkeypatch.setattr(bench.sys,'stdin',SimpleNamespace(buffer=None))
    with pytest.raises(FileExistsError):
        bench.worker_run(args)
    control._inspect_slots=lambda *a,**k:([],[])
    with pytest.raises(RuntimeError,match='guard is no longer held'):
        bench.worker_run(args)


def test_finish_waits_for_worker_before_reading_new_key_registry(tmp_path,monkeypatch,capsys):
    monkeypatch.setattr(bench,'ROOT',tmp_path)
    args=SimpleNamespace(trial='worker2_low_0',paper='P01')
    jid=bench.identity(args.trial,args.paper)
    (tmp_path/'registry').mkdir()
    revoked=[]
    gateway=SimpleNamespace(check_budget=lambda k:SimpleNamespace(tokens=0,dollar_cost_usd=0,over_cap=False),
                            revoke=lambda k:revoked.append(k.key_id))
    monkeypatch.setattr(bench,'controller_setup',lambda:gateway)
    class Input:
        def read(self,limit):
            bench.dump(tmp_path/'registry'/(jid+'.json'),{'key_id':'created-concurrently',
                'expires_at':'2026-12-01T12:00:00+00:00','token_limit':2000000,'dollar_limit':.1})
            return b''
    monkeypatch.setattr(bench.sys,'stdin',SimpleNamespace(buffer=Input()))
    bench.controller_finish(args)
    result=json.loads(capsys.readouterr().out)
    assert result['key_revoked'] and revoked==['created-concurrently']


def archive(files):
    stream=io.BytesIO()
    with tarfile.open(fileobj=stream,mode='w') as tar:
        for name,body in files.items():
            member=tarfile.TarInfo(name);member.size=len(body)
            tar.addfile(member,io.BytesIO(body))
    return stream.getvalue()


def test_bounded_cache_transport_refuses_paths_and_oversize():
    with pytest.raises(ValueError,match='unsafe'):
        bench.bounded_tar(io.BytesIO(archive({'../escape':b'x'})),20000)
    with pytest.raises(ValueError,match='bounds'):
        bench.bounded_tar(io.BytesIO(archive({'safe':b'x'})),10)


def test_cache_reuses_identical_verified_inputs_and_detects_tampering(tmp_path,monkeypatch,capsys):
    monkeypatch.setattr(bench,'ROOT',tmp_path)
    package=b'fixture package';pdf=b'%PDF fixture'
    digest=lambda value:hashlib.sha256(value).hexdigest()
    monkeypatch.setattr(bench,'PACKAGE_SHA',digest(package))
    files={'fixture.whl':package,digest(pdf)+'.pdf':pdf}
    metadata={'worker':'worker2','package_filename':'fixture.whl','package_sha256':digest(package),
              'papers':{'P01':digest(pdf)},'files':{k:digest(v)for k,v in files.items()}}
    files['benchmark-cache-manifest.json']=json.dumps(metadata).encode()
    monkeypatch.setattr(bench.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(archive(files))))
    args=SimpleNamespace(worker='worker2')
    bench.worker_cache(args)
    assert json.loads(capsys.readouterr().out)['cached']
    assert (bench.cache_path('worker2')/'fixture.whl').read_bytes()==package
    bench.worker_cache_status(args)
    assert json.loads(capsys.readouterr().out)['cached']
    (bench.cache_path('worker2')/'fixture.whl').write_bytes(b'modified')
    with pytest.raises(ValueError,match='modified'):
        bench.worker_cache_status(args)


def test_direct_download_checks_origin_size_and_exact_hash(tmp_path):
    body=b'original sealed bytes';url='https://storage.example/object?scoped=read'
    item={'url':url,'host':'storage.example','sha256':hashlib.sha256(body).hexdigest(),'size':len(body)}
    class Response(io.BytesIO):
        def geturl(self):return url
    opener=SimpleNamespace(open=lambda *a,**k:Response(body))
    path=tmp_path/'good';bench.download_verified(item,path,opener=opener)
    assert path.read_bytes()==body
    for fields in [{'host':'different.example'},{'url':'http://storage.example/object'},
                   {'size':len(body)-1},{'sha256':'0'*64}]:
        with pytest.raises(ValueError):
            bench.download_verified(item|fields,tmp_path/str(len(list(tmp_path.iterdir()))),opener=opener)


def test_busy_admission_waits_without_repeating_guest(tmp_path,monkeypatch):
    admitted=[];executed=[]
    @contextmanager
    def acquire(*args,**kwargs):
        admitted.append(1)
        if len(admitted)<3:
            raise RuntimeError('worker is already processing a job: no CPU/memory slot available')
        yield 4
    control=SimpleNamespace(execution_slot=acquire)
    monkeypatch.setattr(bench.time,'sleep',lambda _:None)
    metrics={}
    with pytest.raises(RuntimeError,match='guest failed'):
        with bench.queued_slot(control,{},'hash',lock_dir=tmp_path,staging_bytes=100,metrics=metrics):
            executed.append(1)
            raise RuntimeError('guest failed')
    assert len(admitted)==3 and len(executed)==1
    assert metrics['admission_wait_observations']==2


def test_saved_result_recovery_reuses_revoked_key_and_recorded_cost(tmp_path,monkeypatch,capsys):
    monkeypatch.setattr(bench,'ROOT',tmp_path)
    monkeypatch.setattr(bench,'controller_setup',lambda:pytest.fail('No gateway calls needed for saved-result recovery'))
    # Constructing the client reads protected env but makes no HTTP calls. A
    # sentinel client ensures no key or inference operation is performed.
    monkeypatch.setattr(bench,'controller_setup',lambda:SimpleNamespace())
    args=SimpleNamespace(trial='worker2_low_0',paper='P01',reconcile=True)
    jid=bench.identity(args.trial,args.paper)
    (tmp_path/'registry').mkdir()
    bench.dump(tmp_path/'registry'/(jid+'.json'),{'job_id':jid,'paper_id':'P01',
        'trial':args.trial,'status':'finished','key_id':'already-revoked',
        'summary':{'status':'transport_failed','valid':False,'key_revoked':True,
                   'cost_usd':.012,'tokens':12345,'over_cap':False}})
    payload={'job_id':jid,'status':'completed','artifact':{'saved':True},'benchmark':{'seconds':123}}
    monkeypatch.setattr(bench.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(payload).encode())))
    verified=[]
    monkeypatch.setattr(bench,'gate_output',lambda artifact,private,paper:verified.append((artifact,paper))or[])
    bench.controller_finish(args)
    result=json.loads(capsys.readouterr().out)
    assert result['valid']and result['status']=='completed'and result['key_revoked']
    assert result['cost_usd']==.012 and result['tokens']==12345
    assert result['recovered_from_saved_worker_result']and verified==[({'saved':True},'P01')]
    assert (tmp_path/(jid+'.pre-result-recovery.json')).exists()


def test_private_logging_does_not_change_guest_input_permissions(tmp_path,monkeypatch):
    monkeypatch.setattr(bench,'ROOT',tmp_path)
    script=tmp_path/'fake_worker.py'
    script.write_text('import os,sys\nfrom pathlib import Path\n'
                      'Path("input").mkdir(mode=0o755)\n'
                      'sys.stderr.write("private diagnostic")\n')
    monkeypatch.setattr(bench,'REMOTE_SCRIPT',script)
    monkeypatch.setitem(bench.TARGETS,'worker2',(160,20002,None,tmp_path/'known',sys.executable))
    command=bench.remote_command('worker2','worker-run','--trial','worker2_high','--paper','P01')
    argv=shlex.split(command)
    assert argv[:3]==['sudo','sh','-c']
    subprocess.run(['sh','-c','umask 022; '+argv[3]],cwd=tmp_path,check=True)
    assert stat.S_IMODE((tmp_path/'input').stat().st_mode)==0o755
    assert stat.S_IMODE((tmp_path/'diagnostics').stat().st_mode)==0o700
    logfile=next((tmp_path/'diagnostics').glob('*.stderr'))
    assert stat.S_IMODE(logfile.stat().st_mode)==0o600
    assert logfile.read_text()=='private diagnostic'
