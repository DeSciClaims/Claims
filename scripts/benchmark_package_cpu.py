"""Isolated, paid full-package CPU comparison; never writes competition APIs.

The controller owns storage and gateway credentials. Binary bundles/results are
piped between pinned SSH connections; the local supervisor records metadata only.
Worker overrides are private to the benchmark process and a guarded trial. The
installed helper, guest bootstrap, firewall, 4 GiB limit and live policy persist.
"""
from __future__ import annotations

import argparse
import ast
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import hashlib
import io
import json
import math
import os
from pathlib import Path
import queue
import shlex
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = Path('/var/lib/claims-package-cpu-benchmark-20261130')
PACKAGE_SHA = 'ceeddfde9d7afe6808d316ef066443acea729c98796eeb16323020a9202e0c23'
REMOTE_SCRIPT = ROOT / 'benchmark.py'
CODE = Path('/opt/claims-scientific-mainnet-9abb9e7-20261125/Claims')
CONTROLLER_PYTHON = '/opt/claims-scientific-mainnet-9abb9e7-20261125/venv/bin/python'
DEPLOY_KEY = Path.home() / '.ssh/claims_deploy_rsa'
WORKSPACE = Path('/Users/ogbanugot/Workspace/claims')
LOCAL_OUTPUT = WORKSPACE / 'outputs/claims-package-cpu-benchmark-20261130'
CONNECTIONS = queue.Queue()
for _ in range(4):
    for _bucket in range(10):
        CONNECTIONS.put(_bucket)
TARGETS = {
    'controller': (185, 20011, '100.77.161.59',
                   WORKSPACE/'infra/inventory/competition/mainnet/known_hosts', CONTROLLER_PYTHON),
    'worker2': (160, 20002, None,
                WORKSPACE/'outputs/claims-worker2-20261125/known_hosts', '/opt/claims-worker/venv/bin/python'),
    'worker1': (160, 20003, '100.116.1.69',
                WORKSPACE/'infra/inventory/competition/mainnet/known_hosts',
                '/opt/claims-worker-scientific-testnet-20261121/venv/bin/python'),
}


def dump(path, value):
    path = Path(path)
    temporary = path.with_suffix('.' + str(os.getpid()) + '.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2) + '\n')
    temporary.chmod(0o600)
    os.replace(temporary, path)


def read(path):
    return json.loads(Path(path).read_text())


def identity(trial, paper_id):
    if not trial or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_' for c in trial):
        raise ValueError('unsafe trial name')
    return hashlib.sha256((trial + ':' + paper_id).encode()).hexdigest()


def profile(config, *, worker, level, actual_cpu):
    """Reserve admission shares, but keep every child at the same 1-CPU max."""
    expected, low, high = (16000, 15, 40) if worker == 'worker2' else (4000, 3, 10)
    if worker not in {'worker1', 'worker2'} or level not in {'low', 'high'}:
        raise ValueError('unknown benchmark condition')
    if actual_cpu != expected or config['memory_per_job_bytes'] != 4 * 1024**3:
        raise ValueError('worker geometry changed; refuse incomparable trial')
    concurrency = low if level == 'low' else high
    share = (expected - 1000) // concurrency
    return {**config, 'cpu_per_job_millis': share,
            'host_reserved_cpu_millis': 1000, 'default_cpu_threads': 1,
            'max_parallel_jobs': concurrency}, {
                'worker': worker, 'level': level, 'concurrency': concurrency,
                'host_cpu_millis': expected, 'aggregate_cpu_millis': expected - 1000,
                'admission_share_millis': share, 'hard_cpu_millis_per_job': 1000,
                'memory_per_job_bytes': 4 * 1024**3, 'thread_defaults': 1}


def summarize(jobs, elapsed):
    valid = [j for j in jobs if j.get('valid') is True]
    times = sorted(j['worker_seconds'] for j in jobs if j.get('worker_seconds') is not None)
    return {'jobs': len(jobs), 'completed': sum(j.get('status') == 'completed' for j in jobs),
            'valid': len(valid), 'failed_or_invalid': len(jobs) - len(valid),
            'batch_seconds': elapsed, 'valid_outputs_per_hour': len(valid) * 3600 / elapsed,
            'median_job_seconds': statistics.median(times) if times else None,
            'p95_job_seconds': times[max(0, math.ceil(len(times) * .95) - 1)] if times else None,
            'max_job_seconds': max(times) if times else None,
            'recorded_cost_usd': sum(j.get('cost_usd') or 0 for j in jobs),
            'cost_measurements_missing': sum(j.get('cost_usd') is None for j in jobs),
            'failure_counts': {s: sum(j.get('status') == s for j in jobs)
                               for s in sorted({j.get('status', 'unknown') for j in jobs})}}


def controller_setup():
    from dotenv import dotenv_values
    sys.path.insert(0, str(CODE))
    for path in ['/etc/claims/competition-worker-mainnet-worker-1.env',
                 '/opt/claims-scientific-mainnet-99cec2b-20261125/runtime.env',
                 '/opt/claims-scientific-mainnet-9abb9e7-20261125/source-override.env',
                 '/opt/claims-scientific-mainnet-worker2-20261125/worker2.env']:
        for key, value in dotenv_values(path).items():
            if value is not None:
                os.environ[key] = value
    os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
    from competition.pilot_worker_factory import _bifrost_admin_client
    return _bifrost_admin_client()


def paper_for(manifest, paper_id):
    matches = [p for p in manifest['papers'] if p['paper_id'] == paper_id]
    if len(matches) != 1:
        raise ValueError('paper not in frozen benchmark workload')
    return matches[0]


def controller_bundle(args):
    gateway = controller_setup()
    from competition.worker_bundle import build_worker_bundle
    from competition.worker_contract import build_worker_contract
    from competition.ssh_worker import _tar_bytes
    manifest = read(ROOT/'manifest.json')
    paper = paper_for(manifest, args.paper)
    jid = identity(args.trial, args.paper)
    registry = ROOT/'registry'
    registry.mkdir(mode=0o700, exist_ok=True)
    path = registry/(jid+'.json')
    # Claim before key creation. A reconnect must not silently buy another run.
    with path.open('x') as stream:
        json.dump({'status': 'creating_key', 'job_id': jid, 'paper_id': args.paper,
                   'trial': args.trial}, stream)
    path.chmod(0o600)
    policy = manifest['worker_policy']
    package, pdf = Path(manifest['package_path']).read_bytes(), Path(paper['pdf_path']).read_bytes()
    job = {'job_id': jid, 'paper_id': args.paper, 'paper': paper['paper'],
           'package_sha256': manifest['package_sha256'], 'expected_pdf_sha256': paper['pdf_sha256'],
           'manifest': manifest['manifest']}
    contract = build_worker_contract(job, allowed_models=tuple(policy['allowed_models']),
        max_output_tokens=policy['max_inference_output_tokens'],
        paper_token_limit=policy['published_token_ceiling'],
        dollar_limit_usd=policy['dollar_limit_usd'], output_schema=policy['output_schema'])
    job['worker_contract'] = contract
    files = build_worker_bundle(job=job, package=package, pdf=pdf)
    if args.cached_inputs:
        files.pop(contract['package_filename'])
        files.pop('paper.pdf')
        files['benchmark-cache.json'] = json.dumps({
            'package_filename':contract['package_filename'],
            'package_sha256':manifest['package_sha256'],
            'pdf_sha256':paper['pdf_sha256']}).encode()
    key = gateway.create_paper_key(round_id=manifest['run_id']+'_'+args.trial,
        paper_id=args.paper, hotkey=manifest['hotkey'], allowed_models=contract['allowed_models'],
        token_limit=policy['published_token_ceiling'], dollar_limit=policy['dollar_limit_usd'],
        expires_at=datetime.now(UTC)+timedelta(hours=1))
    record = {'status': 'dispatched', 'job_id': jid, 'paper_id': args.paper, 'trial': args.trial,
              'key_id': key.key_id, 'expires_at': key.expires_at.isoformat(),
              'token_limit': key.token_limit, 'dollar_limit': key.dollar_limit,
              'request_sha256': hashlib.sha256(files['request.json']).hexdigest(),
              'created_at': datetime.now(UTC).isoformat()}
    try:
        dump(path, record)
        sys.stdout.buffer.write(_tar_bytes({**files, 'paper-key': key.value.encode()}))
        sys.stdout.buffer.flush()
    except BaseException:
        gateway.revoke(key)
        raise


def controller_finish(args):
    # Wait for the producer/worker pipeline before consulting its registry.
    # Key creation and the receiving SSH process start concurrently.
    raw = sys.stdin.buffer.read(1_280_000_001)
    reconcile=bool(getattr(args,'reconcile',False))
    gateway = controller_setup()
    from competition.bifrost import PaperKey
    jid = identity(args.trial, args.paper)
    registry = ROOT/'registry'/(jid+'.json')
    if not registry.exists():
        print(json.dumps({'job_id': jid, 'paper_id': args.paper, 'status': 'key_setup_failed', 'valid': False}))
        return
    record = read(registry)
    previous = record.get('summary')
    if previous and not reconcile:
        print(json.dumps(record['summary']))
        return
    if reconcile:
        if not previous or previous.get('key_revoked') is not True or not raw:
            raise ValueError('recovery needs a saved result and confirmed original key revocation')
        dump(ROOT/(jid+'.pre-result-recovery.json'),record)
    key = None
    if record.get('key_id') and not reconcile:
        key = PaperKey(record['key_id'], '', datetime.fromisoformat(record['expires_at']),
                       record['token_limit'], record['dollar_limit'])
    summary = {'job_id': jid, 'paper_id': args.paper, 'trial': args.trial,
               'status': 'transport_failed', 'valid': False}
    if reconcile:
        summary.update({k:previous[k]for k in ['cost_usd','tokens','over_cap','key_revoked']if k in previous})
        summary['recovered_from_saved_worker_result']=True
    private = ROOT/'results'
    private.mkdir(mode=0o700, exist_ok=True)
    try:
        if len(raw) > 1_280_000_000:
            raise ValueError('benchmark response exceeds normal result bounds')
        if raw:
            path = private/(jid+'.json')
            path.write_bytes(raw)
            path.chmod(0o600)
            result = json.loads(raw)
            if result.get('job_id') != jid:
                raise ValueError('worker response job identity differs')
            summary.update(status=result['status'], worker_seconds=result.get('benchmark', {}).get('seconds'),
                           telemetry=result.get('benchmark', {}),
                           result_sha256=hashlib.sha256(raw).hexdigest())
            if result['status'] == 'completed':
                codes=gate_output(result['artifact'],private,args.paper)
                summary['valid']=not codes
                summary['gate_error_codes']=codes
            # Export only phase labels/counts; worker log and scientific content remain private.
            log = base64.b64decode(result.get('log_base64', '')).decode(errors='replace')
            summary['log_phase_counts'] = {name: log.lower().count(name) for name in
                ['[install]', '[run]', '[validate]', 'timeout', 'docling', '429', '402']}
        if key:
            usage = gateway.check_budget(key)
            summary.update(cost_usd=usage.dollar_cost_usd, tokens=usage.tokens, over_cap=usage.over_cap)
            if usage.over_cap:
                summary.update(valid=False, status='cap_violation')
        elif summary.get('over_cap'):
            summary.update(valid=False,status='cap_violation')
    except Exception as exc:
        summary.update(valid=False, evaluation_error_type=type(exc).__name__)
    finally:
        if key:
            try:
                gateway.revoke(key)
                summary['key_revoked'] = True
            except Exception as exc:
                summary.update(key_revoked=False, revocation_error_type=type(exc).__name__)
    record.update(status='finished', summary=summary)
    dump(registry, record)
    print(json.dumps(summary))


def gate_output(artifact,private,paper):
    from validator.scientific_result_v1.package import materialize
    from validator.scientific_result_v1.source_tasks.packages import Package
    with tempfile.TemporaryDirectory(dir=private)as tmp:
        target=Path(tmp)/'package'
        materialize(artifact,target,paper_id=paper,max_bytes=210_000_000)
        gate=Package(target,'benchmark',filename='extraction.json',paper_id=paper).gate
        return sorted({e.code for e in gate.errors})


def controller_summaries(args):
    output=[]
    for p in (ROOT/'registry').glob('*.json'):
        r=read(p)
        if r.get('trial')==args.trial:
            output.append({'job_id':r['job_id'],'paper_id':r['paper_id'],
                           'registry_status':r.get('status'),'summary':r.get('summary')})
    print(json.dumps({'jobs':output}))


def output_profile(artifact):
    """Counts only; do not export scientific values, source text or CSV content."""
    if artifact.get('schema_version')=='claims_scientific_package_v2':
        document=json.loads(artifact['extraction_json'])
        size=len(artifact['extraction_json'].encode())
    else:
        document=artifact['extraction']
        size=len(json.dumps(document,ensure_ascii=False).encode())
    result_fields=sum(len(r.get('fields',[]))for r in document['results'])
    all_fields=result_fields+sum(len(r.get('fields',[]))for name in ['shared_context','cross_group_summaries']for r in document.get(name,[]))
    return {name:len(document[name])for name in
            ['results','result_groups','relationships','tables']}|{
                'result_fields':result_fields,'total_fields':all_fields,
                'extraction_json_bytes':size,
                'csv_bytes':sum(len(value.encode())for value in artifact['csv_files'].values())}


def controller_profiles(args):
    output=[]
    for path in (ROOT/'registry').glob('*.json'):
        record=read(path)
        summary=record.get('summary')or{}
        if record.get('trial')!=args.trial or summary.get('valid') is not True:continue
        body=(ROOT/'results'/(record['job_id']+'.json')).read_bytes()
        if hashlib.sha256(body).hexdigest()!=summary.get('result_sha256'):
            raise ValueError('saved output differs from completed result receipt')
        result=json.loads(body)
        if result['job_id']!=record['job_id'] or result['status']!='completed':
            raise ValueError('saved result identity differs')
        output.append({'job_id':record['job_id'],'paper_id':record['paper_id'],
                       **output_profile(result['artifact'])})
    print(json.dumps({'profiles':output,'counts_are_not_accuracy_scores':True}))


def controller_plan(args):
    manifest = read(ROOT/'manifest.json')
    print(json.dumps({k: manifest[k] for k in ['run_id', 'package_sha256', 'uid',
        'worker1_paper_ids', 'workers', 'trial_order']} | {
            'paper_ids': [p['paper_id'] for p in manifest['papers']],
            'papers': [{k: p[k] for k in ['paper_id','pdf_sha256','estimated_pages','source_tables']}
                       for p in manifest['papers']]}))


def controller_cache(args):
    sys.path.insert(0,str(CODE))
    from competition.ssh_worker import _tar_bytes
    manifest=read(ROOT/'manifest.json')
    papers=[p for p in manifest['papers'] if args.worker=='worker2' or
            p['paper_id'] in manifest['worker1_paper_ids']]
    files={manifest['manifest']['package_filename']:Path(manifest['package_path']).read_bytes()}
    files.update({p['pdf_sha256']+'.pdf':Path(p['pdf_path']).read_bytes() for p in papers})
    metadata={'worker':args.worker,'package_filename':manifest['manifest']['package_filename'],
              'package_sha256':manifest['package_sha256'],
              'papers':{p['paper_id']:p['pdf_sha256'] for p in papers},
              'files':{name:hashlib.sha256(body).hexdigest() for name,body in files.items()}}
    if metadata['files'][metadata['package_filename']]!=metadata['package_sha256']:
        raise ValueError('cached package hash differs')
    files['benchmark-cache-manifest.json']=json.dumps(metadata,sort_keys=True).encode()
    sys.stdout.buffer.write(_tar_bytes(files))


def controller_cache_urls(args):
    # Transfer read-only, one-hour object URLs, never account credentials. The
    # host downloads exactly the same sealed wheel and frozen PDF hashes.
    controller_setup()
    from competition.hippius import hippius_s3_client
    from competition.intake_lock import CompetitionBackend
    from competition.pdf_fetch import TrustedPdfFetcher
    client=hippius_s3_client(endpoint=os.environ['CLAIMS_HIPPIUS_ENDPOINT'],
        access_key_id=os.environ['CLAIMS_HIPPIUS_ACCESS_KEY_ID'],
        secret_access_key=os.environ['CLAIMS_HIPPIUS_SECRET_ACCESS_KEY'])
    backend=CompetitionBackend(base_url='https://api.claims111.ai',
        controller_token=os.environ['CLAIMS_COMPETITION_CONTROLLER_TOKEN'])
    manifest=read(ROOT/'manifest.json')
    papers=[p for p in manifest['papers'] if args.worker=='worker2' or
            p['paper_id'] in manifest['worker1_paper_ids']]
    uploads=[u for u in backend.list_submissions(manifest['source_round_id'])
             if u['package_sha256']==PACKAGE_SHA and u['hotkey']==manifest['hotkey']]
    if len(uploads)!=1:
        raise ValueError('frozen package upload not uniquely identified')
    upload=uploads[0]
    if (not upload['package_object_key'].startswith('sealed/') or
        upload['package_size_bytes']!=Path(manifest['package_path']).stat().st_size):
        raise ValueError('sealed object differs from frozen package')
    def signed(bucket,key):
        return client.generate_presigned_url('get_object',Params={'Bucket':bucket,'Key':key},ExpiresIn=3600)
    filename=manifest['manifest']['package_filename']
    url=signed(os.environ['CLAIMS_HIPPIUS_PACKAGE_BUCKET'],upload['package_object_key'])
    downloads={filename:{'url':url,'host':urllib.parse.urlsplit(url).hostname,
        'sha256':PACKAGE_SHA,'size':upload['package_size_bytes']}}
    fetcher=TrustedPdfFetcher(
        allowed_https_hosts=tuple(x for x in os.environ.get('CLAIMS_COMPETITION_PDF_HTTPS_HOSTS','').split(',')if x),
        allowed_s3_buckets=tuple(x for x in os.environ.get('CLAIMS_COMPETITION_PDF_S3_BUCKETS','').split(',')if x),
        s3_client=client,hippius_endpoint=os.environ['CLAIMS_HIPPIUS_ENDPOINT'])
    def locate(paper):
        source=backend.get_scientific_source(manifest['source_round_id'],paper['paper_id'])
        if source['source_sha256']!=paper['pdf_sha256']:
            raise ValueError('source hash differs from frozen benchmark input')
        location=fetcher._s3_location(source['source_url'])
        if location is None:
            fetcher._https_url(source['source_url'])
            url=source['source_url']
        else:
            url=signed(*location)
        return paper['pdf_sha256']+'.pdf',{'url':url,'host':urllib.parse.urlsplit(url).hostname,
            'sha256':paper['pdf_sha256'],'size':paper['byte_length']}
    with ThreadPoolExecutor(max_workers=8) as pool:
        downloads.update(pool.map(locate,papers))
    metadata={'worker':args.worker,'package_filename':filename,'package_sha256':PACKAGE_SHA,
              'papers':{p['paper_id']:p['pdf_sha256']for p in papers},
              'files':{name:item['sha256']for name,item in downloads.items()}}
    print(json.dumps({'metadata':metadata,'downloads':downloads}))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError('benchmark download redirect refused')


def download_verified(item,path,*,opener=None):
    url=urllib.parse.urlsplit(item['url'])
    if (url.scheme!='https' or url.hostname!=item['host'] or url.port not in {None,443}
        or url.username or url.password or url.fragment or not 0<item['size']<=100_000_000):
        raise ValueError('unsafe benchmark download')
    opener=opener or urllib.request.build_opener(NoRedirect())
    digest=hashlib.sha256();total=0
    with opener.open(item['url'],timeout=90) as response,path.open('xb') as target:
        if response.geturl()!=item['url']:
            raise ValueError('benchmark download origin changed')
        while chunk:=response.read(1024*1024):
            total+=len(chunk)
            if total>item['size']:
                raise ValueError('benchmark download exceeds frozen size')
            digest.update(chunk);target.write(chunk)
    path.chmod(0o600)
    if total!=item['size'] or digest.hexdigest()!=item['sha256']:
        raise ValueError('benchmark download differs from frozen bytes')


def worker_fetch_cache(args):
    raw=sys.stdin.buffer.read(200_001)
    if len(raw)>200_000:
        raise ValueError('download manifest exceeds bounds')
    document=json.loads(raw)
    metadata,downloads=document['metadata'],document['downloads']
    if (metadata['worker']!=args.worker or metadata['package_sha256']!=PACKAGE_SHA or
        set(downloads)!=set(metadata['files']) or len(downloads)>41):
        raise ValueError('download workload differs')
    expected={metadata['package_filename'],*(sha+'.pdf'for sha in metadata['papers'].values())}
    if set(downloads)!=expected:
        raise ValueError('unexpected download file')
    for name,item in downloads.items():
        if Path(name).name!=name or item['sha256']!=metadata['files'][name]:
            raise ValueError('download identity differs')
    if downloads[metadata['package_filename']]['sha256']!=PACKAGE_SHA:
        raise ValueError('download package differs')
    destination=cache_path(args.worker)
    if destination.exists():
        raise ValueError('cache exists; verify rather than overwrite')
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='cache-staging-')as temporary:
        stage=Path(temporary)/'verified';stage.mkdir(mode=0o700)
        with ThreadPoolExecutor(max_workers=4)as pool:
            pending=[pool.submit(download_verified,item,stage/name)for name,item in downloads.items()]
            for future in as_completed(pending):future.result()
        dump(stage/'benchmark-cache-manifest.json',metadata)
        os.rename(stage,destination)
    print(json.dumps({'cached':True,'files':len(downloads),
                     'bytes':sum(item['size']for item in downloads.values()),
                     'transport':'direct storage; scoped expiring GET URLs'}))


def cache_path(worker):
    if worker not in {'worker1','worker2'}:
        raise ValueError('unknown cache worker')
    return ROOT/('cache_'+worker)


def bounded_tar(stream, limit):
    body=stream.read(limit+1)
    if len(body)>limit:
        raise ValueError('benchmark transport exceeds bounds')
    files={}
    with tarfile.open(fileobj=io.BytesIO(body),mode='r:') as archive:
        members=archive.getmembers()
        if len(members)>50:
            raise ValueError('too many benchmark files')
        for member in members:
            if (not member.isfile() or Path(member.name).name!=member.name or
                member.name in files or member.size>limit or member.name in {'.','..'}):
                raise ValueError('unsafe benchmark transport member')
            files[member.name]=archive.extractfile(member).read()
    if sum(map(len,files.values()))>limit:
        raise ValueError('benchmark decoded transport exceeds bounds')
    return files


def worker_cache(args):
    files=bounded_tar(sys.stdin.buffer,400_000_000)
    metadata=json.loads(files.pop('benchmark-cache-manifest.json'))
    if (metadata['worker']!=args.worker or set(files)!=set(metadata['files']) or
        metadata['package_sha256']!=PACKAGE_SHA):
        raise ValueError('cache differs from approved package/workload')
    if any(hashlib.sha256(body).hexdigest()!=metadata['files'][name] for name,body in files.items()):
        raise ValueError('cache file hash differs')
    if metadata['files'][metadata['package_filename']]!=metadata['package_sha256']:
        raise ValueError('cached package differs')
    if set(files)!={metadata['package_filename'],*(digest+'.pdf' for digest in metadata['papers'].values())}:
        raise ValueError('unexpected cache member')
    for digest in metadata['papers'].values():
        if metadata['files'].get(digest+'.pdf')!=digest or not files[digest+'.pdf'].startswith(b'%PDF'):
            raise ValueError('cached PDF differs')
    destination=cache_path(args.worker)
    if destination.exists():
        raise ValueError('cache already exists; verify rather than overwrite')
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='cache-staging-') as temporary:
        stage=Path(temporary)/'verified'
        stage.mkdir(mode=0o700)
        for name,body in files.items():
            p=stage/name;p.write_bytes(body);p.chmod(0o600)
        dump(stage/'benchmark-cache-manifest.json',metadata)
        os.rename(stage,destination)
    print(json.dumps({'cached':True,'files':len(files),'bytes':sum(map(len,files.values()))}))


def worker_cache_status(args):
    directory=cache_path(args.worker)
    if not directory.exists():
        print(json.dumps({'cached':False}))
        return
    metadata=read(directory/'benchmark-cache-manifest.json')
    if any(hashlib.sha256((directory/name).read_bytes()).hexdigest()!=digest
           for name,digest in metadata['files'].items()):
        raise ValueError('cached benchmark input was modified')
    print(json.dumps({'cached':True,'files':len(metadata['files']),
                     'package_sha256':metadata['package_sha256']}))


def controller_logs(args):
    from urllib.parse import urlencode
    gateway = controller_setup()
    owned = {j['key_id']: j['job_id'] for path in (ROOT/'registry').glob('*.json')
             if (j := read(path)).get('trial') == args.trial and j.get('key_id')}
    rows = []
    seen = set()
    if not owned:
        print(json.dumps({'requests':[], 'no_owned_keys':True}))
        return
    # Server-side key-ID filtering reduces transport. Ownership is still verified
    # independently; never return another job's logs or prompt/response content.
    for offset in range(0, 10000, 100):
        query = urlencode({'limit':100, 'offset':offset,
                           'virtual_key_ids':','.join(sorted(owned))})
        page = gateway._request('GET','/api/logs?'+query).get('logs', [])
        for row in page:
            if row.get('virtual_key_id') in owned and row.get('id') not in seen:
                seen.add(row.get('id'))
                rows.append({k:row.get(k) for k in ['id','timestamp','model','provider',
                             'latency','status','cost','number_of_retries','token_usage']} |
                            {'job_id':owned[row['virtual_key_id']]})
        if len(page)<100:
            break
    dump(ROOT/(args.trial+'.gateway-metadata.json'), {'requests':rows})
    print(json.dumps({'requests':rows}))


def load_worker(worker):
    helper = Path('/usr/local/sbin/claims-worker-control' +
                  ('-scientific-mainnet' if worker == 'worker1' else ''))
    tree = ast.parse(helper.read_text())
    call = tree.body[-1].value
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or call.func.attr != 'main':
        raise ValueError('unexpected root helper; review before benchmarking')
    config_path = Path(ast.literal_eval(call.keywords[0].value.args[0]))
    tree.body.pop()
    namespace = {'__name__': 'benchmark_helper'}
    exec(compile(tree, str(helper), 'exec'), namespace)
    control = namespace['_claims_cpu_control']
    return control, control.load_config(config_path)


def trial_root(args):
    identity(args.trial, '')
    return ROOT/'trials'/args.trial


def worker_state(args):
    root=trial_root(args)
    results=[]
    for p in root.glob('*.result.json'):
        r=read(p)
        results.append({k:r.get(k)for k in ['job_id','status','detail','benchmark']})
    print(json.dumps({'state':read(root/'state.json'),'results':results}))


def worker_saved(args):
    path=trial_root(args)/(identity(args.trial,args.paper)+'.result.json')
    if path.stat().st_size>1_280_000_000:
        raise ValueError('saved result exceeds bounds')
    sys.stdout.buffer.write(path.read_bytes())


def active_jobs():
    result = subprocess.run(['systemctl', 'list-units', 'claims-job-*', '--all', '--output=json'],
                            capture_output=True, text=True, check=True)
    return [u['unit'] for u in json.loads(result.stdout) if u['active'] in {'active', 'activating'}]


def cgroup_stats(path):
    result = {}
    try:
        result['cpu'] = {k: int(v) for k, v in
                         (line.split() for line in (path/'cpu.stat').read_text().splitlines())}
        for name in ['memory.current', 'memory.peak']:
            result[name] = int((path/name).read_text())
        result['cpu.pressure'] = (path/'cpu.pressure').read_text().strip()
    except FileNotFoundError:
        pass
    return result


def guard(args):
    control, config = load_worker(args.worker)
    capacity = control.worker_capacity(config)
    cpu = capacity['cpu_capacity_millis']
    bench_config, metadata = profile(config, worker=args.worker, level=args.level, actual_cpu=cpu)
    if active_jobs() or capacity['slots'] != capacity['available_slots']:
        raise RuntimeError('worker must drain before CPU comparison')
    root = trial_root(args)
    root.mkdir(parents=True, mode=0o700, exist_ok=False)
    locks = root/'locks'
    locks.mkdir(mode=0o700)
    dump(root/'config.json', bench_config)
    slice_name = 'claims-cpubench-'+hashlib.sha256(args.trial.encode()).hexdigest()[:12]+'.slice'
    unit_path = Path('/run/systemd/system')/slice_name
    unit_path.write_text('[Unit]\nDescription=Isolated Claims CPU benchmark\n[Slice]\nCPUAccounting=yes\n'
                         'MemoryAccounting=yes\nCPUQuota='+str(metadata['aggregate_cpu_millis']/10)+'%\n')
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'start', slice_name], check=True)
    phantom = hashlib.sha256(('exclusive-benchmark:'+args.trial).encode()).hexdigest()
    started = time.monotonic()
    # The production lock excludes every real miner package during this trial.
    # Actual guests use private admission locks but retain global JOBS_DIR so an
    # orphan is visible to all normal helpers and remains quarantined.
    try:
        with control.execution_slot(config, phantom):
            if active_jobs():
                raise RuntimeError('package started before benchmark guard acquired')
            metadata.update(slice=slice_name, started_at=datetime.now(UTC).isoformat(),
                            guard_pid=os.getpid(), status='running')
            dump(root/'state.json', metadata)
            with (root/'host.jsonl').open('a') as output:
                while True:
                    cg = subprocess.check_output(['systemctl', 'show', slice_name, '-p', 'ControlGroup', '--value'], text=True).strip()
                    stats = {'seconds': time.monotonic()-started,
                             'slice': cgroup_stats(Path('/sys/fs/cgroup')/cg.lstrip('/')),
                             'host_mem_available_bytes': control.memory_info()[1],
                             'loadavg': os.getloadavg(), 'active_jobs': len(active_jobs())}
                    output.write(json.dumps(stats)+'\n')
                    output.flush()
                    stop = (root/'stop').exists() or time.monotonic()-started > 14400
                    if stop and not active_jobs():
                        with control._allocation_lock(locks):
                            _, _, active, _, _ = control._slot_state(bench_config, locks)
                        leftovers = list(control.JOBS_DIR.glob('slot-*/*'))
                        if not active and not leftovers:
                            metadata.update(status='finished', seconds=time.monotonic()-started,
                                            final_telemetry=stats)
                            dump(root/'state.json', metadata)
                            break
                    time.sleep(2)
    finally:
        # Never stop arbitrary package units; RuntimeMaxSec bounds orphaned jobs.
        subprocess.run(['systemctl', 'stop', slice_name], check=True)
        unit_path.unlink(missing_ok=True)
        subprocess.run(['systemctl', 'daemon-reload'], check=True)


@contextmanager
def benchmark_commands(control, slice_name, metrics):
    original = control.subprocess.run
    original_cpu = control.cpu_properties

    def invoke(command, *args, **kwargs):
        if command and command[0] == 'systemd-run':
            if not any(s.startswith('--unit=claims-job-') for s in command):
                raise ValueError('unexpected unit in isolated worker')
            metrics['unit'] = next(s.split('=', 1)[1] for s in command if s.startswith('--unit='))
            command = [command[0], '--slice='+slice_name, '--property=CPUAccounting=yes',
                       '--property=MemoryAccounting=yes', *command[1:]]
        return original(command, *args, **kwargs)

    control.cpu_properties = lambda _: ['--property=CPUQuota=100%']
    control.subprocess.run = invoke
    try:
        yield
    finally:
        control.cpu_properties = original_cpu
        control.subprocess.run = original


@contextmanager
def queued_slot(control,config,package,*,lock_dir,staging_bytes,metrics,wait_seconds=90):
    # Busy admission is queueing, not another execution attempt. Only enter the
    # guest once, after a reservation is obtained; never retry a package/LLM.
    began=time.monotonic()
    while True:
        manager=control.execution_slot(config,package,lock_dir=lock_dir,staging_bytes=staging_bytes)
        try:
            slot=manager.__enter__()
            break
        except RuntimeError as exc:
            if 'worker is already processing a job' not in str(exc):raise
            metrics['admission_wait_observations']=metrics.get('admission_wait_observations',0)+1
            if time.monotonic()-began>=wait_seconds:raise
            time.sleep(.05)
    metrics['admission_wait_seconds']=time.monotonic()-began
    try:
        yield slot
    finally:
        manager.__exit__(*sys.exc_info())


def worker_run(args):
    control, _ = load_worker(args.worker)
    root = trial_root(args)
    state = read(root/'state.json')
    if state['status'] != 'running' or (root/'stop').exists():
        raise RuntimeError('benchmark guard is not accepting jobs')
    os.kill(state['guard_pid'], 0)
    phantom = hashlib.sha256(('exclusive-benchmark:'+args.trial).encode()).hexdigest()
    with control._allocation_lock(control.LOCK_DIR):
        _, active = control._inspect_slots(64, control.LOCK_DIR, cpu_budgets=True)
    if not any(item['package'] == phantom for item in active):
        raise RuntimeError('exclusive benchmark guard is no longer held')
    config = read(root/'config.json')
    if getattr(args,'cached_inputs',False):
        files=bounded_tar(sys.stdin.buffer,1_000_000)
        header=json.loads(files.pop('benchmark-cache.json'))
        directory=cache_path(args.worker)
        metadata=read(directory/'benchmark-cache-manifest.json')
        if (header['package_sha256']!=metadata['package_sha256'] or
            header['package_filename']!=metadata['package_filename'] or
            header['pdf_sha256']!=metadata['papers'].get(args.paper)):
            raise ValueError('cached job source differs from frozen workload')
        for name,target in [(header['package_filename'],header['package_filename']),
                            (header['pdf_sha256']+'.pdf','paper.pdf')]:
            body=(directory/name).read_bytes()
            if hashlib.sha256(body).hexdigest()!=metadata['files'][name]:
                raise ValueError('cached input hash differs')
            files[target]=body
        from competition.ssh_worker import _tar_bytes
        bundle=control._read_bundle(io.BytesIO(_tar_bytes(files)))
    else:
        bundle = control._read_bundle(sys.stdin.buffer)
    if (root/'stop').exists():
        raise RuntimeError('benchmark stopped during input staging')
    jid, files = bundle
    if jid != identity(args.trial, args.paper):
        raise ValueError('benchmark bundle identity differs')
    receipt = json.loads(files['input.json'])
    if receipt['package_sha256'] != PACKAGE_SHA:
        raise ValueError('wrong frozen benchmark package')
    request = json.loads(files['request.json'])
    if request['paper']['paper_id'] != args.paper:
        raise ValueError('benchmark paper differs')
    result_path = root/(jid+'.result.json')
    if result_path.exists():
        sys.stdout.buffer.write(result_path.read_bytes())
        return
    # Durable launch witness: reconnects must retrieve an existing result, not
    # execute a second paid job while the first is still running or uncertain.
    with (root/(jid+'.started')).open('x') as witness:
        witness.write(datetime.now(UTC).isoformat())
    started = time.monotonic()
    metrics = {'hard_cpu_millis_per_job': 1000,
               'admission_share_millis': config['cpu_per_job_millis']}
    try:
        with queued_slot(control,config,receipt['package_sha256'],lock_dir=root/'locks',
                         staging_bytes=sum(map(len,files.values())),metrics=metrics) as slot:
            metrics['slot'] = slot
            with benchmark_commands(control, state['slice'], metrics):
                result = control._run_once_locked(io.BytesIO(), config, slot=slot, bundle=bundle)
    except Exception as exc:
        result = {'job_id': jid, 'status': 'benchmark_worker_failed', 'artifact': None,
                  'detail': type(exc).__name__}
        if str(exc).startswith(('worker is already processing','worker has','worker control','worker active','Worker active')):
            result['detail']=str(exc)[:500]
    metrics['seconds'] = time.monotonic()-started
    result['benchmark'] = metrics
    dump(result_path, result)
    sys.stdout.buffer.write(result_path.read_bytes())


def ssh(target, command, connection=None):
    host, port, alias, known, _ = TARGETS[target]
    address = '185.209.179.245' if host == 185 else '160.202.128.219'
    argv = ['ssh', '-T', '-i', str(DEPLOY_KEY), '-p', str(port), '-oBatchMode=yes',
            '-oStrictHostKeyChecking=yes', '-oConnectTimeout=20', '-oServerAliveInterval=15',
            '-oServerAliveCountMax=4', '-oIdentitiesOnly=yes', '-oLogLevel=ERROR',
            '-oUserKnownHostsFile='+str(known)]
    if alias:
        argv += ['-oHostKeyAlias='+alias]
    if connection is not None:
        directory = Path('/private/tmp')/('claims-cpu-ssh-'+str(os.getuid()))
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
            raise ValueError('SSH control sockets require a private directory')
        argv += ['-oControlMaster=auto', '-oControlPersist=3600',
                 '-oControlPath='+str(directory/(target+'_'+str(connection)+'.sock'))]
    return [*argv, 'ubuntu@'+address, command]


def remote_command(target, mode, *arguments):
    command=shlex.join([TARGETS[target][4], '-I', str(REMOTE_SCRIPT), mode, *arguments])
    if mode in {'controller-bundle','controller-finish','worker-run'}:
        trial=arguments[arguments.index('--trial')+1]
        paper=arguments[arguments.index('--paper')+1]
        jid=identity(trial,paper)
        directory=ROOT/'diagnostics'
        log=directory/(jid+'.'+mode+'.stderr')
        # Limit the restrictive umask to log creation. The trusted worker
        # intentionally creates root-owned, guest-readable input directories.
        return shlex.join(['sudo','sh','-c','mkdir -p '+shlex.quote(str(directory))+
                           '; chmod 700 '+shlex.quote(str(directory))+
                           '; (umask 077; : >'+shlex.quote(str(log))+')'+
                           '; exec '+command+' 2>'+shlex.quote(str(log))])
    return shlex.join(['sudo', TARGETS[target][4], '-I', str(REMOTE_SCRIPT), mode, *arguments])


def remote_json(target, mode, *arguments):
    result = subprocess.run(ssh(target, remote_command(target, mode, *arguments)),
                            capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError('remote '+mode+' failed: '+result.stderr.decode()[-1200:])
    return json.loads(result.stdout)


def execute_pipeline(worker, trial, paper):
    bucket = CONNECTIONS.get()
    try:
        return execute_connected_pipeline(worker, trial, paper, bucket)
    finally:
        CONNECTIONS.put(bucket)


def execute_connected_pipeline(worker, trial, paper, bucket):
    flags = ['--trial', trial, '--paper', paper, '--cached-inputs']
    make = subprocess.Popen(ssh('controller', remote_command('controller', 'controller-bundle', *flags), bucket),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    run = subprocess.Popen(ssh(worker, remote_command(worker, 'worker-run', '--worker', worker, *flags), bucket),
                           stdin=make.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    make.stdout.close()
    finish = subprocess.Popen(ssh('controller', remote_command('controller', 'controller-finish', *flags), bucket),
                              stdin=run.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    run.stdout.close()
    try:
        output, _ = finish.communicate(timeout=2800)
        returncodes = [make.wait(timeout=90), run.wait(timeout=90), finish.returncode]
        if finish.returncode:
            return {'job_id':identity(trial,paper),'paper_id':paper,'status':'benchmark_transport_error',
                    'valid':False,'needs_reconciliation':True,'transport_returncodes':returncodes}
        summary = json.loads(output)
        summary['transport_returncodes'] = returncodes
        return summary
    finally:
        for process in [make, run, finish]:
            if process.poll() is None:
                process.terminate()


def trial(args):
    manifest = read(LOCAL_OUTPUT/'plan.json')
    ids = manifest['paper_ids'] if args.worker == 'worker2' else manifest['worker1_paper_ids']
    if args.smoke:
        ids = [ids[len(ids)//2]]
    name = args.trial
    directory = LOCAL_OUTPUT/'trials'/name
    directory.mkdir(parents=True, exist_ok=False)
    dump(directory/'progress.json',{'status':'preparing_inputs','worker':args.worker,
                                  'level':args.level,'total':len(ids),'completed':0})
    # Reuse authenticated transports. Forty simultaneous passwordless SSH
    # handshakes would test sshd's MaxStartups rather than package CPU contention.
    # At most four jobs share a master: <=8 controller / 4 worker channels.
    for target in ['controller', args.worker]:
        for connection in range(10):
            subprocess.run(ssh(target, 'true', connection), check=True, timeout=40,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cached=remote_json(args.worker,'worker-cache-status','--worker',args.worker,'--trial',name)
    if not cached['cached']:
        # Stage fixed bytes once, before the timed section and before creating
        # any paid inference keys. Repeated wheel uploads would measure the
        # supervisor's network path rather than host CPU admission.
        make=subprocess.Popen(ssh('controller',remote_command('controller','controller-cache-urls',
            '--worker',args.worker,'--trial',name),0),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        receive=subprocess.Popen(ssh(args.worker,remote_command(args.worker,'worker-fetch-cache',
            '--worker',args.worker,'--trial',name),0),stdin=make.stdout,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        make.stdout.close()
        body,_=receive.communicate(timeout=1800)
        if make.wait(timeout=30) or receive.returncode or not json.loads(body)['cached']:
            raise RuntimeError('input pre-staging failed; no paid jobs dispatched')
    flags = ['--worker', args.worker, '--trial', name, '--level', args.level]
    metadata = remote_json(args.worker, 'worker-start', *flags)
    started = time.monotonic()
    jobs = []
    dump(directory/'progress.json', {**metadata, 'total': len(ids), 'completed': 0})
    try:
        with ThreadPoolExecutor(max_workers=metadata['concurrency']) as pool:
            pending = {pool.submit(execute_pipeline, args.worker, name, paper): paper for paper in ids}
            for future in as_completed(pending):
                try:
                    result=future.result()
                except Exception as exc:
                    paper=pending[future]
                    result={'job_id':identity(name,paper),'paper_id':paper,'status':'benchmark_transport_error',
                            'valid':False,'needs_reconciliation':True,'transport_error_type':type(exc).__name__}
                jobs.append(result)
                dump(directory/(result['job_id']+'.json'), result)
                progress = {**metadata, **summarize(jobs, time.monotonic()-started),
                            'total': len(ids), 'remaining': len(ids)-len(jobs),
                            'last_paper': result['paper_id'], 'status': 'running'}
                dump(directory/'progress.json', progress)
                print(json.dumps(progress), flush=True)
                if result.get('key_revoked') is False:
                    raise RuntimeError('key revocation failed; stop diagnostic dispatch')
    finally:
        final = remote_json(args.worker, 'worker-stop', '--worker', args.worker, '--trial', name)
    jobs=reconcile_jobs(args.worker,name)
    report = {**metadata, **summarize(jobs, time.monotonic()-started),
              'total': len(ids), 'status': 'finished', 'smoke': args.smoke,
              'worker_final': final, 'jobs': jobs,
              'usable_for_concurrency_comparison':not any(j['status'].startswith(('benchmark_','transport_'))for j in jobs)}
    dump(directory/'summary.json', report)
    dump(directory/'progress.json', {k: v for k, v in report.items() if k != 'jobs'})
    try:
        dump(directory/'gateway-metadata.json', remote_json('controller','controller-logs','--trial',name))
    except Exception as exc:
        dump(directory/'gateway-metadata.json', {'unavailable':True,'error_type':type(exc).__name__})
    print(json.dumps({k: v for k, v in report.items() if k != 'jobs'}), flush=True)


def reconcile_jobs(worker,trial):
    saved=remote_json(worker,'worker-state','--worker',worker,'--trial',trial)
    registry=remote_json('controller','controller-summaries','--trial',trial)['jobs']
    by_id={r['job_id']:r for r in registry}
    for result in saved['results']:
        record=by_id.get(result['job_id'])
        if (not record or (record.get('summary')or{}).get('status')==result['status']):continue
        # Read already durable bytes. This invokes no guest and creates no key.
        flags=['--trial',trial,'--paper',record['paper_id']]
        fetch=subprocess.Popen(ssh(worker,remote_command(worker,'worker-saved','--worker',worker,*flags)),
                               stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        recovery_flags=['--reconcile']if (record.get('summary')or{}).get('key_revoked')is True else[]
        receive=subprocess.Popen(ssh('controller',remote_command('controller','controller-finish',*flags,*recovery_flags)),
                                 stdin=fetch.stdout,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        fetch.stdout.close()
        raw,_=receive.communicate(timeout=180)
        if fetch.wait(timeout=20) or receive.returncode:
            raise RuntimeError('saved result recovery failed; original bytes preserved')
        record['summary']=json.loads(raw)
    jobs=[]
    manifest=read(LOCAL_OUTPUT/'plan.json')
    expected=manifest['paper_ids']if worker=='worker2'else manifest['worker1_paper_ids']
    for paper in expected:
        jid=identity(trial,paper)
        record=by_id.get(jid,{})
        summary=record.get('summary')or {'job_id':jid,'paper_id':paper,
                                       'status':'benchmark_setup_error','valid':False}
        jobs.append(summary)
    return jobs


def reconcile_trial(args):
    directory=LOCAL_OUTPUT/'trials'/args.trial
    saved=remote_json(args.worker,'worker-state','--worker',args.worker,'--trial',args.trial)
    if saved['state']['status']!='finished':
        raise ValueError('reconcile only after the worker has drained')
    jobs=reconcile_jobs(args.worker,args.trial)
    report={**saved['state'],**summarize(jobs,saved['state']['seconds']),
            'total':len(jobs),'jobs':jobs,'status':'finished','worker_final':saved['state'],
            'reconciled_from_saved_results':True,
            'usable_for_concurrency_comparison':not any(j['status'].startswith(('benchmark_','transport_'))for j in jobs)}
    previous=directory/'progress.json'
    if previous.exists():dump(directory/'progress.before-reconciliation.json',read(previous))
    dump(directory/'summary.json',report)
    dump(directory/'progress.json',{k:v for k,v in report.items()if k!='jobs'})
    print(json.dumps({k:v for k,v in report.items()if k not in {'jobs','worker_final'}}))


def worker_start(args):
    if trial_root(args).exists():
        raise ValueError('trial exists; inspect or resume it instead of starting over')
    unit = 'claims-cpubench-guard-'+hashlib.sha256(args.trial.encode()).hexdigest()[:12]
    command = [TARGETS[args.worker][4], '-I', str(REMOTE_SCRIPT), 'worker-guard',
               '--worker', args.worker, '--trial', args.trial, '--level', args.level]
    subprocess.run(['systemd-run', '--quiet', '--collect', '--unit='+unit,
                    '--property=RuntimeMaxSec=15000', *command], check=True)
    deadline = time.monotonic()+30
    while time.monotonic() < deadline:
        path = trial_root(args)/'state.json'
        if path.exists():
            print(json.dumps(read(path)))
            return
        time.sleep(.2)
    raise RuntimeError('benchmark guard did not start; inspect its journal')


def worker_stop(args):
    root = trial_root(args)
    (root/'stop').touch(mode=0o600)
    deadline = time.monotonic()+60
    while time.monotonic() < deadline:
        state = read(root/'state.json')
        if state['status'] == 'finished':
            print(json.dumps(state))
            return
        time.sleep(.5)
    raise RuntimeError('benchmark still draining; guard remains held')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['controller-bundle', 'controller-finish', 'controller-plan', 'controller-logs','controller-summaries','controller-profiles',
        'controller-cache','controller-cache-urls','worker-cache','worker-fetch-cache','worker-cache-status','worker-run',
        'worker-guard', 'worker-start', 'worker-stop','worker-state','worker-saved','reconcile-trial','trial'])
    parser.add_argument('--worker', choices=['worker1', 'worker2'])
    parser.add_argument('--trial', required=True)
    parser.add_argument('--paper')
    parser.add_argument('--level', choices=['low', 'high'], default='low')
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--cached-inputs',action='store_true')
    parser.add_argument('--reconcile',action='store_true')
    args = parser.parse_args()
    identity(args.trial, '')
    functions = {'controller-bundle': controller_bundle, 'controller-finish': controller_finish,
                 'controller-plan': controller_plan, 'controller-logs': controller_logs,
                 'controller-summaries':controller_summaries,
                 'controller-profiles':controller_profiles,
                 'controller-cache':controller_cache,'worker-cache':worker_cache,
                 'controller-cache-urls':controller_cache_urls,'worker-fetch-cache':worker_fetch_cache,
                 'worker-cache-status':worker_cache_status,
                 'worker-run': worker_run, 'worker-guard': guard, 'worker-start': worker_start,
                 'worker-stop': worker_stop,'worker-state':worker_state,'worker-saved':worker_saved,
                 'reconcile-trial':reconcile_trial,'trial': trial}
    functions[args.mode](args)


if __name__ == '__main__':
    main()
