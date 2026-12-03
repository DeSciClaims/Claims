import pytest
from competition import pilot_controller_factory as factory
from competition.publication import canonical_sha256


def test_scientific_controller_does_not_require_legacy_judge_panels(monkeypatch):
    configuration = {"scientific_scoring": {"protocol_id": "claims-source-task-v1"}}
    digest = canonical_sha256(configuration)
    monkeypatch.setattr(factory, "_round_file", lambda _: {
        "configuration": configuration, "configuration_sha256": digest})
    def legacy(*args, **kwargs):
        raise AssertionError("Scientific controller entered legacy judge validation")
    monkeypatch.setattr(factory, "validate_provisional_judge_routes", legacy)
    with pytest.raises(ValueError, match="sealed baseline"):
        factory.create_controller_inputs({"round_id": "test", "network": "testnet",
                                          "configuration_sha256": digest}, object())


def test_legacy_controller_still_validates_its_judge_panels(monkeypatch):
    monkeypatch.setattr(factory, "_round_file", lambda _: {"configuration": {}})
    def legacy(*args, **kwargs):
        raise ValueError("legacy routes checked")
    monkeypatch.setattr(factory, "validate_provisional_judge_routes", legacy)
    with pytest.raises(ValueError, match="legacy routes checked"):
        factory.create_controller_inputs({"round_id": "test", "network": "testnet"}, object())


def test_approved_source_preparation_origin_preserves_request_and_clock_binding():
    from competition.scientific_factory import source_preparation_policy
    assert source_preparation_policy({},'current')=='current'
    configuration={'scientific_scoring':{'sampling_policy_continuation':{
        'kind':'claims_reference_helper_removal_v1','original_policy':{'sha256':'original'}}}}
    assert source_preparation_policy(configuration,'current')=='original'
