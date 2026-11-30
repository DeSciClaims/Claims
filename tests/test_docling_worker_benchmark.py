import json
from types import SimpleNamespace

import pytest

from scripts import benchmark_docling_worker as benchmark


def options(tmp_path):
    config = tmp_path / 'control.json'
    config.write_text(json.dumps({'memory_per_job_bytes': 4294967296, 'max_parallel_jobs': 40}))
    return SimpleNamespace(control_config=config, concurrency=[1, 10, 40], output=tmp_path / 'results')


def test_parser_benchmark_refuses_active_mining_without_creating_jobs(tmp_path, monkeypatch):
    args = options(tmp_path)
    before = args.control_config.read_bytes()
    monkeypatch.setattr(benchmark.os, 'getuid', lambda: 0)
    monkeypatch.setattr(benchmark, 'active_package_jobs', lambda: ['claims-job-active.service'])
    monkeypatch.setattr(benchmark.subprocess, 'run', lambda *a, **kw: pytest.fail('Do not create jobs'))
    with pytest.raises(RuntimeError, match='active package jobs'):
        benchmark.run_worker(args)
    assert args.control_config.read_bytes() == before and not args.output.exists()


def test_parser_benchmark_never_raises_configured_admission_ceiling(tmp_path, monkeypatch):
    args = options(tmp_path); args.concurrency = [41]
    before = args.control_config.read_bytes()
    monkeypatch.setattr(benchmark.os, 'getuid', lambda: 0)
    monkeypatch.setattr(benchmark, 'active_package_jobs', lambda: pytest.fail('Reject before launching anything'))
    with pytest.raises(ValueError, match='unchanged worker admission ceiling'):
        benchmark.run_worker(args)
    assert args.control_config.read_bytes() == before and not args.output.exists()
