"""A judge's omission claim after an early-stopped search: finish the search once, then judge again."""
from types import SimpleNamespace

import pytest

from tests.source_tasks.test_budgeted_validation import optimized
from tests.source_tasks.test_scan_chunks import Runtime, match_everything, setup, small_limit
from tests.source_tasks.test_source_scoring import generated, packet_case  # noqa: F401
from validator.scientific_result_v1.source_tasks import judging
from validator.scientific_result_v1.source_tasks.budgeted_batches import retryable_case
from validator.scientific_result_v1.source_tasks.budgeted_validation import (
    CHUNKED_PROFILE, PRODUCTION_PROFILE, PRODUCTION_V2_PROFILE, PROFILE, match)
from validator.scientific_result_v1.source_tasks.contracts import JudgeResponse
from validator.scientific_result_v1.source_tasks.errors import hold_record, operation_failure
from validator.scientific_result_v1.source_tasks.operations import Hold
from validator.scientific_result_v1.source_tasks.packages import Package
from validator.scientific_result_v1.source_tasks.packets import Index
from validator.scientific_result_v1.source_tasks.scan_chunks import plan

SETTING = 'scan_chunk_omission_completion'


def test_only_the_chunked_profiles_carry_the_setting():
    assert CHUNKED_PROFILE[SETTING] == PRODUCTION_V2_PROFILE[SETTING] == 'complete_remaining_chunks_v1'
    assert SETTING not in PROFILE and SETTING not in PRODUCTION_PROFILE


def test_complete_search_scans_every_chunk_and_reuses_the_first_request(generated, tmp_path, monkeypatch):
    index, store, task = setup(generated, tmp_path, monkeypatch)
    early = Runtime(store, small_limit(index), match_everything)
    stopped = match(index, task, early, {'anchors': []}, 'PRIMARY')
    assert len(early.seen) == 1 and not stopped.coverage.exhaustive_fallback_completed
    full = Runtime(store, small_limit(index), match_everything)
    result = match(index, task, full, {'anchors': []}, 'PRIMARY', full_search=True)
    assert len(full.seen) == len(plan(index, small_limit(index))) > 1
    assert result.coverage.exhaustive_fallback_completed and result.coverage.inspected_components == len(index.components)
    assert 'no omission is certified' not in result.explanation
    # The best-ranked chunk is asked exactly as before, so a cached answer serves it again.
    assert early.seen[0] in full.seen


def judged(index, task, packet, missing):
    return JudgeResponse(task_id=task.task_id, packet_id=packet.packet_id, outcome='ASSESSED',
        checks=[dict(dimension=d, status='FAIL' if d == 'REQUIRED_INFORMATION' else 'PASS', evidence_anchor_ids=['a'],
            counterexamples=[dict(code='MISSING_REQUIRED_INFORMATION', rule_ids=['V09'], evidence_anchor_ids=['a'],
                description='The matched record lacks the reported value.', output_refs=[],
                missing_requirement_id=missing)] if d == 'REQUIRED_INFORMATION' else [])
            for d in sorted(judging.SCIENCE)],
        evidence_requests=[], target_issue=None, unresolved_reason=None, technical_error=None)


def stopped_early(packet):
    coverage = packet.match.coverage.model_copy(update={'exhaustive_fallback_completed': False})
    return packet.model_copy(update={'match': packet.match.model_copy(update={'coverage': coverage})})


def run(index, task, packet, answer, profile):
    calls = []
    def request(role, operation, data, response_type, *, validate, **kwargs):
        calls.append(role); validate(answer); return answer
    ops = SimpleNamespace(used=[], budgeted_profile=dict(profile), request=request,
                          tokenizers={r: lambda value: len(value) // 4 for r in ['PRIMARY', 'SECONDARY', 'ARBITER']})
    evidence = {'anchors': [dict(anchor_id='a', document_uid='doc', source_sha256='1' * 64,
        locator=dict(kind='text', start=0, stop=11), exact_text='Source text', rendering=None)]}
    verdict = judging.assess(ops, task=task, packet=packet, evidence=evidence, source_lookup={'complete_for_scope': True},
                             secret=b'x' * 32, scope=('p', 'r', 's', 'paper'), resolve=index.resolve)
    return verdict, calls


def case(generated, tmp_path, monkeypatch):
    path, _, _ = generated; index = Index(Package(path, 'a')); store, _, _ = optimized(tmp_path, monkeypatch)
    task, packet = packet_case(index, store, refs=[index.objects[0].original_ref])
    return index, task, packet


def test_a_real_omission_after_an_early_stop_holds_for_the_completed_search(generated, tmp_path, monkeypatch):
    index, task, packet = case(generated, tmp_path, monkeypatch)
    packet = stopped_early(packet)
    verdict, calls = run(index, task, packet, judged(index, task, packet, 'target'), CHUNKED_PROFILE)
    assert verdict.state == 'HOLD' and calls == ['PRIMARY']  # no identical re-ask of the same claim
    reason, = verdict.hold_reasons
    assert reason.category == 'EVALUATOR' and reason.code == 'LOOKUP_UNRESOLVED'
    assert judging.INCOMPLETE_OMISSION in reason.message


def test_without_the_setting_the_omission_is_rejected_as_before(generated, tmp_path, monkeypatch):
    index, task, packet = case(generated, tmp_path, monkeypatch)
    packet = stopped_early(packet)
    with pytest.raises(ValueError, match='Omission requires complete lookup'):
        run(index, task, packet, judged(index, task, packet, 'target'), PROFILE)


def test_an_invented_requirement_stays_an_invalid_answer(generated, tmp_path, monkeypatch):
    index, task, packet = case(generated, tmp_path, monkeypatch)
    packet = stopped_early(packet)
    with pytest.raises(ValueError, match='Omission requires complete lookup and actual requirement'):
        run(index, task, packet, judged(index, task, packet, 'not-a-requirement'), CHUNKED_PROFILE)


def test_after_the_complete_search_the_omission_is_a_scientific_failure(generated, tmp_path, monkeypatch):
    index, task, packet = case(generated, tmp_path, monkeypatch)
    monkeypatch.setattr(judging, 'validate_judgment', lambda *args: None)  # witnesses are covered elsewhere
    assert packet.match.coverage.exhaustive_fallback_completed
    verdict, calls = run(index, task, packet, judged(index, task, packet, 'target'), CHUNKED_PROFILE)
    assert verdict.state == 'FAIL' and calls[:2] == ['PRIMARY', 'SECONDARY']


def test_the_hold_is_registered_not_retried_and_keeps_its_marker():
    hold = Hold('EVALUATOR', judging.INCOMPLETE_OMISSION, code='LOOKUP_UNRESOLVED')
    assert not retryable_case(hold)
    record = operation_failure(hold, operation='budgeted_structured_batch', response_received=True,
                               retryable=False, message='Hold: ' + str(hold))
    assert record.code == 'LOOKUP_UNRESOLVED' and judging.INCOMPLETE_OMISSION in record.message
    assert hold_record(hold, 'VERIFICATION').code == 'LOOKUP_UNRESOLVED'


def verdict(state, *messages):
    return SimpleNamespace(state=state, hold_reasons=[SimpleNamespace(message=m) for m in messages])


@pytest.mark.parametrize('message', [
    judging.INCOMPLETE_OMISSION,
    # A resumed round reads the retained case failure back with this prefix.
    'Retained budgeted case failure; owner disabled retries; cause: Hold: ' + judging.INCOMPLETE_OMISSION])
def test_the_completed_search_runs_once_for_a_held_content_case(message):
    ops = SimpleNamespace(budgeted_profile=dict(CHUNKED_PROFILE))
    task = SimpleNamespace(task_kind='CONTENT')
    early = SimpleNamespace(coverage=SimpleNamespace(exhaustive_fallback_completed=False))
    full = SimpleNamespace(coverage=SimpleNamespace(exhaustive_fallback_completed=True))
    held = [(None, None, verdict('PASS')), (None, None, verdict('HOLD', message))]
    assert judging.needs_complete_search(ops, task, early, held)
    assert not judging.needs_complete_search(ops, task, full, held)  # never a second completion
    assert not judging.needs_complete_search(ops, SimpleNamespace(task_kind='OUTPUT_AUDIT'), early, held)
    assert not judging.needs_complete_search(SimpleNamespace(budgeted_profile=dict(PROFILE)), task, early, held)
    assert not judging.needs_complete_search(ops, task, early, [(None, None, verdict('HOLD', 'Provider timeout'))])


def coverage(complete):
    return SimpleNamespace(coverage=SimpleNamespace(exhaustive_fallback_completed=complete))


class Flow:
    """Stands in for the evaluator's own match → packet → judge step."""
    def __init__(self, search_result=None, search_error=None, later=None):
        self.searches = 0; self.judged = []; self.result = search_result; self.error = search_error
        self.later = later if later is not None else [(None, None, verdict('FAIL'))]

    def search(self):
        self.searches += 1
        if self.error: raise self.error
        return self.result

    def judge(self, match):
        self.judged.append(match); return match, ['shard'], ['prepared'], self.later


def first(match, *verdicts):
    return match, ['shard'], ['prepared'], list(verdicts)


def test_evaluator_completes_the_search_once_and_judges_from_it():
    from validator.scientific_result_v1.source_tasks.evaluator import complete_once
    ops = SimpleNamespace(budgeted_profile=dict(CHUNKED_PROFILE)); task = SimpleNamespace(task_kind='CONTENT')
    full = coverage(True); flow = Flow(full)
    held = first(coverage(False), (None, None, verdict('HOLD', judging.INCOMPLETE_OMISSION)))
    result = complete_once(ops, task, held, flow.judge, flow.search)
    assert flow.searches == 1 and flow.judged == [full] and result[0] is full and result[3][0][2].state == 'FAIL'


@pytest.mark.parametrize('flow', [Flow(search_error=Hold('EVALUATOR', 'A chunk was not resolved')), Flow(coverage(False))])
def test_if_the_completed_search_cannot_finish_the_original_verdicts_stand(flow):
    from validator.scientific_result_v1.source_tasks.evaluator import complete_once
    ops = SimpleNamespace(budgeted_profile=dict(CHUNKED_PROFILE)); task = SimpleNamespace(task_kind='CONTENT')
    held = first(coverage(False), (None, None, verdict('HOLD', judging.INCOMPLETE_OMISSION)))
    assert complete_once(ops, task, held, flow.judge, flow.search) is held and flow.searches == 1 and not flow.judged


def test_no_extra_search_without_an_incomplete_omission_hold():
    from validator.scientific_result_v1.source_tasks.evaluator import complete_once
    ops = SimpleNamespace(budgeted_profile=dict(CHUNKED_PROFILE)); task = SimpleNamespace(task_kind='CONTENT')
    for result in (first(coverage(False), (None, None, verdict('PASS'))),
                   first(coverage(False), (None, None, verdict('HOLD', 'Provider timeout'))),
                   (coverage(False), [], [], None)):  # non-budgeted judging
        flow = Flow(coverage(True))
        assert complete_once(ops, task, result, flow.judge, flow.search) is result and flow.searches == 0
