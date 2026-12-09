"""Trusted one-paper child; no miner package execution or stage advancement."""
from contextlib import redirect_stdout
from dataclasses import replace
import json
import os
import signal
import sys
import time

from .scientific_processes import KIND, validate_request


def score_request(request):
    validate_request(request)
    from .intake_lock import CompetitionBackend
    from .scientific_factory import create_scientific_policy
    from .paper_score_controller import score_ready_paper
    from .execution_policy import execution_policy
    from .judge_usage import JudgeUsageCapture
    from neurons.memory_monitor import ValidatorMemorySampler

    token = os.environ.get('CLAIMS_COMPETITION_CONTROLLER_TOKEN')
    if not token:
        raise ValueError('Scientific process requires the existing controller environment')
    backend = CompetitionBackend(base_url=request['backend_url'], controller_token=token)
    row = backend.get_round(request['round_id'])
    if (row['configuration_sha256'] != request['configuration_sha256']
            or row.get('rules_revision', 1) != request['rules_revision']
            or row['status'] not in {'screening', 'final'}
            or row['rules_public']['configuration'].get('scientific_scoring', {}).get('protocol_id')
                != 'claims-source-task-v1'):
        raise ValueError('Scientific process round changed before dispatch')
    configuration = row['rules_public']['configuration']
    policy = create_scientific_policy(row, backend, configuration)
    ledger = backend.list_stages(request['round_id'])
    if not ledger or ledger[-1]['stage'] != request['stage']:
        raise ValueError('Scientific process stage is no longer active')
    stage = ledger[-1].get('source_stage') if request['stage'] == 'rerun' else request['stage']
    native = policy.evaluate_for_stage(stage)
    capture = JudgeUsageCapture()
    limits = execution_policy(row)

    def evaluate(**kwargs):
        sampler = ValidatorMemorySampler()
        sampler.start()
        try:
            with capture.collect(kwargs['paper_id']) as events:
                result = native(**kwargs, decision_max_workers=limits.decision_max_workers)
        finally:
            sampler.stop()
        return replace(result, judge_usage_events=tuple(events), resources=sampler.summary())

    evaluate.validation_protocol = 'claims-source-task-v1'
    return score_ready_paper(request['round_id'], request['stage'], request['paper_id'],
        backend=backend, bronze_artifact={'validation_protocol':'claims-source-task-v1',
                                       'paper_id':request['paper_id']},
        evaluate=evaluate, expected_configuration_sha256=request['configuration_sha256'],
        expected_rules_revision=request['rules_revision'])


def defer_service_stop():
    # The parent gracefully drains the scoring cycle. A service-stop signal
    # must not interrupt a child midway through saving a paid judgment.
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: None)


def main():
    defer_service_stop()
    try:
        raw = sys.stdin.buffer.readline(65_537)
        if len(raw) > 65_536:
            raise ValueError('Oversized paper-process request')
        request = validate_request(json.loads(raw))
        started=time.monotonic()
        with redirect_stdout(sys.stderr):
            # Each fresh interpreter initializes its own SDK and asyncio loop.
            # Startup is outside individual provider-call deadlines.
            from neurons.competition_service import _warm_scientific_transport
            _warm_scientific_transport()
            ready=time.monotonic()
            result = score_request(request)
        sys.stdout.write(json.dumps(dict(kind=KIND, request_id=request['request_id'],
            pid=os.getpid(), result=result, timings={
                'sdk_initialization_seconds':ready-started,
                'scoring_seconds':time.monotonic()-ready}))+'\n')
        sys.stdout.flush()
        return 0
    except Exception:
        import traceback
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
