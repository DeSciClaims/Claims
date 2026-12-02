"""DSPy programs using the guide's strict-schema provider parameters."""

from dataclasses import dataclass
import json
from types import SimpleNamespace
from ..runtime import DspyRuntime
from ..runtime_support import JSONStageAdapter


def generation_contract(schema):
    """Shorten model-facing pointer syntax; keep the canonical whitelist intact.

    Every case is checked against its full original schema in validate_case before
    decoding or scientific assessment. No missing alias, pointer or verdict is
    filled. Only redundant enumerations of JSON paths already present in the
    supplied original data are removed from generation instructions.
    """
    if not schema.get('x-claims-compact-pointer-generation'):return schema
    if not schema.get('x-claims-case-map'):raise ValueError('Per-case validation required')
    from copy import deepcopy
    result=deepcopy(schema);result.pop('x-claims-compact-pointer-generation',None)
    def visit(node):
        if isinstance(node,dict):
            pointer=node.get('properties',{}).get('pointer')
            if isinstance(pointer,dict) and len(pointer.get('enum',[]))>64:
                pointer.pop('enum')
                pointer.update(type='string',pattern=r'^/(?:[^~/]|~[01])*(?:/(?:[^~/]|~[01])*)*$',
                    description='Select an exact original data path permitted by this case. The full local whitelist rejects absent properties and any root the case does not permit.')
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


class StrictAdapter(JSONStageAdapter):
    def __init__(self, schema):
        super().__init__()
        self.schema = schema

    def format(self, signature, demos, inputs):
        # DSPy still gets the full schema to construct its typed outputs. The
        # provider gets that schema once, through response_format, rather than
        # another complete copy embedded in its user message.
        payload = {k: v for k, v in inputs['stage_request'].items() if k != 'stage_schema'}
        messages = super().format(signature, demos, {'stage_request': payload})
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
        # Providers must return the contracted object, without Markdown or prose.
        from ..sources import strict_json
        if not isinstance(completion, str):
            raise ValueError("Provider returned no JSON text")
        result = strict_json(completion)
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
        text=json.dumps(dict(canonical_response_contract=contract,
            request=json.loads(messages[1]['content'])),ensure_ascii=False,separators=(',',':'))
        messages[1]['content']=text
        return messages


class ObjectContractAdapter(BudgetedObjectAdapter):
    """Native JSON-object transport with the full original wire contract checked locally."""
    def parse(self, signature, completion):
        import jsonschema
        from ..sources import strict_json
        # Check before keyed-list decoding: this is the exact model-facing wire
        # contract, not a repaired or partially accepted canonical response.
        result = strict_json(completion)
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


def source_adapter(schema, model=None):
    if model is not None and model.removeprefix('openrouter/') == 'deepseek/deepseek-v4-flash-0731':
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
    if reasoning_effort is not None:
        wire['reasoning'] = {'effort': reasoning_effort, 'exclude': True}
    if diagnostic_policy:
        for name in diagnostic_policy['omitted_parameters']:wire.pop(name,None)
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
            or self.timeout != 120
            or self.request_deadline != 120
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
