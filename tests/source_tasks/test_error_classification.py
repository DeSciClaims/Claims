import json
import sqlite3

import pytest

from validator.scientific_result_v1.runtime import TruncatedStageError
from validator.scientific_result_v1.source_tasks.errors import operation_failure, validate_error, hold_record
from validator.scientific_result_v1.source_tasks.operations import Hold


@pytest.mark.parametrize('error,received,category,code', [
    (json.JSONDecodeError('Invalid JSON', 'bad', 0), True, 'MODEL', 'RESPONSE_INVALID'),
    (ValueError('Missing required dimension'), True, 'MODEL', 'RESPONSE_INVALID'),
    (TruncatedStageError('length'), True, 'MODEL', 'RESPONSE_TRUNCATED'),
    (TimeoutError('Request timed out'), False, 'MODEL', 'PROVIDER_TIMEOUT'),
    (sqlite3.OperationalError('database is locked'), False, 'EVALUATOR', 'PERSISTENCE_FAILED'),
    (OSError('Disk full'), True, 'EVALUATOR', 'PERSISTENCE_FAILED'),
    (RuntimeError('HTTP 400'), False, 'MODEL', 'PROVIDER_ERROR'),
    (Hold('EVALUATOR', 'Deadline expired in queue'), False, 'EVALUATOR', 'DEADLINE_EXCEEDED'),
])
def test_failed_operation_records_actual_layer(error, received, category, code):
    record = operation_failure(error, operation='source_card_consolidate',
        response_received=received, retryable=False, message='safe diagnostic')
    assert (record.category, record.code, record.stage) == (category, code, 'TASK_BUILD')
    assert record.message == 'safe diagnostic' and not record.retryable
    validate_error(record)


def test_wrong_packet_binding_is_not_an_inferred_size_failure():
    wrong = hold_record(Hold('EVALUATOR', 'Wrong packet binding'), 'VERIFICATION')
    limit = hold_record(Hold('EVALUATOR', 'Full request too large', code='PACKET_LIMIT'), 'VERIFICATION')
    assert wrong.code == 'LOOKUP_UNRESOLVED' and limit.code == 'PACKET_LIMIT'
    with pytest.raises(ValueError, match='Unregistered'):
        Hold('EVALUATOR', 'bad', code='invented')


def test_paid_invalid_json_has_response_evidence_and_retains_cost(tmp_path, monkeypatch):
    import time
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    from validator.scientific_result_v1.source_tasks.contracts import JudgeRunReceipt
    store, _, ops = fixture(tmp_path, monkeypatch)
    runtime = ops.runtimes['SOURCE_READER']
    def invalid(**kwargs):
        output = kwargs['output_dir']
        output.mkdir(parents=True, exist_ok=True)
        (output / 'paid.response.txt').write_text('not JSON')
        runtime.usage = [{'stage': kwargs['stage'], 'call_id': 'paid', 'event': 'request_complete',
                          'provider': 'test', 'usage': {'cost': .01, 'prompt_tokens': 20, 'completion_tokens': 2}}]
        raise json.JSONDecodeError('Expected object', 'not JSON', 0)
    runtime.generate = invalid
    ops.deadline = time.time() + 60
    with pytest.raises(Hold):
        ops.request('SOURCE_READER', 'source_eligibility', {'tiles': [{'tile_id': 'one'}]}, EligibilityResponse)
    receipt = store.load(ops.run_refs[-1], JudgeRunReceipt)
    usage = json.loads(store.get_blob(store.head('provider-usage:' + receipt.run_id)))
    assert receipt.error.code == 'RESPONSE_INVALID' and receipt.raw_response is not None
    assert receipt.error.stage == 'SOURCE_PREPARATION'
    assert usage['usage']['cost'] == .01 and usage['billing_available']
    assert usage['failure']['exception_type'] == 'JSONDecodeError'
    assert usage['failure']['response_received'] is True


@pytest.mark.parametrize('error,code',[(TimeoutError('provider waited too long'),'PROVIDER_TIMEOUT'),
                                    (TruncatedStageError('length'),'RESPONSE_TRUNCATED')])
def test_original_cause_survives_hold_and_no_retry_resume(tmp_path,monkeypatch,error,code):
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    from validator.scientific_result_v1.source_tasks.failure_tolerance import failure
    _,_,ops=fixture(tmp_path,monkeypatch);calls=[]
    ops.max_provider_attempts=1
    ops.diagnostic_runtime_controls={'kind':'claims_local_diagnostic_runtime_controls_v1',
        'shared_max_llm_requests':500,'max_provider_attempts':1}
    def broken(**kwargs):calls.append(True);raise error
    ops.runtimes['SOURCE_READER'].generate=broken
    for _ in range(2):
        with pytest.raises(Hold)as held:
            ops.request('SOURCE_READER','source_eligibility',{'tiles':[{'tile_id':'one'}]},EligibilityResponse)
        record=failure(ops,held.value,'VERIFICATION')
        assert record.category=='MODEL'and record.code==code and str(error)in record.message
    assert len(calls)==1
