"""CPU quotas, affinity, atomic admission and safe policy transitions."""
import fcntl
import json
import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from competition import worker_capacity as capacity
from competition.worker_control import execution_slot, load_config, _allocation_lock, _slot_state, thread_environment

CONFIG = dict(schema_version=capacity.SCHEMA, memory_per_job_bytes=4*capacity.GIB,
    host_reserved_memory_bytes=8*capacity.GIB, max_parallel_jobs=40,
    cpu_per_job_millis=1000, host_reserved_cpu_millis=1000)


def hierarchy(tmp_path, quotas):
    mount=tmp_path/'cgroup';mount.mkdir()
    for relative, value in quotas.items():
        parent=mount/relative;parent.mkdir(parents=True,exist_ok=True)
        (parent/'cpu.max').write_text(value)
    group=tmp_path/'group';group.write_text('0::/parent/child\n')
    info=tmp_path/'mountinfo';info.write_text(f'1 2 0:1 / {mount} rw - cgroup2 cgroup2 rw\n')
    return group,info


def test_cpu_capacity_honors_affinity_and_the_tightest_ancestor_quota(tmp_path,monkeypatch):
    group,info=hierarchy(tmp_path,{'':'max 100000','parent':'250000 100000','parent/child':'400000 100000'})
    assert capacity.cgroup_cpu_millis(group,info)==2500
    monkeypatch.setattr(capacity,'cgroup_cpu_millis',lambda:2500)
    monkeypatch.setattr(os,'cpu_count',lambda:32)
    monkeypatch.setattr(os,'sched_getaffinity',lambda _:set(range(8)),raising=False)
    assert capacity.cpu_info()==2500
    monkeypatch.setattr(os,'sched_getaffinity',lambda _:{0,1},raising=False)
    assert capacity.cpu_info()==2000


@pytest.mark.parametrize('quota',['oops','0 100000','100000 0','max nonsense','-1 100000'])
def test_bad_or_unreadable_quota_does_not_admit_unbounded_jobs(tmp_path,quota):
    group,info=hierarchy(tmp_path,{'parent':quota})
    with pytest.raises(ValueError,match='quota'):capacity.cgroup_cpu_millis(group,info)
    group.write_text('2:cpu:/legacy\n')
    with pytest.raises(ValueError,match='unified'):capacity.cgroup_cpu_millis(group,info)


def test_cpu_memory_and_ceiling_are_intersected_without_rounding_up():
    assert capacity.admission_slots(CONFIG,214*capacity.GIB,200*capacity.GIB,cpu_millis=16000)==(15,15)
    assert capacity.admission_slots(CONFIG,64*capacity.GIB,60*capacity.GIB,cpu_millis=4000)==(3,3)
    assert capacity.admission_slots(CONFIG,214*capacity.GIB,200*capacity.GIB,cpu_millis=2500)==(1,1)
    assert capacity.admission_slots(CONFIG,214*capacity.GIB,200*capacity.GIB,cpu_millis=1000)==(0,0)
    assert capacity.admission_slots(CONFIG,16*capacity.GIB,9*capacity.GIB,cpu_millis=16000)==(2,0)
    assert capacity.admission_slots({**CONFIG,'max_parallel_jobs':2},214*capacity.GIB,200*capacity.GIB,cpu_millis=16000)==(2,2)
    assert capacity.cpu_properties(CONFIG)==['--property=CPUQuota=100%']
    assert capacity.cpu_properties({**CONFIG,'cpu_per_job_millis':1250})==['--property=CPUQuota=125%']
    assert capacity.cpu_properties({})==[]
    assert all(value.endswith('=1')for value in thread_environment(CONFIG))
    assert all(value.endswith('=2')for value in thread_environment({**CONFIG,'cpu_per_job_millis':2000}))
    assert all(value.endswith('=3')for value in thread_environment({**CONFIG,'default_cpu_threads':3}))


def test_optional_cpu_config_is_paired_typed_and_backward_compatible(tmp_path):
    path=tmp_path/'control.json';base={**CONFIG,'inference_base_url':'https://gateway.example/v1',
        'gateway_ip':'192.0.2.1','gateway_port':443}
    path.write_text(json.dumps(base));assert load_config(path,require_root_owned=False)==base
    for change in ({'cpu_per_job_millis':True},{'cpu_per_job_millis':0},
                   {'host_reserved_cpu_millis':-1},{'cpu_per_job_millis':'1000'}):
        path.write_text(json.dumps({**base,**change}))
        with pytest.raises(ValueError,match='CPU admission'):load_config(path,require_root_owned=False)
    for missing in capacity.CPU_BUDGET_FIELDS:
        body={k:v for k,v in base.items()if k!=missing};path.write_text(json.dumps(body))
        with pytest.raises(ValueError,match='both CPU'):load_config(path,require_root_owned=False)


@contextmanager
def held_slot(directory,slot,metadata):
    directory.mkdir(mode=0o700,exist_ok=True)
    with (directory/f'slot-{slot}.lock').open('w+')as stream:
        os.chmod(stream.name,0o600);stream.write(json.dumps({k:v for k,v in metadata.items()if k!='cpu_millis'}));stream.flush()
        fcntl.flock(stream,fcntl.LOCK_EX)
        if 'cpu_millis' in metadata:
            with (directory/f'slot-{slot}.cpu.lock').open('w+')as budget:
                os.chmod(budget.name,0o600);budget.write(json.dumps({k:metadata[k]for k in ('package','cpu_millis')}));budget.flush()
                fcntl.flock(budget,fcntl.LOCK_EX);yield
        else:yield


def test_high_numbered_and_legacy_jobs_cannot_hide_from_new_cpu_limit(tmp_path,monkeypatch):
    monkeypatch.setattr('competition.worker_control.memory_info',lambda:(214*capacity.GIB,200*capacity.GIB))
    monkeypatch.setattr('competition.worker_control.cpu_info',lambda:4000)
    args=dict(lock_dir=tmp_path/'slots',require_root_owned=False)
    for metadata in ({'package':'a'*64,'staging_bytes':0},
                     {'package':'a'*64,'staging_bytes':0,'cpu_millis':3000}):
        with held_slot(args['lock_dir'],39,metadata):
            with pytest.raises(RuntimeError,match='no CPU/memory'):
                with execution_slot(CONFIG,'a'*64,**args):pass
    # A 2-CPU job remains charged 2 CPUs if the next job asks for only one.
    with held_slot(args['lock_dir'],39,dict(package='a'*64,staging_bytes=0,cpu_millis=2000)):
        with execution_slot(CONFIG,'a'*64,**args):
            with pytest.raises(RuntimeError,match='no CPU/memory'):
                with execution_slot(CONFIG,'a'*64,**args):pass


def test_unconfirmed_leftovers_and_cpu_shrink_report_no_available_slot(tmp_path,monkeypatch):
    monkeypatch.setattr('competition.worker_control.memory_info',lambda:(214*capacity.GIB,200*capacity.GIB))
    cpu=[4000];monkeypatch.setattr('competition.worker_control.cpu_info',lambda:cpu[0])
    args=dict(lock_dir=tmp_path/'slots',require_root_owned=False)
    with execution_slot(CONFIG,'a'*64,**args):
        cpu[0]=1000
        with _allocation_lock(args['lock_dir'],require_root_owned=False):
            count,_,_,available,_=_slot_state(CONFIG,args['lock_dir'])
        assert count==available==0
    jobs=tmp_path/'jobs';(jobs/'slot-39'/'unconfirmed').mkdir(parents=True)
    monkeypatch.setattr('competition.worker_control.JOBS_DIR',jobs);cpu[0]=4000
    with pytest.raises(RuntimeError,match='no CPU/memory'):
        with execution_slot(CONFIG,'a'*64,**args):pass


def try_admit(directory,index):
    import time
    root=Path(directory).parent
    def report(value):
        (root/('attempt-'+str(index))).write_text(value)
    with patch('competition.worker_control.memory_info',return_value=(214*capacity.GIB,200*capacity.GIB)),\
         patch('competition.worker_control.cpu_info',return_value=3000):
        try:
            with execution_slot(CONFIG,'a'*64,lock_dir=Path(directory),require_root_owned=False):
                report('admitted');deadline=time.monotonic()+20
                while not (root/'release').exists():
                    if time.monotonic()>deadline:raise TimeoutError('Test did not release its admitted helper')
                    time.sleep(.01)
                return True
        except RuntimeError:
            report('blocked');return False


def test_separate_helper_processes_cannot_race_past_cpu_budget(tmp_path):
    import multiprocessing
    context=multiprocessing.get_context('spawn')
    import time
    with ProcessPoolExecutor(max_workers=8,mp_context=context)as pool:
        futures=[pool.submit(try_admit,str(tmp_path/'slots'),i)for i in range(8)]
        try:
            deadline=time.monotonic()+20
            while len(list(tmp_path.glob('attempt-*')))<8:
                if time.monotonic()>deadline:raise TimeoutError('Helpers did not report admission')
                time.sleep(.01)
            statuses=[p.read_text()for p in tmp_path.glob('attempt-*')]
            assert statuses.count('admitted')==2
        finally:(tmp_path/'release').touch()
        assert sum(f.result(timeout=20)for f in futures)==2


def test_released_cpu_metadata_is_not_reused_for_a_legacy_job(tmp_path,monkeypatch):
    monkeypatch.setattr('competition.worker_control.memory_info',lambda:(214*capacity.GIB,200*capacity.GIB))
    monkeypatch.setattr('competition.worker_control.cpu_info',lambda:4000)
    directory=tmp_path/'slots';args=dict(lock_dir=directory,require_root_owned=False)
    with execution_slot(CONFIG,'a'*64,**args)as slot:
        base=json.loads((directory/f'slot-{slot}.lock').read_text())
        assert set(base)=={'package','staging_bytes'}  # Old capacity readers remain compatible.
    with held_slot(directory,slot,dict(package='a'*64,staging_bytes=0)):
        with pytest.raises(RuntimeError,match='no CPU/memory'):
            with execution_slot(CONFIG,'a'*64,**args):pass


@pytest.mark.parametrize(('cpu','share','ceiling','memory'), [(16000,375,40,214),(4000,300,10,54)])
def test_optional_cpu_sharing_admits_high_concurrency_without_reducing_hard_quota(tmp_path,monkeypatch,cpu,share,ceiling,memory):
    from contextlib import ExitStack
    config={**CONFIG,'cpu_per_job_millis':share,'cpu_quota_per_job_millis':1000,
            'cpu_slice':'claims-worker-packages.slice','max_parallel_jobs':ceiling}
    monkeypatch.setattr('competition.worker_control.memory_info',lambda:(memory*capacity.GIB,(memory-2)*capacity.GIB))
    monkeypatch.setattr('competition.worker_control.cpu_info',lambda:cpu)
    monkeypatch.setattr('competition.worker_control.JOBS_DIR',tmp_path/'jobs')
    assert capacity.admission_slots(config,memory*capacity.GIB,(memory-2)*capacity.GIB,cpu_millis=cpu)==(ceiling,ceiling)
    assert capacity.cpu_properties(config)==['--slice=claims-worker-packages.slice','--property=CPUQuota=100%']
    assert all(v.endswith('=1') for v in thread_environment(config))
    args=dict(lock_dir=tmp_path/'slots',require_root_owned=False)
    with ExitStack() as stack:
        for _ in range(ceiling):stack.enter_context(execution_slot(config,'a'*64,**args))
        with pytest.raises(RuntimeError,match='no CPU/memory'):
            with execution_slot(config,'a'*64,**args):pass
    with execution_slot(config,'a'*64,**args):pass
    # Memory pressure and CPU capacity reduction continue to reduce admission.
    assert capacity.admission_slots(config,memory*capacity.GIB,12*capacity.GIB,cpu_millis=cpu)[1]==1
    assert capacity.admission_slots(config,memory*capacity.GIB,(memory-2)*capacity.GIB,cpu_millis=2000)[0]<ceiling


@pytest.mark.parametrize('change',[
 {'cpu_quota_per_job_millis':1000}, {'cpu_slice':'claims-worker-packages.slice'},
 {'cpu_quota_per_job_millis':True,'cpu_slice':'claims-worker-packages.slice'},
 {'cpu_quota_per_job_millis':200,'cpu_slice':'claims-worker-packages.slice'},
 {'cpu_quota_per_job_millis':1000,'cpu_slice':'system.slice'},
])
def test_cpu_sharing_rejects_partial_or_unsafe_settings(change):
    with pytest.raises(ValueError,match='CPU sharing'):
        capacity.validate_cpu_config({**CONFIG,'cpu_per_job_millis':375,**change})


def test_cpu_sharing_root_config_round_trip(tmp_path):
    config={**CONFIG,'cpu_per_job_millis':375,'cpu_quota_per_job_millis':1000,
            'cpu_slice':'claims-worker-packages.slice','inference_base_url':'https://gateway.example/v1',
            'gateway_ip':'192.0.2.1','gateway_port':443}
    path=tmp_path/'control.json';path.write_text(json.dumps(config))
    assert load_config(path,require_root_owned=False)==config
