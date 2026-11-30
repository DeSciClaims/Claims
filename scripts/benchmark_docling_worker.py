"""Measure offline Docling latency/throughput in existing unprivileged worker accounts.

Run on an idle Linux worker as root. This never changes admission limits or
competition configuration. Each parser keeps the worker's 4 GiB/128-task limits.
The same PDF and installed model weights are used in every fresh process.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import pwd
import resource
import statistics
import subprocess
import sys
import time
import uuid

# Use the reviewed staged control code, not an older installed helper.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def guest(pdf, output, threads=None):
    if threads is not None:
        import torch
        import cv2
        torch.set_num_threads(threads)
        torch.set_num_interop_threads(threads)
        cv2.setNumThreads(threads)
    from miner.scientific_result_v1.docling_source import parse_pdf
    started = time.monotonic()
    result = parse_pdf(pdf, output / 'parsed')
    import torch
    import cv2
    usage = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    from competition.worker_capacity import cgroup_cpu_millis
    report = {'cgroup_cpu_millis':cgroup_cpu_millis(), 'wall_seconds': time.monotonic() - started,
              'cpu_seconds': usage.ru_utime + usage.ru_stime + children.ru_utime + children.ru_stime,
              'peak_rss_mib': usage.ru_maxrss / 1024,
              'source_sha256': result['source_sha256'], 'tables': len(result['tables']),
              'parser': result['parser'], 'torch_threads': torch.get_num_threads(),
              'torch_interop_threads': torch.get_num_interop_threads(),
              'opencv_threads':cv2.getNumThreads(),
              'uid': os.getuid(), 'cpu_affinity_count': len(os.sched_getaffinity(0))}
    content = {'markdown': (output / 'parsed/source.md').read_text(),
               'tables': [(item['candidate_id'], (output / 'parsed' / item['csv_file']).read_text())
                          for item in result['tables']]}
    report['content_sha256'] = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    (output / 'metrics.json').write_text(json.dumps(report, indent=2) + '\n')


def active_package_jobs():
    units = json.loads(subprocess.check_output(
        ['systemctl', 'list-units', '--all', '--type=service', '--output=json'], text=True))
    return [u['unit'] for u in units if u['unit'].startswith('claims-job-')
            and u['active'] in {'active', 'activating'}]


def run_worker(args):
    if os.getuid() != 0:
        raise ValueError('Host coordinator needs root to create restricted transient units')
    config = json.loads(args.control_config.read_text())
    if getattr(args, 'cpu_per_job_millis', None) is not None:
        config = {**config, 'cpu_per_job_millis':args.cpu_per_job_millis,
                  'host_reserved_cpu_millis':args.host_reserved_cpu_millis}
        from competition.worker_capacity import admission_slots, memory_info
        effective, _ = admission_slots(config, *memory_info())
        if any(count > effective for count in args.concurrency):
            raise ValueError('Benchmark concurrency exceeds CPU-aware admission')
    if config['memory_per_job_bytes'] != 4294967296:
        raise ValueError('Benchmark expects the existing 4 GiB worker profile')
    if any(n < 1 or n > config['max_parallel_jobs'] for n in args.concurrency):
        raise ValueError('Concurrency must fit the unchanged worker admission ceiling')
    if active_package_jobs():
        raise RuntimeError('Worker has active package jobs; benchmark refused')
    if args.output.exists():
        raise ValueError('Use a new output directory; never overwrite a benchmark')
    args.output.mkdir(parents=True, mode=0o711)
    args.output.chmod(0o711)
    digest = hashlib.sha256(args.pdf.read_bytes()).hexdigest()
    if digest != args.expected_sha256:
        raise ValueError('Benchmark PDF differs from the declared source')
    run_id = uuid.uuid4().hex[:12]
    report = {'kind': 'claims_docling_worker_benchmark_v1', 'run_id': run_id,
              'cpu_count': os.cpu_count(), 'cpu_affinity_count': len(os.sched_getaffinity(0)),
              'source_sha256': digest, 'memory_per_job_bytes': config['memory_per_job_bytes'],
              'tasks_max': 128, 'configured_job_ceiling_unchanged': config['max_parallel_jobs'],
              'thread_profile': 'installed_defaults' if args.threads is None else {'inference_and_library_threads': args.threads,
                  'mechanism':'environment_only'if args.thread_env_only else'python_and_environment'},
              'scope': 'parser only; no package install or LLM calls',
              'cache_policy': 'fresh process per job; shared host filesystem cache is not flushed',
              'cpu_admission': {key:config[key]for key in ('cpu_per_job_millis','host_reserved_cpu_millis')if key in config},
              'jobs_per_wave':getattr(args,'jobs_per_wave',None),
              'waves': []}

    def run_job_in_slot(wave, slot, job_index):
        account = pwd.getpwnam('claims-miner-' + str(slot))
        output = args.output / (str(wave) + '-' + str(job_index))
        output.mkdir(mode=0o700); os.chown(output, account.pw_uid, account.pw_gid)
        unit = f'claims-parser-bench-{run_id}-{wave}-{job_index}'
        from competition.worker_capacity import cpu_properties
        command = ['systemd-run', '--quiet', '--wait', '--pipe', '--unit=' + unit,
            '--uid=' + account.pw_name, '--property=KillMode=control-group',
            '--property=RuntimeMaxSec=3600', '--property=MemoryMax=4294967296',
            '--property=MemorySwapMax=0', '--property=TasksMax=128', '--property=OOMPolicy=stop',
            *cpu_properties(config),
            '--property=NoNewPrivileges=yes', '--property=PrivateTmp=yes', '--property=PrivateIPC=yes',
            '--property=PrivateNetwork=yes', '--property=ProtectHome=yes',
            '--property=ProtectSystem=strict', '--property=ProtectProc=invisible',
            '--property=ProcSubset=pid', '--property=CapabilityBoundingSet=',
            '--property=RestrictSUIDSGID=yes',
            '--property=TemporaryFileSystem=/dev/shm:rw,nosuid,nodev,size=64M',
            '--property=ReadWritePaths=' + str(output),
            'env', '-i', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8', 'HOME=' + str(output),
            'HF_HUB_OFFLINE=1', 'TRANSFORMERS_OFFLINE=1', 'LITELLM_LOCAL_MODEL_COST_MAP=True',
            'DOCLING_ARTIFACTS_PATH=' + str(args.runtime / 'models'),
            'TIKTOKEN_CACHE_DIR=' + str(args.runtime / 'tokenizers'),
            *([] if args.threads is None else [f'{key}={args.threads}' for key in
                ('DOCLING_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS','OPENCV_FOR_THREADS_NUM')]),
            str(args.python), str(Path(__file__).resolve()), '--guest',
            '--pdf', str(args.pdf), '--output', str(output),
            *([] if args.threads is None or args.thread_env_only else ['--threads', str(args.threads)])]
        started = time.monotonic()
        with (output / 'driver.log').open('wb') as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        metrics = output / 'metrics.json'
        return {'slot': slot, 'job_index':job_index, 'exit_code': result.returncode,
                'host_wall_seconds': time.monotonic() - started,
                'metrics': json.loads(metrics.read_text()) if metrics.exists() else None}

    def run_job(wave, job_index):
        # Cooperate with the ordinary worker allocator. Its same-package rule
        # prevents a different miner package from sharing these accounts while
        # a diagnostic wave holds slots. No admission configuration changes.
        from competition.worker_control import execution_slot, _require_idle_miner
        package = hashlib.sha256(('parser-benchmark:' + run_id).encode()).hexdigest()
        with execution_slot(config, package) as slot:
            _require_idle_miner(pwd.getpwnam('claims-miner-' + str(slot)).pw_uid)
            return run_job_in_slot(wave, slot, job_index)

    for wave, count in enumerate(args.concurrency):
        if active_package_jobs():
            raise RuntimeError('Package work appeared; refusing another benchmark wave')
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=count) as pool:
            jobs = list(pool.map(lambda index: run_job(wave, index), range(getattr(args,'jobs_per_wave',None) or count)))
        elapsed = time.monotonic() - started
        passed = [job for job in jobs if job['exit_code'] == 0 and job['metrics'] is not None]
        latency = [job['host_wall_seconds'] for job in passed]
        summary = {'concurrency': count, 'jobs': jobs, 'completed': len(passed),
                   'failed': len(jobs) - len(passed), 'wave_seconds': elapsed,
                   'papers_per_minute': 60 * len(passed) / elapsed,
                   'median_job_seconds': statistics.median(latency) if latency else None,
                   'max_job_seconds': max(latency) if latency else None,
                   'total_cpu_seconds': sum(job['metrics']['cpu_seconds'] for job in passed)}
        report['waves'].append(summary)
        (args.output / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps({k: v for k, v in summary.items() if k != 'jobs'}), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--guest', action='store_true')
    parser.add_argument('--pdf', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--concurrency', nargs='+', type=int, default=[1, 10, 40])
    parser.add_argument('--jobs-per-wave',type=int,help='Fixed workload size; refill CPU-aware slots until all jobs finish')
    parser.add_argument('--cpu-per-job-millis',type=int,help='Ephemeral admission and hard CPU quota, never writes the worker policy')
    parser.add_argument('--host-reserved-cpu-millis',type=int,default=1000)
    parser.add_argument('--threads', type=int, help='Diagnostic-only bounded inference/library threads per process')
    parser.add_argument('--thread-env-only',action='store_true',help='Test inherited environment defaults without Python thread setters')
    parser.add_argument('--control-config', type=Path, default=Path('/etc/claims-worker/control.json'))
    parser.add_argument('--runtime', type=Path, default=Path('/opt/claims-worker-scientific-20261125'))
    parser.add_argument('--python', type=Path, default=Path('/opt/claims-worker/venv/bin/python'))
    args = parser.parse_args()
    if args.jobs_per_wave is not None and not 1 <= args.jobs_per_wave <= 64:
        parser.error('--jobs-per-wave must be between 1 and 64')
    if args.threads is not None and args.threads < 1:
        parser.error('--threads must be positive')
    if args.guest:
        guest(args.pdf, args.output, args.threads)
    else:
        if not args.expected_sha256:
            parser.error('--expected-sha256 is required')
        run_worker(args)


if __name__ == '__main__':
    main()
