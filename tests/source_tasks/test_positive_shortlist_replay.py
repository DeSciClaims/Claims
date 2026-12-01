"""Positive retrieval has original witnesses; absence still needs a full search."""
from types import SimpleNamespace as N
import json,copy,pytest
from validator.scientific_result_v1.source_tasks.replay import validate_search_manifests


def fixture():
    available=['/results/0','/results/1'];blobs={'all':json.dumps(available).encode(),'seen':b'["/results/0"]'}
    match=N(state='MATCHED',output_alias='mine',matches=[N(output_refs=[N(kind='json',output_alias='mine',pointer='/results/0/value')])],
            coverage=N(available_component_ids='all',inspected_component_ids='seen',available_components=2,inspected_components=1,exhaustive_fallback_completed=False))
    return N(read=lambda key:blobs[key]),match,available,blobs


def test_positive_original_witnesses_replay_only_for_experimental_hold():
    store,match,available,_=fixture()
    validate_search_manifests(store,match,available,experimental_hold=True)
    with pytest.raises(ValueError,match='coverage is incomplete'):validate_search_manifests(store,match,available)


@pytest.mark.parametrize('state',['ABSENT','LOOKUP_UNRESOLVED'])
def test_shortlist_never_certifies_absence_or_unresolved_lookup(state):
    store,match,available,_=fixture()
    match.state=state
    with pytest.raises(ValueError,match='coverage is incomplete'):validate_search_manifests(store,match,available,experimental_hold=True)


def test_empty_requirement_or_uninspected_or_foreign_witness_is_rejected():
    for kind in ['empty','outside','alias']:
        store,match,available,_=fixture()
        if kind=='empty':match.matches[0].output_refs=[]
        elif kind=='outside':match.matches[0].output_refs[0].pointer='/results/1/value'
        else:match.matches[0].output_refs[0].output_alias='other'
        with pytest.raises(ValueError):validate_search_manifests(store,match,available,experimental_hold=True)


def test_forged_exhaustiveness_and_changed_manifests_remain_invalid():
    for kind in ['exhaustive','available','duplicate','count']:
        store,match,available,blobs=fixture()
        if kind=='exhaustive':match.coverage.exhaustive_fallback_completed=True
        elif kind=='available':blobs['all']=b'["/results/0"]'
        elif kind=='duplicate':blobs['seen']=b'["/results/0","/results/0"]';match.coverage.inspected_components=2
        else:match.coverage.inspected_components=2
        with pytest.raises(ValueError):validate_search_manifests(store,match,available,experimental_hold=True)
