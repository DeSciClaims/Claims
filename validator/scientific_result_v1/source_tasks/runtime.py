"""DSPy programs using the guide's strict-schema provider parameters."""

from dataclasses import dataclass
import json
from types import SimpleNamespace
from ..runtime import DspyRuntime
from ..runtime_support import JSONStageAdapter


CACHE_LAYOUT = 'x-claims-cache-layout'
CACHE_STATIC = ('original_operation', 'case_instructions', 'budgeted_wire_format', 'budgeted_response_format')


def cache_layout(payload):
    """Same request, reordered so calls that share content share a long prompt prefix.

    Providers cache the longest common prefix of the prompt. Static instructions
    come first, then shared source anchors, then shared values (largest first:
    the extraction JSON or chunk excerpts); per-case data follows. Returns the
    reordered payload and the leading shared block (None when there is none).
    """
    ordered = {k: payload[k] for k in CACHE_STATIC if k in payload}
    lead = None
    anchors = payload.get('shared_source_anchors')
    if anchors is not None:
        ordered['shared_source_anchors'] = anchors
        if anchors: lead = anchors
    values = payload.get('shared_values')
    if values is not None:
        size = {k: len(json.dumps(v, ensure_ascii=False, separators=(',', ':'))) for k, v in values.items()}
        keys = sorted(values, key=lambda k: (-size[k], k))
        ordered['shared_values'] = {k: values[k] for k in keys}
        if lead is None and keys: lead = {keys[0]: values[keys[0]]}
    ordered.update((k, v) for k, v in payload.items() if k not in ordered)
    return ordered, lead


def generation_contract(schema):
    """Shorten model-facing pointer syntax; keep the canonical whitelist intact.

    Every case is checked against its full original schema in validate_case before
    decoding or scientific assessment. No missing alias, pointer or verdict is
    filled. Only redundant enumerations of JSON paths already present in the
    supplied original data are removed from generation instructions.

    A SOURCE_CONTEXT whitelist excludes complete component roots (only their
    original properties are citable). That exclusion is invisible once the
    enum is removed, and judges then cited the component ids listed in the
    case; the description states it instead. The local marker never reaches
    a provider, whether or not compaction is enabled.
    """
    from .case_contracts import PROPERTIES_ONLY
    compact=bool(schema.get('x-claims-compact-pointer-generation'))
    if not compact and CACHE_LAYOUT not in schema and PROPERTIES_ONLY not in json.dumps(schema):return schema
    if compact and not schema.get('x-claims-case-map'):raise ValueError('Per-case validation required')
    from copy import deepcopy
    result=deepcopy(schema);result.pop('x-claims-compact-pointer-generation',None);result.pop(CACHE_LAYOUT,None)
    def visit(node):
        if isinstance(node,dict):
            pointer=node.get('properties',{}).get('pointer')
            if isinstance(pointer,dict):
                properties_only=pointer.pop(PROPERTIES_ONLY,False)
                if compact and len(pointer.get('enum',[]))>64:
                    pointer.pop('enum')
                    pointer.update(type='string',pattern=r'^/(?:[^~/]|~[01])*(?:/(?:[^~/]|~[01])*)*$',
                        description='Select an exact original data path permitted by this case. The full local whitelist rejects absent properties and any root the case does not permit.'
                        +(' This case cites original properties only: never cite a component id from inspection_component_ids or candidate_hints by itself; cite the path of the original property inside it that holds the matching value.'
                          if properties_only else ''))
            for child in node.values():visit(child)
        elif isinstance(node,list):
            for child in node:visit(child)
    visit(result)
    return result


def keyed_envelope(result):
    """Keep only the keyed 'items' object of a keyed batch/eligibility response.

    Judges sometimes add a stray top-level key next to a valid 'items' object
    (observed: 'validation_feedback', '_meta', 'state'). Those keys carry no
    case content and are not read anywhere, but strict envelope checks rejected
    the entire batch (or, for source eligibility, the whole paper run) for them.
    Only that envelope is relaxed: a response without an 'items' object is
    returned unchanged and still fails, and unknown case keys inside 'items'
    and each case's content remain strictly validated.
    """
    if isinstance(result, dict) and isinstance(result.get('items'), dict) and set(result) != {'items'}:
        return {'items': result['items']}
    return result


def response_json(completion):
    """Decode one complete judge object, optionally inside one JSON code fence.

    This removes transport decoration only. Strict JSON still rejects duplicate
    keys, nonfinite numbers, multiple values and any surrounding prose. Miner
    extraction files continue to use strict_json directly.
    """
    import re
    from ..sources import strict_json
    if not isinstance(completion, str):
        raise ValueError('Provider returned no JSON text')
    wrapped = re.fullmatch(r'\s*```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```\s*', completion)
    return strict_json(wrapped[1] if wrapped else completion)


class StrictAdapter(JSONStageAdapter):
    def __init__(self, schema):
        super().__init__()
        self.schema = schema
        self.session_id = None

    def format(self, signature, demos, inputs):
        # DSPy still gets the full schema to construct its typed outputs. The
        # provider gets that schema once, through response_format, rather than
        # another complete copy embedded in its user message.
        payload = {k: v for k, v in inputs['stage_request'].items() if k != 'stage_schema'}
        lead = None
        if self.schema.get(CACHE_LAYOUT): payload, lead = cache_layout(payload)
        messages = super().format(signature, demos, {'stage_request': payload})
        if lead is not None:
            # Requests that lead with the same shared block stay on one provider (its cache).
            import hashlib
            system = messages[0]['content'] if isinstance(messages[0]['content'], str) else ''
            digest = hashlib.sha256((system + json.dumps(lead, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
            self.session_id = 'claims-' + digest[:40]
        text = json.dumps({k: v for k, v in payload.items() if k != 'source_images'},
                          ensure_ascii=False, separators=(',', ':'))
        if isinstance(messages[1]['content'], str):
            messages[1]['content'] = text
        else:
            messages[1]['content'][0]['text'] = text
        return messages

    def response_format(self):
        return {'type': 'json_schema', 'json_schema': {
            'name': 'claims_source_task', 'strict': True, 'schema': generation_contract(self.schema)}}

    def parse(self, signature, completion):
        result = response_json(completion)
        if not isinstance(result, dict):
            raise ValueError("Expected one strict JSON object")
        if self.schema.get('x-claims-eligibility-map') or self.schema.get('x-claims-case-map'):
            result = keyed_envelope(result)
        if self.schema.get('x-claims-eligibility-map'):
            import jsonschema
            jsonschema.validate(result,self.schema)
            return {'items':[{'tile_id':key,**result['items'][key]}
                             for key in self.schema['properties']['items']['required']]}
        if self.schema.get('x-claims-case-map'):
            allowed = self.schema['properties']['items']['properties']
            items = result.get('items')
            if set(result) != {'items'} or not isinstance(items, dict) or set(items) - set(allowed):
                raise ValueError('Batch response has an unknown case or invalid envelope')
            # Preserve partial and malformed children exactly. The dispatcher
            # validates each independently and records missing cases as failures.
            return {'items':[{'case_id':key,'result':items[key]} for key in allowed if key in items]}
        matches_schema=self.schema.get('properties',{}).get('matches',{})
        if matches_schema.get('type')=='object':
            expected=matches_schema['required'];matches=result.get('matches')
            if not isinstance(matches,dict) or set(matches)!=set(expected) or any(not isinstance(refs,list) for refs in matches.values()):
                raise ValueError('Provider must answer every requirement exactly once in the keyed matches object')
            # Lossless wire-to-contract decoding only: preserve every authored ref,
            # including empty matches. Never infer an omitted key or repair a decision.
            result={**result,'matches':[{'requirement_id':key,'output_refs':matches[key]} for key in expected]}
        checks_schema=self.schema.get('properties',{}).get('checks',{})
        if checks_schema.get('type')=='object':
            expected=list(checks_schema['properties']);checks=result.get('checks')
            required=set(expected) if result.get('outcome')=='ASSESSED' else set()
            if not isinstance(checks,dict) or set(checks)!=required or any(not isinstance(v,dict) or v.get('dimension')!=k for k,v in checks.items()):
                raise ValueError('Provider must answer every applicable dimension exactly once')
            result={**result,'checks':[checks[k] for k in expected if k in checks]}
        return result

    def __call__(self, lm, lm_kwargs, signature, demos, inputs):
        outputs = lm(
            messages=self.format(signature, demos, inputs),
            **{
                **lm_kwargs,
                "response_format": self.response_format(),
                **({"session_id": self.session_id} if self.session_id else {}),
            },
        )
        return [
            self.parse(signature, o["text"] if isinstance(o, dict) else o)
            for o in outputs
        ]


class BudgetedObjectAdapter(StrictAdapter):
    """Experimental provider-portable JSON transport; scientific validation stays strict."""
    def response_format(self):
        return {'type':'json_object'}

    def format(self,signature,demos,inputs):
        messages=super().format(signature,demos,inputs)
        contract={k:v for k,v in generation_contract(self.schema).items() if k!='x-claims-budgeted-json-object'}
        request=json.loads(messages[1]['content'])
        # Shared content first for prompt caching; the case-specific contract after it.
        body=dict(request=request,canonical_response_contract=contract) if self.schema.get(CACHE_LAYOUT) else dict(
            canonical_response_contract=contract,request=request)
        text=json.dumps(body,ensure_ascii=False,separators=(',',':'))
        messages[1]['content']=text
        return messages


class ObjectContractAdapter(BudgetedObjectAdapter):
    """Native JSON-object transport with the full original wire contract checked locally."""
    def parse(self, signature, completion):
        import jsonschema
        # Check before keyed-list decoding: this is the exact model-facing wire
        # contract, not a repaired or partially accepted canonical response.
        result = response_json(completion)
        if self.schema.get('x-claims-eligibility-map') or self.schema.get('x-claims-case-map'):
            result = keyed_envelope(result)
        if not self.schema.get('x-claims-case-map'):
            jsonschema.validate(result, self.schema)
        return super().parse(signature, completion)


def source_generation_schema(schema):
    """Avoid provider rejection of repeated complete source-outcome branches.

    The common object already supplies the complete typed field shape. Outcome
    conditionals remain mandatory in SourceContractAdapter.parse and Pydantic;
    they are not inferred, repaired, or silently accepted after generation.
    Other unions (including nullable fields and evidence kinds) are preserved.
    """
    import copy
    result = copy.deepcopy(schema)
    for node in [result, *result.get('$defs', {}).values()]:
        if node.get('title') not in {'SourceTaskBatch', 'SourceReviewResponse'}:
            continue
        branches = node.get('anyOf', [])
        fields = set(node.get('properties', {}))
        if branches and fields and all(
            branch.get('type') == 'object'
            and set(branch.get('properties', {})) == fields
            and set(branch.get('required', [])) == set(node.get('required', []))
            and branch.get('additionalProperties') is False
            for branch in branches
        ):
            node.pop('anyOf')
    return result


class SourceContractAdapter(StrictAdapter):
    def response_format(self):
        result = super().response_format()
        result['json_schema']['schema'] = source_generation_schema(self.schema)
        return result

    def parse(self, signature, completion):
        import jsonschema
        result = super().parse(signature, completion)
        jsonschema.validate(result, self.schema)
        return result


def qwen_requires_object_transport(schema, model):
    """Qwen3.8 Flash's OpenRouter grammar rejects these array constraints."""
    if model is None or model.removeprefix('openrouter/') != 'qwen/qwen3.8-flash':
        return False
    from referencing.jsonschema import DRAFT202012

    pending = [schema]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if 'uniqueItems' in node or 'contains' in node:
                return True
            pending.extend(DRAFT202012.subresources_of(node))
    return False


class ReferenceHandleAdapter(StrictAdapter):
    """Case-keyed batches whose JSON output refs travel as handles + quotes.

    The canonical batch schema is kept for parsing and local validation; the
    provider sees only the handle contract (as response_format, or as text in
    JSON-object mode). See reference_handles for the decoding rules.
    """
    def __init__(self, schema, model=None):
        super().__init__(schema)
        self.object_mode = bool(schema.get('x-claims-budgeted-json-object')) or (
            model is not None and model.removeprefix('openrouter/') in {'deepseek/deepseek-v4-flash-0731', 'deepseek-v4-flash-0731'}
        ) or qwen_requires_object_transport(schema, model)
        self.codec = None

    def _codec(self, payload):
        from .reference_handles import ReferenceCodec
        if self.codec is None:
            self.codec = ReferenceCodec(self.schema, payload)
        return self.codec

    def format(self, signature, demos, inputs):
        from .reference_handles import INSTRUCTIONS
        messages = super().format(signature, demos, inputs)
        if not isinstance(messages[0]['content'], str) or not isinstance(messages[1]['content'], str):
            raise ValueError('Reference handles require text-only judge requests')
        codec = self._codec(inputs['stage_request'])
        messages[0]['content'] += INSTRUCTIONS
        request = json.loads(messages[1]['content'])
        request['response_handles'] = codec.display()
        if not self.object_mode: body = request
        elif self.schema.get(CACHE_LAYOUT): body = dict(request=request, canonical_response_contract=codec.schema)
        else: body = dict(canonical_response_contract=codec.schema, request=request)
        messages[1]['content'] = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
        return messages

    def response_format(self):
        if self.object_mode: return {'type': 'json_object'}
        if self.codec is None: raise ValueError('Reference handle contract requires the batch payload')
        return {'type': 'json_schema', 'json_schema': {
            'name': 'claims_reference_handles', 'strict': True, 'schema': self.codec.schema}}

    def parse(self, signature, completion):
        if self.codec is None: raise ValueError('Reference handle answer without its request')
        if not isinstance(completion, str): raise ValueError('Provider returned no JSON text')
        decoded = self.codec.decode(keyed_envelope(response_json(completion)))
        return super().parse(signature, json.dumps(decoded, ensure_ascii=False))


def source_adapter(schema, model=None):
    if schema.get('x-claims-reference-handles') and schema.get('x-claims-case-map'):
        return ReferenceHandleAdapter(schema, model)
    if model is not None and model.removeprefix('openrouter/') in {'deepseek/deepseek-v4-flash-0731', 'deepseek-v4-flash-0731'}:
        return ObjectContractAdapter(schema)
    if qwen_requires_object_transport(schema, model):
        return ObjectContractAdapter(schema)
    if schema.get('x-claims-budgeted-json-object'):
        return BudgetedObjectAdapter(schema)
    if schema.get('title') in {'SourceTaskBatch', 'SourceReviewResponse'}:
        return SourceContractAdapter(schema)
    return StrictAdapter(schema)


def provider_request(instructions, payload, route, *, reasoning_effort=None,diagnostic_policy=None):
    """The actual DSPy adapter messages/schema, without credentials or a call.

    Keep this coupled to StrictAdapter.format/__call__: batching and dispatch
    must budget the same scientific text and provider schema, exactly once.
    Source-image pixels have a separate pinned accounting path in Operations.
    """
    if diagnostic_policy:
        from .proprietary_diagnostic import compatible_adapter
        adapter=compatible_adapter(payload['stage_schema'])
    else:adapter = source_adapter(payload['stage_schema'], route.model)
    wire = {'model': route.model.removeprefix('openrouter/'), 'temperature': 0.0,
            'max_tokens': route.max_output_tokens,
            'messages': adapter.format(SimpleNamespace(__doc__=instructions), [],
                                       {'stage_request': payload}),
            'response_format': adapter.response_format(),
            'top_p': 1, 'n': 1, 'tools': [], 'tool_choice': 'none',
            'provider': {'require_parameters': True, 'allow_fallbacks': True}}
    if getattr(adapter, 'session_id', None):
        wire['session_id'] = adapter.session_id
    if reasoning_effort is not None:
        wire['reasoning'] = {'effort': reasoning_effort, 'exclude': True}
    if diagnostic_policy:
        for name in diagnostic_policy['omitted_parameters']:wire.pop(name,None)
    if route.provider == 'saygm':
        from .provider_profiles import saygm_wire
        wire = saygm_wire(wire, route)
    return wire


def provider_input_tokens(wire, counter):
    """Budget decoded message text, not its doubly escaped HTTP JSON string.

    The schema is counted once. Image pixels retain their separate accounting.
    Envelope fields and conservative chat framing are counted in addition.
    Provider-reported usage remains the actual billing/token observation.
    """
    total = 32 * len(wire['messages'])
    for message in wire['messages']:
        total += counter(message['role'])
        content = message['content']
        if isinstance(content, str): total += counter(content)
        else:
            total += sum(counter(part['text']) for part in content if part.get('type') == 'text')
    total += counter(json.dumps({k: v for k, v in wire.items() if k != 'messages'},
                               sort_keys=True, separators=(',', ':'), ensure_ascii=False))
    return total


@dataclass
class SourceTaskRuntime(DspyRuntime):
    """A route may not silently drop any fixed parameter to accommodate a provider."""

    max_tokens: int = 16384
    timeout: int = 120
    request_deadline: float = 120
    transport_retries: int = 0
    reasoning_effort: str | None = None
    provider_preferences: dict | None = None

    def __post_init__(self):
        if (
            self.max_tokens != 16384
            or self.timeout not in {120, 150}
            or self.request_deadline != self.timeout
            or self.transport_retries != 0
            or self.temperature != 0
        ):
            raise ValueError(
                "Source-task fixed provider parameters cannot be overridden"
            )
        self._provider_routing()

    def _provider_routing(self):
        preferences={'require_parameters':True,'allow_fallbacks':True,**(self.provider_preferences or {})}
        if set(preferences)-{'require_parameters','allow_fallbacks'}:
            raise ValueError('Judge provider pinning is disabled; use OpenRouter default routing')
        if preferences['require_parameters'] is not True:
            raise ValueError('Frozen routes must require supported parameters')
        if preferences['allow_fallbacks'] is not True:
            raise ValueError('Judge provider fallback must remain enabled')
        return preferences

    def create_adapter(self, schema):
        return source_adapter(schema, self.model)

    def _lm(self, **kwargs):
        preferences=self._provider_routing()
        lm = super()._lm(**kwargs)
        lm.kwargs.update(top_p=1, n=1, tools=[], tool_choice="none", provider=preferences)
        if self.reasoning_effort is None:
            lm.kwargs.pop("reasoning", None)
        return lm


@dataclass
class SayGMSourceTaskRuntime(SourceTaskRuntime):
    """The pilot-qualified SayGM transport, with actual model identities retained."""

    def __post_init__(self):
        from .provider_profiles import SAYGM_API_BASE, saygm_generation
        generation = saygm_generation(self.model)
        if (self.api_base != SAYGM_API_BASE or self.api_model != self.model
                or self.max_tokens != 16384 or self.timeout not in {120, 150}
                or self.request_deadline != self.timeout or self.transport_retries != 0
                or self.provider_preferences is not None
                or self.temperature != generation['temperature']
                or self.reasoning_effort != generation.get('reasoning_effort')):
            raise ValueError('SayGM fixed provider parameters cannot be overridden')

    def _lm(self, **kwargs):
        from .provider_profiles import saygm_generation
        lm = super()._lm(**kwargs)
        lm.model = 'openai/' + self.api_model
        for name in ('provider', 'reasoning', 'tools', 'tool_choice'):
            lm.kwargs.pop(name, None)
        generation = saygm_generation(self.model)
        lm.kwargs.update(generation)
        if 'reasoning_effort' in generation:
            lm.kwargs['allowed_openai_params'] = ['reasoning_effort']
        return lm

    def _record_response(self, *, response, output_dir, metadata, started):
        headers = (getattr(response, '_hidden_params', {}) or {}).get('additional_headers') or {}
        super()._record_response(response=response, output_dir=output_dir,
            metadata={**metadata, 'gateway': 'saygm', 'gateway_request_id': headers.get('x-gm-request-id')},
            started=started)
