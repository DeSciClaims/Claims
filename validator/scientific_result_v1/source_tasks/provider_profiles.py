"""Pinned judge transport profiles; credentials never enter frozen evidence."""
import json
import os
from pathlib import Path

from .store import canonical, sha

SAYGM_API_BASE = 'https://api.saygm.com/v1'
SAYGM_PROFILE = 'claims_saygm_judges_v1'
SAYGM_MODELS = {
    'SOURCE_READER': 'deepseek-v4-flash-0731',
    'PRIMARY': 'deepseek-v4-flash-0731',
    'SECONDARY': 'glm-5.3-flash',
    'ARBITER': 'kimi-k3.1-pro',
}
SAYGM_EXECUTION = {'kind': SAYGM_PROFILE, 'provider': 'saygm', 'network': 'testnet'}


def saygm_generation(model):
    if model not in set(SAYGM_MODELS.values()):
        raise ValueError('Unapproved SayGM judge model')
    result = {'temperature': 1 if model == SAYGM_MODELS['ARBITER'] else 0,
              'top_p': 0.95 if model == SAYGM_MODELS['ARBITER'] else 1, 'n': 1}
    effort = {'deepseek-v4-flash-0731': 'none', 'glm-5.3-flash': 'low'}.get(model)
    if effort is not None:
        result['reasoning_effort'] = effort
    return result


def saygm_wire(wire, route):
    """Same effective wire parameters used by DSPy and request token accounting."""
    result = {k: v for k, v in wire.items()
              if k not in {'provider', 'reasoning', 'tools', 'tool_choice'}}
    result.update(model=route.model, **saygm_generation(route.model))
    return result


def validate_saygm_route(store, route, params, execution, *, network=None):
    """Approve only the exact testnet panel, snapshot and transport parameters."""
    if execution.get('judge_provider') != SAYGM_EXECUTION or (network is not None and network != 'testnet'):
        raise ValueError('SayGM judging requires an explicit testnet-only execution policy')
    if route.provider != 'saygm' or route.model != SAYGM_MODELS[route.role] or params.api_base != SAYGM_API_BASE:
        raise ValueError('SayGM route is not approved')
    descriptor = json.loads(store.get_blob(route.route_sha256))
    from .contracts import FileRef
    snapshot = json.loads(store.read(FileRef.model_validate(descriptor['snapshot'], strict=True)))
    generation = saygm_generation(route.model)
    if (descriptor.get('transport_profile') != SAYGM_PROFILE
            or descriptor.get('provider') != 'saygm' or descriptor.get('model') != route.model
            or descriptor.get('provider_parameters') != route.provider_parameters.model_dump(mode='json')
            or descriptor.get('generation') != generation
            or sha(canonical(snapshot)) != route.runtime_revision or snapshot.get('id') != route.model
            or snapshot.get('available') is not True or 'chat.completions' not in snapshot.get('api_shapes', ())
            or snapshot.get('context_length') != route.context_window_tokens
            or (route.temperature, route.top_p, route.n) != (generation['temperature'], generation['top_p'], 1)
            or params.reasoning_effort != generation.get('reasoning_effort')
            or params.tools != () or params.tool_choice != 'none'):
        raise ValueError('SayGM frozen route binding differs')
    return descriptor


def saygm_api_key(role):
    """Never reuse an OpenRouter key, including an inherited role-specific key."""
    key = os.environ.get('CLAIMS_SCIENTIFIC_' + role + '_SAYGM_API_KEY') or os.environ.get('SAYGM_API_KEY')
    if key:
        return key
    filename = os.environ.get('SAYGM_API_KEY_FILE')
    if not filename and os.environ.get('CREDENTIALS_DIRECTORY'):
        filename = str(Path(os.environ['CREDENTIALS_DIRECTORY']) / 'saygm_api_key')
    return Path(filename).read_text().strip() if filename else None


def saygm_runtime(route, params, *, offline=False):
    from .runtime import SayGMSourceTaskRuntime
    key = None if offline else saygm_api_key(route.role)
    if not key and not offline:
        raise ValueError('SayGM judge API key missing for ' + route.role)
    return SayGMSourceTaskRuntime(
        model=route.model, api_key=key or '', api_base=params.api_base,
        max_tokens=route.max_output_tokens, temperature=route.temperature,
        timeout=route.request_timeout_seconds, request_deadline=route.request_timeout_seconds,
        reasoning_effort=params.reasoning_effort)
