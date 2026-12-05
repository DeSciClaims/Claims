import sys
from types import ModuleType, SimpleNamespace

from neurons import competition_service


def test_scientific_warmup_resolves_adapter_without_making_model_call(monkeypatch):
    calls = []
    module = ModuleType('litellm.utils')
    module.LlmProviders = SimpleNamespace(OPENROUTER='openrouter')
    module.ProviderConfigManager = SimpleNamespace(
        get_provider_chat_config=lambda **kwargs: calls.append(kwargs))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    competition_service._warm_scientific_transport()
    assert calls == [{'model': 'qwen/qwen3.8-flash', 'provider': 'openrouter'}]


def test_slow_scoring_does_not_block_intake_or_recurrence(monkeypatch,tmp_path):
    import json
    import threading
    import time
    module=ModuleType('competition.fake_overlap_factory')
    module.create_controller_inputs=lambda *_:None
    module.create_intake_inputs=lambda *_:None
    module.prepare_evaluation=lambda *_:{'status':'evaluation_ready'}
    monkeypatch.setitem(sys.modules,module.__name__,module)
    monkeypatch.setenv('CLAIMS_COMPETITION_CONTROLLER_TOKEN','private-token')
    monkeypatch.setattr(competition_service,'CompetitionBackend',lambda **_:object())
    ticks=[];intakes=[];release=threading.Event();started=threading.Event()
    scheduler=SimpleNamespace(tick=lambda:ticks.append(1) or None)
    monkeypatch.setattr('competition.pilot_recurrence_factory.create_round_scheduler',lambda *a,**kw:scheduler)
    monkeypatch.setattr(competition_service,'run_intake_cycle',lambda **kw:intakes.append(1) or [])
    def slow(**kw):
        started.set()
        assert release.wait(2)
        return []
    monkeypatch.setattr(competition_service,'run_controller_cycle',slow)
    original_sleep=time.sleep
    def sleep(_):
        assert started.wait(1)
        if len(intakes)>=3:
            release.set()
            raise KeyboardInterrupt
        original_sleep(.01)
    monkeypatch.setattr(competition_service.time,'sleep',sleep)
    profile=tmp_path/'recurrence.json';profile.write_text(json.dumps({'independent_intake':True}))
    assert competition_service.main(['--role','controller','--network','testnet',
        '--backend-url','https://backend.example','--factory-module',module.__name__,
        '--recurrence-config',str(profile)])==0
    assert len(intakes)==len(ticks)==3


def test_controller_stop_waits_for_evaluation_and_nested_sdk_work(monkeypatch, tmp_path):
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor

    module = ModuleType('competition.fake_drain_factory')
    module.create_controller_inputs = lambda *_: None
    module.create_intake_inputs = lambda *_: None
    module.prepare_evaluation = lambda *_: None
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv('CLAIMS_COMPETITION_CONTROLLER_TOKEN', 'private-token')
    monkeypatch.setattr(competition_service, 'CompetitionBackend', lambda **_: object())
    monkeypatch.setattr('competition.pilot_recurrence_factory.create_round_scheduler',
                        lambda *a, **kw: SimpleNamespace(tick=lambda: None))
    monkeypatch.setattr(competition_service, 'run_intake_cycle', lambda **kw: [])
    started = threading.Event()
    released = threading.Event()
    completed = threading.Event()

    def evaluate(**kwargs):
        started.set()
        assert released.wait(2)
        # LiteLLM dispatches work to an executor after evaluation has started.
        # main must still be alive when this submission happens.
        with ThreadPoolExecutor(max_workers=1) as sdk:
            assert sdk.submit(lambda: 'response').result() == 'response'
        completed.set()
        return []

    def interrupt(_):
        assert started.wait(1)
        threading.Timer(0.05, released.set).start()
        raise KeyboardInterrupt

    monkeypatch.setattr(competition_service, 'run_controller_cycle', evaluate)
    monkeypatch.setattr(competition_service.time, 'sleep', interrupt)
    profile = tmp_path/'recurrence.json'
    profile.write_text(json.dumps({'independent_intake': True}))
    try:
        assert competition_service.main(['--role', 'controller', '--network', 'testnet',
            '--backend-url', 'https://backend.example', '--factory-module', module.__name__,
            '--recurrence-config', str(profile)]) == 0
        assert completed.is_set()
    finally:
        released.set()


def test_controller_cli_runs_one_cycle_without_exposing_private_data(monkeypatch, capsys):
    module = ModuleType("competition.fake_service_factory")
    module.create_controller_inputs = lambda row, backend: SimpleNamespace(
        evaluation=SimpleNamespace(round_id=row["round_id"],
                                   configuration_sha256=row["configuration_sha256"]),
        paper_inputs=SimpleNamespace(backend=backend),
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private-token")

    class Backend:
        def __init__(self, **kwargs):
            assert kwargs["controller_token"] == "private-token"

        def list_pending_rounds(self, network):
            return [{"round_id": "week1", "network": network, "status": "open",
                     "configuration_sha256": "a" * 64}]

    monkeypatch.setattr(competition_service, "CompetitionBackend", Backend)
    monkeypatch.setattr("competition.service_loops.tick_round",
                        lambda *args, **kwargs: {"status": "waiting_for_deadline"})
    assert competition_service.main([
        "--role", "controller", "--network", "testnet",
        "--backend-url", "https://backend.example",
        "--factory-module", module.__name__, "--once",
    ]) == 0
    output = capsys.readouterr()
    assert '"status": "waiting_for_deadline"' in output.out
    assert "private-token" not in output.out + output.err


def test_worker_cli_requires_identity_and_trusted_factory(monkeypatch):
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private-token")
    assert competition_service.main([
        "--role", "worker", "--network", "testnet",
        "--backend-url", "https://backend.example",
        "--factory-module", "untrusted.miner", "--worker-id", "worker-a", "--once",
    ]) == 1


def test_handoff_cli_uses_separate_factory_entrypoint(monkeypatch, capsys):
    module = ModuleType("competition.fake_handoff_factory")
    module.create_handoff_service = lambda backend, url, network: SimpleNamespace(
        run_once=lambda: [{"round_id": "week1", "status": "activated"}],
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private-token")
    assert competition_service.main([
        "--role", "handoff", "--network", "testnet",
        "--backend-url", "https://backend.example",
        "--factory-module", module.__name__, "--once",
    ]) == 0
    assert '"status": "activated"' in capsys.readouterr().out


def test_production_cli_keeps_private_extraction_out_of_journal(monkeypatch, capsys):
    module = ModuleType("competition.fake_production_factory")
    module.create_production_worker = lambda backend, **kwargs: SimpleNamespace(
        run_once=lambda: {"status": "completed", "artifact": {
            "private_claim": "do not log this"}},
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private-token")
    assert competition_service.main([
        "--role", "production", "--network", "testnet",
        "--backend-url", "https://backend.example",
        "--factory-module", module.__name__,
        "--worker-id", "production-worker", "--once",
    ]) == 0
    output = capsys.readouterr()
    assert '"job_status": "completed"' in output.out
    assert "do not log this" not in output.out + output.err


def test_schedule_only_never_locks_or_evaluates_frozen_rounds(monkeypatch, tmp_path):
    import json
    module = ModuleType("competition.fake_schedule_only")
    module.create_controller_inputs = lambda *_: None
    module.create_intake_inputs = lambda *_: None
    module.prepare_evaluation = lambda *_: None
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private")
    monkeypatch.setattr(competition_service, "CompetitionBackend", lambda **_: object())
    scheduler = SimpleNamespace(tick=lambda: {"status": "recurrence_opened", "round_id": "future"})
    monkeypatch.setattr("competition.pilot_recurrence_factory.create_round_scheduler", lambda *a, **k: scheduler)
    def forbidden(**kwargs):
        raise AssertionError("scheduler must not evaluate or lock rounds")
    monkeypatch.setattr(competition_service, "run_controller_cycle", forbidden)
    monkeypatch.setattr(competition_service, "run_intake_cycle", forbidden)
    path = tmp_path / "recurrence.json"
    path.write_text(json.dumps({"independent_intake": True}))
    assert competition_service.main(["--role", "controller", "--network", "mainnet", "--backend-url", "https://backend.example",
        "--factory-module", module.__name__, "--recurrence-config", str(path), "--schedule-only", "--once"]) == 0


def test_production_cli_streams_each_batch_completion_without_private_artifacts(monkeypatch, capsys):
    module = ModuleType("competition.fake_parallel_production_factory")
    def available(*, on_completed):
        for status in ["completed", "package_failed"]:
            on_completed({"status": status, "artifact": {"secret": "private extraction"}})
            # The process must emit a completed paper immediately, even while
            # its next paper is still running; never print the returned artifact.
            output = capsys.readouterr().out
            assert output.count('"job_status"') == 1
            assert status in output and "private extraction" not in output
        return []
    module.create_production_worker = lambda *a, **kw: SimpleNamespace(run_available=available)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private-token")
    assert competition_service.main([
        "--role", "production", "--network", "testnet", "--backend-url", "https://backend.example",
        "--factory-module", module.__name__, "--worker-id", "production-worker", "--once",
    ]) == 0
    assert '"job_status"' not in capsys.readouterr().out  # No duplicate batch-end logging.


def test_production_check_never_starts_the_scheduling_loop(monkeypatch, capsys):
    module = ModuleType("competition.fake_production_check")
    def forbidden(**kwargs):
        raise AssertionError("readiness must not execute or enqueue papers")
    module.create_production_worker = lambda *a, **kw: SimpleNamespace(
        check_ready=lambda: {"status": "production_ready", "backlog_available": True},
        run_available=forbidden, run_once=forbidden)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN", "private-token")
    assert competition_service.main([
        "--role", "production", "--network", "mainnet", "--backend-url", "https://backend.example",
        "--factory-module", module.__name__, "--worker-id", "production-worker", "--check",
    ]) == 0
    assert '"status": "production_ready"' in capsys.readouterr().out
