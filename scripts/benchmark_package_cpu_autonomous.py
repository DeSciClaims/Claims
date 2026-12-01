"""Worker-local benchmark queues with controller-side accounting.

Only initial seeding uses the operator's SSH connection. Transient services on
the trusted VMs execute and account for the batch. A private, object-scoped PUT
URL carries metadata receipts; account credentials and source content stay off
that channel. Original one-hour keys, money/token caps and guest limits apply.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import UTC,datetime,timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import contextlib

sys.path.insert(0,str(Path(__file__).resolve().parent))
try:
    import benchmark as base
except ModuleNotFoundError:
    import benchmark_package_cpu as base

SELF=base.ROOT/'autonomous.py'
STATE=base.ROOT/'autonomous'


def directory(trial):
    base.identity(trial,'')
    return STATE/trial


def storage():
    from competition.hippius import hippius_s3_client
    return hippius_s3_client(endpoint=os.environ['CLAIMS_HIPPIUS_ENDPOINT'],
        access_key_id=os.environ['CLAIMS_HIPPIUS_ACCESS_KEY_ID'],
        secret_access_key=os.environ['CLAIMS_HIPPIUS_SECRET_ACCESS_KEY'])


def unit(trial,role):
    return 'claims-cpu-'+role+'-'+hashlib.sha256(trial.encode()).hexdigest()[:12]


def spawn(args,role,python):
    runtime=43200 if role in {'worker-matrix','controller-sequence'}else 14400
    subprocess.run(['systemd-run','--quiet','--collect','--unit='+unit(args.trial,role),
        '--property=RuntimeMaxSec='+str(runtime),python,'-I',str(SELF),role,
        '--trial',args.trial,'--worker',args.worker],check=True)


def seed(args):
    base.controller_setup()
    from competition.worker_bundle import build_worker_bundle
    from competition.worker_contract import build_worker_contract
    from competition.ssh_worker import _tar_bytes
    from validator.scientific_result_v1.source_tasks.packages import SCHEMA_HASH
    manifest=base.read(base.ROOT/'manifest.json')
    papers=[p for p in manifest['papers']if args.worker=='worker2' or
            p['paper_id']in manifest['worker1_paper_ids']]
    root=directory(args.trial);root.mkdir(parents=True,mode=0o700,exist_ok=False)
    policy=manifest['worker_policy'];objects=storage()
    bucket=os.environ['CLAIMS_HIPPIUS_LOG_BUCKET']
    object_key='benchmarks/cpu_20261130/'+args.trial+'/status.json'
    status_url=objects.generate_presigned_url('put_object',Params={
        'Bucket':bucket,'Key':object_key,'ContentType':'application/json'},ExpiresIn=14400)
    spec={'trial':args.trial,'worker':args.worker,'level':args.level,
          'jobs':[],'status_url':status_url,'package_sha256':manifest['package_sha256'],
          'schema_sha256':SCHEMA_HASH}
    files={}
    registry=base.ROOT/'registry';registry.mkdir(mode=0o700,exist_ok=True)
    try:
        package=Path(manifest['package_path']).read_bytes()
        for paper in papers:
            jid=base.identity(args.trial,paper['paper_id'])
            path=registry/(jid+'.json')
            with path.open('x')as stream:
                json.dump({'job_id':jid,'paper_id':paper['paper_id'],'trial':args.trial,'status':'creating_key'},stream)
            path.chmod(0o600)
            job={'job_id':jid,'paper_id':paper['paper_id'],'paper':paper['paper'],
                 'package_sha256':manifest['package_sha256'],'expected_pdf_sha256':paper['pdf_sha256'],
                 'manifest':manifest['manifest']}
            contract=build_worker_contract(job,allowed_models=tuple(policy['allowed_models']),
                max_output_tokens=policy['max_inference_output_tokens'],
                paper_token_limit=policy['published_token_ceiling'],dollar_limit_usd=policy['dollar_limit_usd'],
                output_schema=policy['output_schema'])
            job['worker_contract']=contract
            content=build_worker_bundle(job=job,package=package,pdf=Path(paper['pdf_path']).read_bytes())
            content.pop(contract['package_filename']);content.pop('paper.pdf')
            content['benchmark-cache.json']=json.dumps({'package_filename':contract['package_filename'],
                'package_sha256':manifest['package_sha256'],'pdf_sha256':paper['pdf_sha256']}).encode()
            delivery='benchmarks/cpu_20261130/'+args.trial+'/keys/'+jid+'.json'
            entry={'job_id':jid,'paper_id':paper['paper_id'],'delivery_object_key':delivery,
                'key_url':objects.generate_presigned_url('get_object',
                    Params={'Bucket':bucket,'Key':delivery},ExpiresIn=14400)}
            base.dump(path,entry|{'trial':args.trial,'status':'awaiting_execution',
                'token_limit':policy['published_token_ceiling'],'dollar_limit':policy['dollar_limit_usd'],
                'allowed_models':list(contract['allowed_models']),'hotkey':manifest['hotkey'],
                'key_round_id':manifest['run_id']+'_'+args.trial})
            body=_tar_bytes(content)
            name=jid+'.tar';files[name]=body
            spec['jobs'].append(entry|{'file':name,'sha256':hashlib.sha256(body).hexdigest()})
        # Seeds contain no paper keys. Mint a fresh normal key only when an
        # execution thread requests its next paper, preserving its full hour.
        base.dump(root/'controller.json',{'bucket':bucket,'object_key':object_key,
            'worker':args.worker,'level':args.level,'trial':args.trial,'jobs':spec['jobs'],
            'schema_sha256':SCHEMA_HASH})
        objects.put_object(Bucket=bucket,Key=object_key,Body=json.dumps({
            'trial':args.trial,'worker':args.worker,'level':args.level,'sequence':0,
            'phase':'seeded','jobs':[],'total':len(spec['jobs'])}).encode(),ContentType='application/json')
        spawn(args,'controller-watch',base.CONTROLLER_PYTHON)
        deadline=time.monotonic()+45
        while not (root/'controller-progress.json').exists():
            if time.monotonic()>deadline:raise RuntimeError('accounting watcher did not become ready')
            time.sleep(.2)
        files['batch.json']=json.dumps(spec,sort_keys=True).encode()
        sys.stdout.buffer.write(_tar_bytes(files));sys.stdout.buffer.flush()
    except BaseException:
        subprocess.run(['systemctl','stop',unit(args.trial,'controller-watch')],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
        raise


def receive_seed(args,stream=None):
    files=base.bounded_tar(stream or sys.stdin.buffer,50_000_000)
    spec=json.loads(files.pop('batch.json'))
    cache=base.read(base.cache_path(args.worker)/'benchmark-cache-manifest.json')
    if (spec['trial']!=args.trial or spec['worker']!=args.worker or spec['level']not in {'low','high'}
        or spec['package_sha256']!=base.PACKAGE_SHA or len(spec['jobs'])!=len(cache['papers'])
        or {j['paper_id']for j in spec['jobs']}!=set(cache['papers'])):
        raise ValueError('batch differs from frozen worker workload')
    if set(files)!={j['file']for j in spec['jobs']}:
        raise ValueError('batch has unexpected files')
    for job in spec['jobs']:
        if (job['job_id']!=base.identity(args.trial,job['paper_id']) or
            job['file']!=job['job_id']+'.tar' or hashlib.sha256(files[job['file']]).hexdigest()!=job['sha256']):
            raise ValueError('batch input identity differs')
    root=directory(args.trial);root.mkdir(parents=True,mode=0o700,exist_ok=False)
    for name,body in files.items():
        path=root/name;path.write_bytes(body);path.chmod(0o600)
    base.dump(root/'worker.json',spec)
    print(json.dumps({'seeded':True,'jobs':len(spec['jobs']),'trial':args.trial}))


def launch_worker(args):
    root=directory(args.trial)
    spec=base.read(root/'worker.json')
    if spec['worker']!=args.worker:raise ValueError('wrong worker')
    with (root/'launched').open('x')as stream:stream.write(datetime.now(UTC).isoformat())
    spawn(args,'worker-run-batch',base.TARGETS[args.worker][4])
    print(json.dumps({'launched':True,'trial':args.trial}))


def put_status(url,body):
    parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!='https' or parsed.username or parsed.password or parsed.fragment:
        raise ValueError('unsafe status URL')
    opener=urllib.request.build_opener(base.NoRedirect())
    request=urllib.request.Request(url,data=body,method='PUT',headers={'Content-Type':'application/json'})
    with opener.open(request,timeout=20)as response:response.read(1024)


def status_uploader(root,url,done):
    sent=-1;failures=0
    while True:
        status=base.read(root/'progress.json')
        if status['sequence']!=sent:
            try:
                put_status(url,json.dumps(status,sort_keys=True).encode())
                sent=status['sequence']
            except Exception as exc:
                failures+=1
                base.dump(root/'upload-diagnostic.json',{'failures':failures,'error_type':type(exc).__name__})
        if done.is_set() and sent==status['sequence']:break
        if done.is_set() and failures>20:break
        time.sleep(2)


def run_worker(args):
    # Match the normal helper's input-directory umask. Seed files and logs have
    # explicit private modes; inherited logging umasks must never reach guests.
    os.umask(0o022)
    root=directory(args.trial);spec=base.read(root/'worker.json')
    args.level=spec['level']
    status={'trial':args.trial,'worker':args.worker,'level':args.level,'sequence':1,
            'phase':'starting','jobs':[],'requested':[],'received':[],
            'total':len(spec['jobs']),'harness_mode':'worker_local_queue_v1'}
    lock=threading.Lock()
    def mark(name,jid):
        with lock:
            status[name].append(jid);status['sequence']+=1;base.dump(root/'progress.json',status)
    base.dump(root/'progress.json',status)
    done=threading.Event();uploader=threading.Thread(target=status_uploader,
        args=(root,spec['status_url'],done),daemon=True);uploader.start()
    try:
        from validator.scientific_result_v1.source_tasks.packages import SCHEMA_HASH
        if SCHEMA_HASH!=spec['schema_sha256']:raise ValueError('mechanical schema differs before execution')
        base.worker_start(args)
        guard=base.read(base.trial_root(args)/'state.json')
        status.update(phase='running',concurrency=guard['concurrency']);status['sequence']+=1
        base.dump(root/'progress.json',status)
        def execute(job):
            mark('requested',job['job_id'])
            while True:
                try:
                    key=json.loads(https_get(job['key_url'],10_000));break
                except Exception:
                    guard_state=base.read(base.trial_root(args)/'state.json')
                    if guard_state['status']!='running':raise RuntimeError('benchmark guard stopped before key delivery')
                    if spec.get('control_url'):
                        try:
                            if json.loads(https_get(spec['control_url'],1_000_000))['phase']=='failed':
                                raise RuntimeError('benchmark controller stopped')
                        except RuntimeError:raise
                        except Exception:pass
                    time.sleep(2)
            if key.get('error'):raise RuntimeError('benchmark key delivery failed')
            mark('received',job['job_id'])
            path=root/job['file'];diagnostic=root/(job['job_id']+'.stderr')
            content=base.bounded_tar(io.BytesIO(path.read_bytes()),1_000_000)
            from competition.ssh_worker import _tar_bytes
            packet=_tar_bytes(content|{'paper-key':key['value'].encode()})
            with os.fdopen(os.open(diagnostic,os.O_CREAT|os.O_WRONLY|os.O_TRUNC,0o600),'wb')as errors:
                result=subprocess.run([base.TARGETS[args.worker][4],'-I',str(base.REMOTE_SCRIPT),
                    'worker-run','--worker',args.worker,'--trial',args.trial,'--paper',job['paper_id'],
                    '--cached-inputs'],input=packet,stdout=subprocess.DEVNULL,stderr=errors,
                    timeout=2800,check=False)
            saved=base.trial_root(args)/(job['job_id']+'.result.json')
            summary={'job_id':job['job_id'],'paper_id':job['paper_id'],
                'execution_finished_at':datetime.now(UTC).isoformat(),
                'key_expired_before_finish':datetime.now(UTC)>=datetime.fromisoformat(key['expires_at'])}
            if saved.exists():
                body=saved.read_bytes();record=json.loads(body)
                if record['job_id']!=job['job_id']:raise ValueError('saved identity differs')
                summary.update(status=record['status'],worker_seconds=record.get('benchmark',{}).get('seconds'),
                    telemetry=record.get('benchmark',{}),result_sha256=hashlib.sha256(body).hexdigest())
            else:
                summary.update(status='benchmark_process_failed',returncode=result.returncode,valid=False)
            # Keep source outputs, discard only this consumed scoped-key input.
            path.unlink()
            return summary
        with ThreadPoolExecutor(max_workers=guard['concurrency'])as pool:
            pending={pool.submit(execute,j):j for j in spec['jobs']}
            for future in as_completed(pending):
                job=pending[future]
                try:summary=future.result()
                except Exception as exc:
                    summary={'job_id':job['job_id'],'paper_id':job['paper_id'],
                        'status':'benchmark_process_failed','valid':False,'error_type':type(exc).__name__}
                with lock:
                    status['jobs'].append(summary);status['sequence']+=1
                    base.dump(root/'progress.json',status)
        base.worker_stop(args)
        final=base.read(base.trial_root(args)/'state.json')
        status.update(phase='validating',worker_final=final,batch_seconds=final['seconds']);status['sequence']+=1
        base.dump(root/'progress.json',status)
        # Independent root mechanical checks run after the timed section, so
        # they do not compete with package inference or PDF parsing for CPU.
        validation=root/'validation';validation.mkdir(mode=0o700)
        for job in status['jobs']:
            job['valid']=False
            if job['status']=='completed':
                body=(base.trial_root(args)/(job['job_id']+'.result.json')).read_bytes()
                record=json.loads(body)
                codes=base.gate_output(record['artifact'],validation,job['paper_id'])
                job.update(valid=not codes,gate_error_codes=codes,
                           output_profile=base.output_profile(record['artifact']))
            if job.get('key_expired_before_finish'):
                job.update(valid=False,status='benchmark_key_expired')
        from validator.scientific_result_v1.source_tasks.packages import SCHEMA_HASH
        status.update(phase='finished',schema_sha256=SCHEMA_HASH);status['sequence']+=1
        base.dump(root/'progress.json',status)
    except Exception as exc:
        status.update(phase='failed',error_type=type(exc).__name__);status['sequence']+=1
        base.dump(root/'progress.json',status)
        if (base.trial_root(args)/'state.json').exists():
            (base.trial_root(args)/'stop').touch(mode=0o600)
    finally:
        done.set();uploader.join(timeout=65)


def provision_requested(gateway,objects,spec,status,pending,published,removed):
    expected={j['job_id']for j in spec['jobs']}
    requested=set(status.get('requested',[]));received=set(status.get('received',[]))
    if not requested<=expected or not received<=requested:raise ValueError('unexpected key request')
    for jid in requested:
        path=base.ROOT/'registry'/(jid+'.json');entry=base.read(path)
        if not entry.get('key_id') and not entry.get('key_error_type'):
            try:
                key=gateway.create_paper_key(round_id=entry['key_round_id'],paper_id=entry['paper_id'],
                    hotkey=entry['hotkey'],allowed_models=tuple(entry['allowed_models']),
                    token_limit=entry['token_limit'],dollar_limit=entry['dollar_limit'],
                    expires_at=datetime.now(UTC)+timedelta(hours=1))
                pending[jid]={'value':key.value,'expires_at':key.expires_at.isoformat()}
                entry.update(key_id=key.key_id,expires_at=key.expires_at.isoformat(),status='dispatched')
            except Exception as exc:
                entry['key_error_type']=type(exc).__name__;pending[jid]={'error':type(exc).__name__}
            base.dump(path,entry)
        if jid not in published and jid not in received:
            if jid not in pending:
                # Recover delivery after a broker restart without issuing a
                # second key. A missing object is an explicit harness failure.
                try:
                    item=objects.get_object(Bucket=spec['bucket'],Key=entry['delivery_object_key'])
                    try:pending[jid]=json.loads(item['Body'].read(10000))
                    finally:item['Body'].close()
                except Exception:pending[jid]={'error':'KeyDeliveryStateLost'}
            objects.put_object(Bucket=spec['bucket'],Key=entry['delivery_object_key'],
                Body=json.dumps(pending[jid]).encode(),ContentType='application/json')
            published.add(jid)
        if jid in received and jid not in removed:
            objects.delete_object(Bucket=spec['bucket'],Key=entry['delivery_object_key'])
            pending.pop(jid,None);removed.add(jid)


def watch_controller(args):
    gateway=base.controller_setup();objects=storage()
    from competition.bifrost import PaperKey
    root=directory(args.trial);spec=base.read(root/'controller.json')
    accounted={};sequence=-1;began=time.monotonic();pending={};published=set();removed=set()
    for job in spec['jobs']:
        entry=base.read(base.ROOT/'registry'/(job['job_id']+'.json'))
        prior=entry.get('summary')or{}
        if prior.get('key_revoked')is True:
            accounted[job['job_id']]={k:prior[k]for k in
                ['tokens','cost_usd','over_cap','usage_error_type','key_revoked','key_never_issued']if k in prior}
    while time.monotonic()-began<10800:
        try:
            response=objects.get_object(Bucket=spec['bucket'],Key=spec['object_key'])
            try:body=response['Body'].read(2_000_001)
            finally:response['Body'].close()
            if len(body)>2_000_000:raise ValueError('status exceeds bound')
            status=json.loads(body)
            if status['trial']!=args.trial or status['sequence']<sequence:raise ValueError('stale status')
            sequence=status['sequence']
            expected={j['job_id']:j for j in spec['jobs']}
            receipts={j['job_id']:j for j in status['jobs']}
            if not set(receipts)<=set(expected):raise ValueError('unexpected job receipt')
            provision_requested(gateway,objects,spec,status,pending,published,removed)
            for jid in expected:
                if jid not in receipts and status['phase']not in {'failed'}:continue
                entry=base.read(base.ROOT/'registry'/(jid+'.json'))
                receipt=receipts.get(jid,{'job_id':jid,'paper_id':entry['paper_id'],
                    'status':'benchmark_not_executed','valid':False})
                if receipt['paper_id']!=entry['paper_id']:raise ValueError('paper receipt differs')
                if jid not in accounted:
                    usage={}
                    if not entry.get('key_id'):
                        usage={'tokens':0,'cost_usd':0,'key_never_issued':True}
                    else:
                        key=PaperKey(entry['key_id'],'',datetime.fromisoformat(entry['expires_at']),
                            entry['token_limit'],entry['dollar_limit'])
                    if entry.get('key_id') and datetime.now(UTC)<key.expires_at:
                        try:
                            u=gateway.check_budget(key)
                            usage={'tokens':u.tokens,'cost_usd':u.dollar_cost_usd,'over_cap':u.over_cap}
                        except Exception as exc:usage['usage_error_type']=type(exc).__name__
                    elif entry.get('key_id'):usage['usage_error_type']='ExpiredBeforeAccounting'
                    if entry.get('key_id'):gateway.revoke(key)
                    accounted[jid]=usage|{'key_revoked':True}
                summary=receipt|accounted[jid]
                if summary.get('over_cap'):summary.update(valid=False,status='cap_violation')
                entry.update(status='finished',summary=summary)
                base.dump(base.ROOT/'registry'/(jid+'.json'),entry)
            base.dump(root/'controller-progress.json',status|{'accounted_jobs':len(accounted)})
            if status['phase']in {'finished','failed'}:
                jobs=[base.read(base.ROOT/'registry'/(j['job_id']+'.json'))['summary']for j in spec['jobs']]
                report={**status,**base.summarize(jobs,status.get('batch_seconds',1)),
                    'jobs':jobs,'total':len(spec['jobs']),'status':'finished'if status['phase']=='finished'else'failed',
                    'usable_for_concurrency_comparison':status['phase']=='finished'and
                        all(j.get('valid')is not None and not j['status'].startswith('benchmark_')for j in jobs)}
                base.dump(root/'summary.json',report)
                for job in spec['jobs']:
                    entry=base.read(base.ROOT/'registry'/(job['job_id']+'.json'))
                    if entry.get('delivery_object_key'):
                        objects.delete_object(Bucket=spec['bucket'],Key=entry['delivery_object_key'])
                return
        except Exception as exc:
            base.dump(root/'controller-poll-diagnostic.json',{'error_type':type(exc).__name__,
                'elapsed_seconds':time.monotonic()-began,'accounted_jobs':len(accounted)})
        time.sleep(10)
    # Expired seeds cannot continue making model calls; revoke own keys anyway.
    for job in spec['jobs']:
        if job['job_id']in accounted:continue
        entry=base.read(base.ROOT/'registry'/(job['job_id']+'.json'))
        if entry.get('key_id'):
            gateway.revoke(PaperKey(entry['key_id'],'',datetime.fromisoformat(entry['expires_at']),
                entry['token_limit'],entry['dollar_limit']))
    base.dump(root/'controller-failed.json',{'status':'benchmark_status_unavailable','accounted_jobs':len(accounted)})


def state(args):
    root=directory(args.trial)
    for name in ['summary.json','controller-progress.json','progress.json']:
        if (root/name).exists():
            print(json.dumps(base.read(root/name)));return
    print(json.dumps({'phase':'seeded','trial':args.trial}))


def prepare_sequence(args):
    base.controller_setup();objects=storage()
    root=directory(args.trial);root.mkdir(parents=True,mode=0o700,exist_ok=False)
    entries=[{'trial':'local16_low_v1','worker':'worker2','level':'low'},
             {'trial':'local16_high_v1','worker':'worker2','level':'high'},
             {'trial':'local4_low_a','worker':'worker1','level':'low'},
             {'trial':'local4_high_a','worker':'worker1','level':'high'},
             {'trial':'local4_high_b','worker':'worker1','level':'high'},
             {'trial':'local4_low_b','worker':'worker1','level':'low'}]
    bucket=os.environ['CLAIMS_HIPPIUS_LOG_BUCKET']
    prefix='benchmarks/cpu_20261130/'+args.trial+'/'
    control_key=prefix+'control.json'
    def get_url(key):
        return objects.generate_presigned_url('get_object',Params={'Bucket':bucket,'Key':key},ExpiresIn=43200)
    for entry in entries:
        entry['seed_key']=prefix+entry['trial']+'.seed.tar'
        entry['seed_url']=get_url(entry['seed_key'])
    config={'sequence':args.trial,'bucket':bucket,'control_key':control_key,'entries':entries}
    base.dump(root/'sequence.json',config)
    control={'sequence':args.trial,'phase':'prepared','completed':[],'current':None}
    objects.put_object(Bucket=bucket,Key=control_key,Body=json.dumps(control).encode(),ContentType='application/json')
    bootstrap={worker:{'sequence':args.trial,'worker':worker,'control_url':get_url(control_key),
        'entries':[e for e in entries if e['worker']==worker]}for worker in ['worker1','worker2']}
    # Only object-scoped read URLs leave the controller, never account keys.
    print(json.dumps(bootstrap))


def enroll_matrix(args):
    document=json.loads(sys.stdin.buffer.read(100_001))
    if document['sequence']!=args.trial or document['worker']!=args.worker:
        raise ValueError('wrong sequence enrollment')
    for entry in document['entries']:
        base.identity(entry['trial'],'')
        if entry['worker']!=args.worker or entry['level']not in {'low','high'}:
            raise ValueError('wrong worker matrix')
    root=directory(args.trial);root.mkdir(parents=True,mode=0o700,exist_ok=False)
    base.dump(root/'matrix.json',document)
    spawn(args,'worker-matrix',base.TARGETS[args.worker][4])
    print(json.dumps({'enrolled':True,'worker':args.worker,'trials':len(document['entries'])}))


def https_get(url,limit):
    parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!='https' or parsed.username or parsed.password or parsed.fragment:
        raise ValueError('unsafe mailbox URL')
    opener=urllib.request.build_opener(base.NoRedirect())
    with opener.open(url,timeout=30)as response:body=response.read(limit+1)
    if len(body)>limit:raise ValueError('mailbox body exceeds bound')
    return body


def worker_matrix(args):
    root=directory(args.trial);config=base.read(root/'matrix.json')
    for entry in config['entries']:
        existing=directory(entry['trial'])/'progress.json'
        if existing.exists():
            prior=base.read(existing)
            if prior['phase']=='finished':continue
            if prior['phase']=='failed':raise RuntimeError('Failed batch requires inspection; never rerun it implicitly')
        while True:
            try:
                control=json.loads(https_get(config['control_url'],1_000_000))
                if control['phase']=='failed':return
                body=https_get(entry['seed_url'],50_000_000)
                break
            except Exception as exc:
                base.dump(root/'matrix-progress.json',{'phase':'waiting_for_seed','trial':entry['trial'],
                    'last_poll_error_type':type(exc).__name__})
            time.sleep(10)
        options=argparse.Namespace(**entry)
        receive_seed(options,io.BytesIO(body))
        batch=base.read(directory(entry['trial'])/'worker.json')
        batch['control_url']=config['control_url'];base.dump(directory(entry['trial'])/'worker.json',batch)
        launch_worker(options)
        while True:
            progress=directory(entry['trial'])/'progress.json'
            if progress.exists():
                status=base.read(progress)
                base.dump(root/'matrix-progress.json',{'phase':status['phase'],'trial':entry['trial'],
                    'completed':len(status['jobs']),'total':status['total']})
                if status['phase']in {'finished','failed'}:break
            time.sleep(5)
        if status['phase']=='failed':return
    base.dump(root/'matrix-progress.json',{'phase':'finished','worker':args.worker})


def start_sequence(args):
    with (directory(args.trial)/'started').open('x')as stream:stream.write(datetime.now(UTC).isoformat())
    spawn(args,'controller-sequence',base.CONTROLLER_PYTHON)
    print(json.dumps({'started':True,'sequence':args.trial}))


class BinaryCapture:
    def __init__(self):self.buffer=io.BytesIO()
    def write(self,text):return self.buffer.write(text.encode())
    def flush(self):pass


def controller_sequence(args):
    base.controller_setup();objects=storage()
    root=directory(args.trial);config=base.read(root/'sequence.json')
    control={'sequence':args.trial,'phase':'running','completed':[],'current':None,
             'harness_mode':'worker_local_queue_v1'}
    def publish():
        base.dump(root/'control.json',control)
        objects.put_object(Bucket=config['bucket'],Key=config['control_key'],
            Body=json.dumps(control,sort_keys=True).encode(),ContentType='application/json')
    def render():
        try:
            from summary import summarize
            comparison=summarize(base.ROOT);comparison['benchmark_status']=control
            base.dump(base.ROOT/'comparison-summary.json',comparison)
        except Exception as exc:
            # Valid executions and advancement must not depend on presentation.
            base.dump(root/'report-diagnostic.json',{'error_type':type(exc).__name__,
                'completed':control['completed']})
    for entry in config['entries']:
        control.pop('progress',None)
        control['current']={k:entry[k]for k in ['trial','worker','level']};publish()
        options=argparse.Namespace(**entry)
        try:
            previous=directory(entry['trial'])/'summary.json'
            if previous.exists():
                if not base.read(previous)['usable_for_concurrency_comparison']:
                    raise RuntimeError('Prior incomplete batch requires inspection; do not rerun it')
                control['completed'].append(entry['trial']);publish();render()
                continue
            capture=BinaryCapture()
            with contextlib.redirect_stdout(capture):seed(options)
            packet=capture.buffer.getvalue()
            # Seeds contain headers only. Normal one-hour paper keys are
            # issued just in time and their delivery objects are deleted on ACK.
            objects.put_object(Bucket=config['bucket'],Key=entry['seed_key'],
                Body=packet,ContentType='application/x-tar')
            del packet,capture
            seed_deleted=False
            while True:
                current=directory(entry['trial'])/'controller-progress.json'
                if current.exists():
                    status=base.read(current)
                    control['progress']={'phase':status['phase'],'completed':len(status['jobs']),
                        'total':status['total'],'accounted_jobs':status.get('accounted_jobs',0),
                        'requested':len(status.get('requested',[])),
                        'received':len(status.get('received',[])),
                        'running_estimate':max(0,len(status.get('received',[]))-len(status['jobs']))}
                    if not seed_deleted and status['phase']!='seeded':
                        objects.delete_object(Bucket=config['bucket'],Key=entry['seed_key']);seed_deleted=True
                    publish()
                final=directory(entry['trial'])/'summary.json'
                if (directory(entry['trial'])/'controller-failed.json').exists():
                    raise RuntimeError('accounting watcher ended without a completed batch')
                if final.exists():
                    report=base.read(final)
                    destination=base.ROOT/'trials'/entry['trial'];destination.mkdir(parents=True,mode=0o700)
                    base.dump(destination/'summary.json',report)
                    profiles=[{'job_id':j['job_id'],'paper_id':j['paper_id'],**j['output_profile']}
                        for j in report['jobs']if j.get('valid')and j.get('output_profile')]
                    base.dump(destination/'output-profiles.json',{'profiles':profiles,'counts_are_not_accuracy_scores':True})
                    if not report['usable_for_concurrency_comparison']:
                        raise RuntimeError('benchmark infrastructure or expired key prevented a comparable batch')
                    control['completed'].append(entry['trial']);publish()
                    render()
                    break
                time.sleep(10)
            if not seed_deleted:objects.delete_object(Bucket=config['bucket'],Key=entry['seed_key'])
        except Exception as exc:
            control.update(phase='failed',error_type=type(exc).__name__);publish()
            return
    control.update(phase='finished',current=None);publish()
    render()


def prepare_resume(args):
    base.controller_setup();objects=storage();root=directory(args.trial)
    config=base.read(root/'sequence.json')
    control=base.read(root/'control.json')
    if control['phase']!='failed':raise ValueError('Explicit recovery expects a stopped failed sequence')
    def signed(key):
        return objects.generate_presigned_url('get_object',
            Params={'Bucket':config['bucket'],'Key':key},ExpiresIn=43200)
    for entry in config['entries']:entry['seed_url']=signed(entry['seed_key'])
    base.dump(root/'sequence.json',config)
    base.dump(root/'control.before-resume.json',control)
    control.update(phase='prepared',error_type=None)
    base.dump(root/'control.json',control)
    objects.put_object(Bucket=config['bucket'],Key=config['control_key'],
        Body=json.dumps(control).encode(),ContentType='application/json')
    print(json.dumps({worker:{'sequence':args.trial,'worker':worker,'control_url':signed(config['control_key']),
        'entries':[e for e in config['entries']if e['worker']==worker]}for worker in ['worker1','worker2']}))


def resume_matrix(args):
    incoming=json.loads(sys.stdin.buffer.read(100_001));root=directory(args.trial)
    existing=base.read(root/'matrix.json')
    project=lambda data:[(e['trial'],e['worker'],e['level'])for e in data['entries']]
    if (incoming['sequence']!=args.trial or incoming['worker']!=args.worker or
        project(incoming)!=project(existing)):
        raise ValueError('Recovery may not change the frozen matrix')
    active=subprocess.run(['systemctl','is-active',unit(args.trial,'worker-matrix')],
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=False)
    if active.returncode==0:raise ValueError('Matrix already active; do not start a second executor')
    base.dump(root/'matrix.before-resume.json',existing)
    base.dump(root/'matrix.json',incoming)
    spawn(args,'worker-matrix',base.TARGETS[args.worker][4])
    print(json.dumps({'resumed':True,'worker':args.worker,'completed_jobs_not_rerun':True}))


def resume_sequence(args):
    root=directory(args.trial)
    if base.read(root/'control.json')['phase']!='prepared':raise ValueError('Recovery not prepared')
    active=subprocess.run(['systemctl','is-active',unit(args.trial,'controller-sequence')],
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=False)
    if active.returncode==0:raise ValueError('Controller sequence already active')
    spawn(args,'controller-sequence',base.CONTROLLER_PYTHON)
    print(json.dumps({'resumed':True,'sequence':args.trial,'completed_batches_preserved':True}))


def sequence_state(args):
    root=directory(args.trial)
    path=root/'control.json'
    value={'control':base.read(path)if path.exists()else{'phase':'prepared'}}
    comparison=base.ROOT/'comparison-summary.json'
    if comparison.exists():value['comparison']=base.read(comparison)
    print(json.dumps(value))


def command(target,mode,*args):
    return shlex.join(['sudo',base.TARGETS[target][4],'-I',str(SELF),mode,*args])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['controller-seed','worker-seed','worker-launch',
        'worker-run-batch','controller-watch','state','prepare-sequence','enroll-matrix',
        'worker-matrix','start-sequence','controller-sequence','sequence-state',
        'prepare-resume','resume-matrix','resume-sequence'])
    parser.add_argument('--trial',required=True)
    parser.add_argument('--worker',choices=['worker1','worker2'],required=True)
    parser.add_argument('--level',choices=['low','high'],default='low')
    args=parser.parse_args();base.identity(args.trial,'')
    {'controller-seed':seed,'worker-seed':receive_seed,'worker-launch':launch_worker,
     'worker-run-batch':run_worker,'controller-watch':watch_controller,'state':state,
     'prepare-sequence':prepare_sequence,'enroll-matrix':enroll_matrix,
     'worker-matrix':worker_matrix,'start-sequence':start_sequence,
     'controller-sequence':controller_sequence,'sequence-state':sequence_state,
     'prepare-resume':prepare_resume,'resume-matrix':resume_matrix,'resume-sequence':resume_sequence}[args.mode](args)


if __name__=='__main__':main()
