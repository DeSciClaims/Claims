import json
from types import SimpleNamespace

import pytest

from validator.scientific_result_v1.source_tasks import operations as module
from validator.scientific_result_v1.source_tasks.operations import Hold, provider_retry_after
from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
from tests.source_tasks.test_docling_frame import fixture


class APIError(Exception):
    status_code = 500


def budget_error():
    return APIError('litellm.APIError: OpenrouterException - ' + json.dumps({'error': {
        'code': 402, 'message': 'In-flight budget exhausted',
        'metadata': {'reason': 'in_flight_budget_exhausted',
                     'headers': {'Retry-After': '120'}}}}))


def test_embedded_openrouter_cooldown_survives_sdk_status_wrapper():
    assert provider_retry_after(budget_error()) == 120


def test_http_headers_and_http_date():
    error = APIError('busy')
    error.response = SimpleNamespace(headers={'retry-after': '7'}, status_code=429)
    assert provider_retry_after(error) == 7
    error.response.headers = {'Retry-After': 'Thu, 01 Jan 1970 00:02:00 GMT'}
    assert provider_retry_after(error, now=100) == 20


@pytest.mark.parametrize('value', ['nan', 'inf', '-1', '0', 'nonsense', None])
def test_invalid_cooldowns_are_ignored(value):
    error = APIError('busy')
    error.headers = {'Retry-After': value}
    assert provider_retry_after(error) == 0


def test_model_validation_text_cannot_set_transport_cooldown():
    assert provider_retry_after(ValueError(str(budget_error()))) == 0
    assert provider_retry_after(RuntimeError(str(budget_error()))) == 0


def clock(monkeypatch):
    now = [1000.0]
    sleeps = []
    monkeypatch.setattr(module.time, 'time', lambda: now[0])
    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay
    monkeypatch.setattr(module.time, 'sleep', sleep)
    return now, sleeps


def test_retry_waits_outside_shared_gate_and_keeps_both_attempts(tmp_path, monkeypatch):
    store, _, ops = fixture(tmp_path, monkeypatch)
    now, sleeps = clock(monkeypatch)
    ops.deadline = 2000
    depth = [0]
    class Gate:
        def __enter__(self):depth[0] += 1
        def __exit__(self, *_):depth[0] -= 1
    ops.gate = Gate()
    calls = []
    def generate(**kwargs):
        assert depth[0] == 1
        calls.append(now[0])
        if len(calls) == 1:raise budget_error()
        return {'items': [{'tile_id': 'one', 'eligible': True, 'reason': 'Reported result'}]}
    original_sleep = module.time.sleep
    def unlocked_sleep(delay):
        assert depth[0] == 0
        original_sleep(delay)
    monkeypatch.setattr(module.time, 'sleep', unlocked_sleep)
    ops.runtimes['SOURCE_READER'].generate = generate
    result = ops.request('SOURCE_READER', 'source_eligibility', {'tiles': [{'tile_id': 'one'}]}, EligibilityResponse)
    assert result.items[0].eligible
    assert calls == [1000, 1120] and sleeps == [120]
    assert len(ops.run_refs) == 2
    from validator.scientific_result_v1.source_tasks.contracts import JudgeRunReceipt
    receipts = [store.load(ref, JudgeRunReceipt) for ref in ops.run_refs]
    assert [r.attempt for r in receipts] == [1, 2]
    assert receipts[0].error.code == 'PROVIDER_ERROR' and receipts[1].error is None


def test_no_retry_policy_does_not_sleep_or_add_attempt(tmp_path, monkeypatch):
    _, _, ops = fixture(tmp_path, monkeypatch)
    _, sleeps = clock(monkeypatch)
    ops.deadline = 2000
    ops.max_provider_attempts = 1
    calls = []
    def fail(**kwargs):calls.append(True);raise budget_error()
    ops.runtimes['SOURCE_READER'].generate = fail
    with pytest.raises(Hold):
        ops.request('SOURCE_READER', 'source_eligibility', {'tiles': [{'tile_id': 'one'}]}, EligibilityResponse)
    assert calls == [True] and sleeps == []


def test_provider_wait_never_extends_paper_deadline(tmp_path, monkeypatch):
    _, _, ops = fixture(tmp_path, monkeypatch)
    now, sleeps = clock(monkeypatch)
    ops.deadline = 1030
    calls = []
    def fail(**kwargs):calls.append(now[0]);raise budget_error()
    ops.runtimes['SOURCE_READER'].generate = fail
    with pytest.raises(Hold):
        ops.request('SOURCE_READER', 'source_eligibility', {'tiles': [{'tile_id': 'one'}]}, EligibilityResponse)
    assert calls == [1000] and sleeps == [30] and now[0] == ops.deadline
