import importlib
import pytest

from tests.source_tasks.test_budgeted_replay import frozen, generated, held, marker  # noqa: F401
from validator.scientific_result_v1.source_tasks.contracts import AssertionPacket, JudgeRunReceipt, SampleManifest, TaskCard
from validator.scientific_result_v1.source_tasks.sharding import MARKER, retained_child_cards
from validator.scientific_result_v1.source_tasks.store import canonical, sha


@pytest.fixture
def missing_child(frozen):
    store, original = frozen
    cards = {c.task_id: c for c in (store.load(r, TaskCard) for r in original.task_cards)}
    parent = next(c for c in cards.values() if c.task_kind == 'OUTPUT_AUDIT')
    parent_case = next(c for c in (store.load(r, AssertionPacket) for r in original.assertion_packets) if c.task_id == parent.task_id)
    child = parent.model_copy(update={'task_id': parent.task_id+MARKER+sha(parent.output_alias.encode())[:16]+'-0',
        'source_scope_note': parent.source_scope_note+' Controller audit shard owns only the original packet assertions.'})
    case = parent_case.model_copy(update={'task_id': child.task_id, 'task_card_sha256': sha(canonical(child)),
        'match': parent_case.match.model_copy(update={'task_id': child.task_id})})
    request = {'role': 'PRIMARY', 'operation': 'primary_verify', 'policy_sha256': original.binding.policy_sha256,
               'payload': {'task': child.model_dump(mode='json')}}
    run = store.load(original.judge_runs[0], JudgeRunReceipt).model_copy(update={
        'run_id': 'interrupted-child-request', 'role': 'PRIMARY', 'request': store.put(request),
        'raw_response': None, 'parsed_response': None, 'error': marker()})
    receipt = held(original).model_copy(update={'assertion_packets': [*original.assertion_packets, store.put(case)],
                                               'judge_runs': [*original.judge_runs, store.put(run)]})
    return store, receipt, cards, child, case, request, run


def test_saved_partial_receipt_recovers_exact_task_without_rewriting_bytes(missing_child):
    store, receipt, _, child, _, _, _ = missing_child
    module = importlib.import_module('validator.scientific_result_v1.source_tasks.replay')
    ref = store.put(receipt)
    before = store.read(ref)
    assert module.replay(store, ref) == receipt
    assert store.read(ref) == before
    assert child.task_id not in {store.load(r, TaskCard).task_id for r in receipt.task_cards}


@pytest.mark.parametrize('batch', [False, True])
def test_exact_task_is_recovered_even_from_a_failed_or_batched_request(missing_child, batch):
    store, receipt, cards, child, case, request, run = missing_child
    if batch:
        request = {**request, 'operation': 'budgeted_structured_batch',
                   'payload': {'original_operation': 'secondary', 'cases': [{'case_id': 'saved-case', 'payload': request['payload']}]}}
        run = run.model_copy(update={'request': store.put(request)})
        receipt = receipt.model_copy(update={'judge_runs': [store.put(run)]})
    assert retained_child_cards(store, receipt, cards, [case]) == {child.task_id: child}


@pytest.mark.parametrize('change', ['missing_request', 'wrong_fingerprint', 'wrong_policy', 'wrong_owner', 'missing_parent', 'foreign_bucket', 'conflicting_hash',
                                   'changed_source_scope', 'changed_binding', 'changed_bucket', 'changed_role', 'unrelated_request'])
def test_recovery_never_invents_or_relaxes_missing_task_definitions(missing_child, change):
    store, receipt, cards, child, case, request, run = missing_child
    cases = [case]
    if change == 'missing_request':
        receipt = receipt.model_copy(update={'judge_runs': []})
    elif change == 'wrong_fingerprint':
        cases = [case.model_copy(update={'task_card_sha256': '0'*64})]
    elif change == 'wrong_policy':
        request = {**request, 'policy_sha256': '0'*64}
        receipt = receipt.model_copy(update={'judge_runs': [store.put(run.model_copy(update={'request': store.put(request)}))]})
    elif change == 'wrong_owner':
        cases = [case.model_copy(update={'output_alias': 'foreign-output'})]
    elif change == 'missing_parent':
        cards = {}
    elif change == 'foreign_bucket':
        manifest = store.load(receipt.sampling_manifest, SampleManifest)
        manifest = manifest.model_copy(update={'output_buckets': [b.model_copy(update={'assertion_refs': []}) for b in manifest.output_buckets]})
        receipt = receipt.model_copy(update={'sampling_manifest': store.put(manifest)})
    elif change == 'conflicting_hash':
        cases.append(case.model_copy(update={'task_card_sha256': '0'*64}))
    else:
        if change == 'changed_source_scope':child=child.model_copy(update={'source_scope_note':'Unrelated source scope'})
        elif change == 'changed_binding':child=child.model_copy(update={'binding':child.binding.model_copy(update={'paper_id':'other-paper'})})
        elif change == 'changed_bucket':child=child.model_copy(update={'source_bucket_id':'other-bucket'})
        elif change == 'changed_role':request={**request,'role':'SECONDARY'}
        else:request={**request,'operation':'source_match'}
        request={**request,'payload':{'task':child.model_dump(mode='json')}}
        receipt=receipt.model_copy(update={'judge_runs':[store.put(run.model_copy(update={'request':store.put(request)}))]})
        cases=[case.model_copy(update={'task_card_sha256':sha(canonical(child))})]
    with pytest.raises(ValueError):
        retained_child_cards(store, receipt, cards, cases)


def test_generator_keeps_shard_cards_when_preparation_fails(generated, tmp_path, monkeypatch):
    from tests.source_tasks.test_source_scoring import test_full_p005_pool_freezes_exact_scores_and_replays_without_provider as example
    from validator.scientific_result_v1.source_tasks import sharding, evidence_batching
    from validator.scientific_result_v1.source_tasks.operations import Hold
    module = importlib.import_module('validator.scientific_result_v1.source_tasks.replay')
    partition, prepare, replay = sharding.partition, evidence_batching.prepare, module.replay
    saved = []

    def forced(index, task, packet, **kwargs):
        if task.task_kind == 'OUTPUT_AUDIT':
            kwargs.update(force_audit_groups=True, unbounded_files=True)
        return partition(index, task, packet, **kwargs)

    def interrupted(ops, frame, shards):
        if any(task.task_kind == 'OUTPUT_AUDIT' and MARKER in task.task_id for task, _ in shards):
            ops.packet_refs.append(ops.store.put(shards[0][1]))
            saved.append(shards[0][0].task_id)
            raise Hold('MODEL', 'Injected interruption after a shard packet was retained')
        return prepare(ops, frame, shards)

    def checked(store, ref, **kwargs):
        receipt = replay(store, ref, **kwargs)
        ids = {store.load(r, TaskCard).task_id for r in receipt.task_cards}
        assert set(saved) <= ids
        return receipt

    monkeypatch.setattr(sharding, 'partition', forced)
    monkeypatch.setattr(evidence_batching, 'prepare', interrupted)
    monkeypatch.setattr(module, 'replay', checked)
    example(generated, tmp_path, 'interrupted_audit', None, parallel=True, monkeypatch=monkeypatch)
    assert saved
