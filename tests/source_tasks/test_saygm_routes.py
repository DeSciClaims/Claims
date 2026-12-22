"""SayGM transport is frozen, credential-isolated, and limited to testnet."""
import json
from types import SimpleNamespace

import dspy
import pytest

from validator.scientific_result_v1.source_tasks.configuration import freeze_saygm_settings, MODELS
from validator.scientific_result_v1.source_tasks.contracts import ProviderParameters
from validator.scientific_result_v1.source_tasks.provider_profiles import (
    SAYGM_API_BASE, SAYGM_MODELS, saygm_api_key, saygm_generation,
    saygm_runtime, validate_saygm_route,
)
from validator.scientific_result_v1.source_tasks.runner import make_operations
from validator.scientific_result_v1.source_tasks.runtime import ObjectContractAdapter, provider_request, source_adapter
from validator.scientific_result_v1.source_tasks.store import Store, canonical, sha


def frozen(tmp_path, execution=None):
    store = Store(tmp_path / 'store')
    snapshots = {model: {'id': model, 'available': True, 'api_shapes': ['chat.completions'],
        'context_length': 262144, 'top_provider': {'max_completion_tokens': 65536}}
        for model in set(SAYGM_MODELS.values())}
    settings, ref = freeze_saygm_settings(store, route_snapshots=snapshots, execution_policy=execution or {'mode': 'test'})
    return store, settings, ref


def test_real_model_ids_and_sampling_are_frozen_and_reach_offline_runtime(tmp_path):
    store, settings, _ = frozen(tmp_path)
    ops = make_operations(store=store, settings=settings, policy_sha256='1'*64,
                          trace_dir=tmp_path/'traces', offline=True)
    assert {r.role:r.model for r in settings.model_routes} == SAYGM_MODELS
    assert MODELS['PRIMARY'] == 'qwen/qwen3.8-flash'
    assert ops.routes['ARBITER'].temperature == 1
    assert ops.routes['ARBITER'].top_p == 0.95
    assert ops.runtimes['ARBITER'].temperature == 1
    for role, runtime in ops.runtimes.items():
        assert runtime.api_model == SAYGM_MODELS[role]
        assert runtime.api_base == SAYGM_API_BASE
        assert runtime.timeout == runtime.request_deadline == 150
    assert isinstance(source_adapter({}, SAYGM_MODELS['PRIMARY']), ObjectContractAdapter)


@pytest.mark.parametrize('role', list(SAYGM_MODELS))
def test_actual_dspy_generation_matches_budgeted_wire_and_request_journal(tmp_path, monkeypatch, role):
    store, settings, _ = frozen(tmp_path)
    route = next(r for r in settings.model_routes if r.role == role)
    params = store.load(route.provider_parameters, ProviderParameters)
    monkeypatch.setenv('SAYGM_API_KEY', 'test-saygm-key')
    runtime = saygm_runtime(route, params)
    schema = {'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok'],'additionalProperties':False}
    wire = provider_request('Return the requested object.', {'stage_schema':schema}, route,
                            reasoning_effort=params.reasoning_effort)
    directory = tmp_path/'traces'/role
    directory.mkdir(parents=True)
    lm = runtime._lm(program_id='probe', stage='probe', output_dir=directory)
    assert lm.model == 'openai/' + route.model
    assert not {'provider','reasoning','tools','tool_choice'} & set(lm.kwargs)
    for key, value in saygm_generation(route.model).items():
        assert wire[key] == lm.kwargs[key] == value
    assert lm.kwargs['api_base'] == SAYGM_API_BASE
    if params.reasoning_effort is not None:
        assert lm.kwargs['allowed_openai_params'] == ['reasoning_effort']
    class Response(dict):
        _hidden_params = {'additional_headers':{'x-gm-request-id':'saygm-response'}}
    async def completed(self, **kwargs):
        return Response(choices=[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}],
            usage={'prompt_tokens':10,'completion_tokens':4,'cost':0.001}, model=route.model, id='response-id')
    monkeypatch.setattr(dspy.LM, 'aforward', completed)
    lm.forward(messages=wire['messages'], response_format=wire['response_format'])
    request = json.loads(next(directory.glob('*.request.json')).read_text())
    assert request['temperature'] == wire['temperature']
    assert request['top_p'] == wire['top_p']
    assert request['model'] == route.model
    assert not {'provider','reasoning','tools','tool_choice'} & set(request)
    assert 'test-saygm-key' not in json.dumps(request)
    usage = json.loads(next(directory.glob('*.usage.json')).read_text())
    assert usage['gateway'] == 'saygm' and usage['gateway_request_id'] == 'saygm-response'
    assert usage['usage']['cost'] == 0.001


def test_saygm_cannot_use_an_inherited_openrouter_key(tmp_path, monkeypatch):
    monkeypatch.delenv('SAYGM_API_KEY', raising=False)
    monkeypatch.delenv('SAYGM_API_KEY_FILE', raising=False)
    monkeypatch.delenv('CREDENTIALS_DIRECTORY', raising=False)
    monkeypatch.delenv('CLAIMS_SCIENTIFIC_PRIMARY_SAYGM_API_KEY', raising=False)
    monkeypatch.setenv('OPENROUTER_API_KEY', 'wrong-provider')
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_PRIMARY_API_KEY', 'wrong-role-key')
    assert saygm_api_key('PRIMARY') is None
    store, settings, _ = frozen(tmp_path)
    route = next(r for r in settings.model_routes if r.role == 'PRIMARY')
    with pytest.raises(ValueError, match='SayGM judge API key missing'):
        saygm_runtime(route, store.load(route.provider_parameters, ProviderParameters))
    credentials = tmp_path/'credentials'
    credentials.mkdir()
    (credentials/'saygm_api_key').write_text('test-saygm-file-key')
    monkeypatch.setenv('CREDENTIALS_DIRECTORY', str(credentials))
    assert saygm_api_key('PRIMARY') == 'test-saygm-file-key'


def test_binding_rejects_mainnet_and_modified_generation(tmp_path):
    store, settings, _ = frozen(tmp_path)
    route = settings.model_routes[0]
    params = store.load(route.provider_parameters, ProviderParameters)
    execution = json.loads(store.read(settings.execution_policy))
    with pytest.raises(ValueError, match='testnet-only'):
        validate_saygm_route(store, route, params, execution, network='mainnet')
    descriptor = json.loads(store.get_blob(route.route_sha256))
    descriptor['generation']['temperature'] = 1
    tampered = route.model_copy(update={'route_sha256':store.put(descriptor).sha256})
    with pytest.raises(ValueError, match='binding differs'):
        validate_saygm_route(store, tampered, params, execution, network='testnet')


def test_production_factory_selects_saygm_for_testnet_and_rejects_mainnet(tmp_path, monkeypatch):
    from tests.test_competition_optimized_activation import activated
    from competition import scientific_factory as factory
    from competition.scientific_production_scoring import production_policy
    from validator.scientific_result_v1.source_tasks.budgeted_validation import PRODUCTION_V2_PROFILE
    row, config = activated(tmp_path, monkeypatch)
    store = factory.RemoteStore(None, None)
    snapshots = {model: {'id':model,'available':True,'api_shapes':['chat.completions'],
        'context_length':262144,'top_provider':{'max_completion_tokens':65536}}
        for model in set(SAYGM_MODELS.values())}
    settings, ref = freeze_saygm_settings(store, route_snapshots=snapshots,
        execution_policy={'mode':'official_scientific_production','budgeted_validation':dict(PRODUCTION_V2_PROFILE)})
    spec = config['scientific_scoring']
    spec.pop('first_round_scoring'); spec.pop('experimental_launch')
    spec.update(mode='testnet_smoke', production_scoring=production_policy(row['round_id']),
        optimized_validation=dict(PRODUCTION_V2_PROFILE), settings=ref.model_dump(mode='json'),
        settings_sha256=sha(canonical(settings)))
    spec['runtime_controls']['kind'] = 'claims_scientific_runtime_controls_v1'
    row['network'] = 'testnet'
    row['configuration_sha256'] = sha(canonical(config))
    monkeypatch.setenv('SAYGM_API_KEY', 'test-saygm-key')
    policy = factory.create_scientific_policy(row, object(), config)
    ops = policy.evaluate_pool.operations_for_paper(row['round_id'], 'prescreen', 'paper', row['configuration_sha256'])
    assert {r.api_base for r in ops.runtimes.values()} == {SAYGM_API_BASE}
    assert ops.gate.limit == 500
    row['network'] = 'mainnet'
    spec['mode'] = 'production'
    with pytest.raises(ValueError, match='testnet-only'):
        factory.create_scientific_policy(row, object(), config)
