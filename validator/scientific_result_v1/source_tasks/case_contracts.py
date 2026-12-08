"""Case-bound generation contracts; canonical scientific validation remains separate."""
import copy
import json

from .contracts import MatchResponse
from .literals import LiteralDocument, scan_document
from .response_schema import supplied_property_pointers

WIRE_FORMAT = 'case_keyed_typed_json_v2'
# Marks a pointer whitelist from which complete component roots were removed
# (SOURCE_CONTEXT matches cite original properties only). Not a constraint.
PROPERTIES_ONLY = 'x-claims-properties-only'


def portable_unions(schema):
    """Losslessly encode disjoint kind-tagged reference unions as anyOf.

    Some serving grammars reject oneOf/discriminator. Conversion is allowed only
    when every branch has a distinct literal kind, so exactly one can match.
    """
    def walk(node):
        if isinstance(node,list):return [walk(value)for value in node]
        if not isinstance(node,dict):return node
        result={key:copy.deepcopy(value)if key in {'const','enum','default','examples'}else walk(value)
                for key,value in node.items()if key!='discriminator'}
        if 'oneOf'in result:
            tags=[]
            for branch in result['oneOf']:
                target=schema.get('$defs',{}).get(branch.get('$ref','').removeprefix('#/$defs/'),branch)
                tags.append(target.get('properties',{}).get('kind',{}).get('const'))
            if tags and None not in tags and len(tags)==len(set(tags)):
                result['anyOf']=result.pop('oneOf')
            else:raise ValueError('Reference union is not provably disjoint')
        return result
    return walk(schema)


def case_schema(response_type, data, source_aliases=()):
    schema = copy.deepcopy(response_type.model_json_schema())
    props = schema['properties']; definitions = schema.get('$defs', {})
    task = data.get('task', {}); packet = data.get('packet', {})
    if task.get('task_id') is not None:
        props['task_id']['const'] = task['task_id']
    alias = data.get('output_alias') or packet.get('output_alias')
    if alias is not None:
        for name in ('JsonRef', 'CsvRef'):
            if name in definitions:
                definitions[name]['properties']['output_alias']['const'] = alias
    if response_type is MatchResponse:
        if alias is not None: props['output_alias']['const'] = alias
        ids = data.get('inspection_component_ids', [])
        document = scan_document(data)
        if document is not None:
            props['inspected_component_ids'] = dict(type='object', properties={
                'manifest_sha256': dict(type='string', const=data['inspection_manifest_sha256'])},
                required=['manifest_sha256'], additionalProperties=False)
            available = set(document.spans)
            pointers = {pointer for pointer in available if any(
                pointer == root or pointer.startswith(root + '/') for root in ids)}
            # A chunk may hold only the pieces of an oversize component; its root is then not shown.
            property_roots = {root + '/' + key.replace('~','~0').replace('/','~1')
                for root in ids if root in document.spans and isinstance(document.resolve(root), dict)
                for key in document.resolve(root)}
        else:
            props['inspected_component_ids']['const'] = ids
            nodes = [*data.get('components', {}).values(), *data.get('context_headers', {}).values()]
            pointers = set(data.get('components', {})) | supplied_property_pointers(nodes)
            property_roots = supplied_property_pointers(nodes)
        if task.get('scope_kind') == 'SOURCE_CONTEXT':
            pointers -= set(ids) - property_roots
        required = data.get('required_requirement_ids', [])
        props['matches'] = dict(type='object', properties={key: dict(type='array', items={
            '$ref': '#/$defs/JsonRef'}, **({} if pointers else {'maxItems': 0})) for key in required},
            required=required, additionalProperties=False)
        # This internal list-item shape is no longer referenced by the keyed
        # provider contract. Showing it alongside direct reference arrays gives
        # the model two incompatible ways to represent the same correspondence.
        definitions.pop('RequirementMatch', None)
        definitions.pop('CsvRef', None)  # Matching currently permits original JSON references only.
        if pointers:
            definitions['JsonRef']['properties']['pointer']['enum'] = sorted(pointers)
            if task.get('scope_kind') == 'SOURCE_CONTEXT':
                # Generation-only hint: when the enum is too long to show, the
                # model still needs to know component roots are excluded here.
                # generation_contract strips it before any provider sees it.
                definitions['JsonRef']['properties']['pointer'][PROPERTIES_ONLY] = True
    else:
        if packet.get('packet_id') is not None: props['packet_id']['const'] = packet['packet_id']
        check = definitions['DimensionCheck']
        if 'anyOf' in check:
            check = copy.deepcopy(check['anyOf'][0])
            check['properties']['status'] = dict(type='string', enum=['PASS', 'FAIL', 'NOT_APPLICABLE'])
            for name in ('counterexamples', 'evidence_anchor_ids'):
                check['properties'][name].pop('minItems', None)
                check['properties'][name].pop('maxItems', None)
            definitions['DimensionCheck'] = check
        dimensions = data.get('required_dimensions', [])
        checks = {}
        for dimension in dimensions:
            child = copy.deepcopy(check)
            child['properties']['dimension']['const'] = dimension
            checks[dimension] = child
        # Non-ASSESSED outcomes need an empty map. Exact ASSESSED coverage is
        # enforced by decode_result, without nonportable conditional branches.
        props['checks'] = dict(type='object', properties=checks, additionalProperties=False)
        evidence = data.get('authoritative_evidence', {})
        anchors = [a['anchor_id'] for a in evidence.get('anchors', [])]
        anchors = list(dict.fromkeys([*anchors, *source_aliases]))
        for name in ('DimensionCheck', 'Counterexample'):
            definitions[name]['properties']['evidence_anchor_ids']['items']['enum'] = anchors
        requirements=[requirement['requirement_id']for requirement in task.get('requirements',[])]
        if requirements:
            definitions['Counterexample']['properties']['missing_requirement_id']['enum']=[None,*requirements]
        else:
            definitions['Counterexample']['properties']['missing_requirement_id']={'type':'null'}
        for child in checks.values():
            child['properties']['evidence_anchor_ids']['items']['enum'] = anchors
        # Real AssertionPacket transports carry protocol identity in binding,
        # not a top-level protocol_id. The old guard skipped their witness
        # whitelist and family/CSV constraints during provider generation.
        if 'assertion_encoding' in packet or 'protocol_id' in packet:
            from .transport import audit_packet
            case = audit_packet(packet)
            nodes = [o.model_dump(mode='json') for o in [*case.objects, *case.relations, *case.context_headers]]
            pointers = {o.original_ref.pointer for o in [*case.objects, *case.relations]} | supplied_property_pointers(nodes)
            if pointers:
                definitions['JsonRef']['properties']['pointer']['enum'] = sorted(pointers)
            # Family errors are claims about two local results and V10. Bind
            # their witnesses at generation time as well as checking them in
            # validate_judgment; a field or family header is not a result pair.
            counter = definitions['Counterexample']
            family_codes = {'SOURCE_SEPARATE', 'MUST_TOGETHER'}
            ordinary = copy.deepcopy(counter)
            ordinary['properties']['code']['enum'] = [
                code for code in ordinary['properties']['code']['enum'] if code not in family_codes]
            family_branches = []
            result_roots = sorted({o.original_ref.pointer for o in case.objects if o.kind == 'RESULT'})
            if len(result_roots) >= 2:
                for code in sorted(family_codes):
                    branch = copy.deepcopy(counter)
                    branch['properties']['code'] = {'type': 'string', 'const': code}
                    branch['properties']['rule_ids'] = dict(type='array',
                        items={'type': 'string', 'const': 'V10'}, minItems=1, maxItems=1)
                    witness = copy.deepcopy(definitions['JsonRef'])
                    witness['properties']['pointer'] = {'type': 'string', 'enum': result_roots}
                    branch['properties']['output_refs'] = dict(type='array', items=witness,
                        minItems=2, uniqueItems=True)
                    branch['properties']['missing_requirement_id'] = {'type': 'null'}
                    family_branches.append(branch)
            if case.csv_blocks:
                csv = definitions['CsvRef']['properties']
                csv['filename']['enum'] = sorted({block.filename for block in case.csv_blocks})
                csv['row']['enum'] = sorted({0} | {row for b in case.csv_blocks for row in range(b.first_row, b.first_row + len(b.rows))})
                csv['column']['enum'] = list(range(max(len(b.header) for b in case.csv_blocks)))
                if not pointers:
                    definitions['Counterexample']['properties']['output_refs']['items'] = {'$ref':'#/$defs/CsvRef'}
            else:
                definitions['Counterexample']['properties']['output_refs']['items'] = {'$ref': '#/$defs/JsonRef'}
                if not pointers:
                    definitions['Counterexample']['properties']['output_refs']['maxItems'] = 0
            # Apply CSV/no-object restrictions to the ordinary branch too.
            ordinary['properties']['output_refs'] = copy.deepcopy(counter['properties']['output_refs'])
            definitions['Counterexample'] = {'anyOf': [ordinary, *family_branches]}
    return schema


def unpack_case(payload, case):
    """Resolve only declared transport references, not arbitrary source JSON keys."""
    from .store import canonical, sha
    data = copy.deepcopy(case['payload'])
    def resolve(value):
        if not isinstance(value, dict) or set(value) != {'shared_value_ref'}: return value
        key = value['shared_value_ref']; original = payload['shared_values'][key]
        if sha(canonical(original)) != key: raise ValueError('Changed case transport value')
        return copy.deepcopy(original)
    for name in ('original_extraction_json', 'original_json_excerpts', 'computed_closure_views', 'inspection_component_ids'):
        if name in data: data[name] = resolve(data[name])
    if isinstance(data.get('components'), dict):
        data['components'] = {key: resolve(value) for key, value in data['components'].items()}
    if isinstance(data.get('packet'), dict):
        for name in ('objects', 'relations', 'context_headers', 'closures', 'csv_blocks', 'document_bindings'):
            if name in data['packet']: data['packet'][name] = resolve(data['packet'][name])
    source = data.get('authoritative_evidence', {})
    if 'shared_source_anchor_refs' in source:
        anchors = []
        for key in source['shared_source_anchor_refs']:
            anchor = payload['shared_source_anchors'][key]
            if sha(canonical(anchor)) != key: raise ValueError('Changed case source anchor')
            anchors.append(copy.deepcopy(anchor))
        data['authoritative_evidence'] = {'anchors': anchors}
    return data


def batch_schema(response_type, payload):
    properties = {}; definitions = {}
    for ordinal, case in enumerate(payload['cases']):
        aliases = case['payload'].get('authoritative_evidence', {}).get('shared_source_anchor_refs', [])
        child = case_schema(response_type, unpack_case(payload, case), aliases)
        prefix = 'Case' + str(ordinal) + '_'
        def namespace(node):
            if isinstance(node, list): return [namespace(value) for value in node]
            if not isinstance(node, dict): return node
            return {key: '#/$defs/' + prefix + value[len('#/$defs/'):] if key == '$ref' and value.startswith('#/$defs/')
                    else {name: '#/$defs/' + prefix + ref[len('#/$defs/'):] for name,ref in value.items()}
                    if key == 'mapping' and isinstance(value,dict) and all(isinstance(ref,str) and ref.startswith('#/$defs/')for ref in value.values())
                    else copy.deepcopy(value) if key in {'enum', 'const', 'default', 'examples'} else namespace(value)
                    for key, value in node.items()}
        child = namespace(child)
        definitions.update({prefix + key: value for key, value in child.pop('$defs', {}).items()})
        properties[case['case_id']] = child
    result = dict(type='object', properties={'items': dict(type='object', properties=properties,
        required=list(properties), additionalProperties=False)}, required=['items'], additionalProperties=False,
        **{'$defs': definitions, 'x-claims-case-map': True})
    if payload.get('budgeted_response_format') == 'json_object': result['x-claims-budgeted-json-object'] = True
    return portable_unions(result)


ECHO_IDENTITY_FIELDS = frozenset({'output_alias', 'task_id', 'packet_id'})
ECHO_LIST_FIELDS = frozenset({'inspected_component_ids'})
ECHO_MIN_SIMILARITY = 0.9  # observed garbles repeat a 4-8 character chunk of a 71-character alias


def copy_garble(value, expected):
    """True when value is a near-copy of expected (a slip), not a different identity."""
    from difflib import SequenceMatcher
    return SequenceMatcher(None, value, expected, autojunk=False).ratio() >= ECHO_MIN_SIMILARITY


def batch_identities(payload):
    """Every case identity (output alias, task id, packet id) present in one batch."""
    found = set()
    for case in payload.get('cases', []):
        data = case.get('payload', {})
        packet = data.get('packet') if isinstance(data.get('packet'), dict) else {}
        task = data.get('task') if isinstance(data.get('task'), dict) else {}
        for value in (data.get('output_alias'), packet.get('output_alias'), packet.get('packet_id'), task.get('task_id')):
            if isinstance(value, str): found.add(value)
    return found


def restore_echoes(value, schema, foreign):
    """Restore identity values the judge was only asked to copy back.

    The case schema pins task_id, packet_id and every output_alias to the exact
    value the validator already holds, and inspected_component_ids to an exact
    list. Judges garble these long strings (a repeated hex chunk in a 64-hex
    alias) or list the same ids in numeric rather than lexical order, which
    failed otherwise valid cases. A garbled identity is restored only when it is
    a near-copy of the expected value (copy_garble) and not the identity of any
    case in the batch, so an answer attached to another output or task still fails. A list is restored only when it holds exactly
    the expected ids. No scientific content is read or changed.
    Returns (value, restored JSON paths).
    """
    definitions = schema.get('$defs', {})
    restored = []

    def resolve(node):
        seen = 0
        while isinstance(node, dict) and '$ref' in node and seen < 50:
            node = definitions.get(node['$ref'].rsplit('/', 1)[-1], {}); seen += 1
        return node

    def branch(node, item):
        options = [resolve(option) for option in node.get('anyOf', node.get('oneOf', []))]
        options = [o for o in options if isinstance(o, dict) and isinstance(o.get('properties'), dict)]
        if isinstance(item, dict):
            options = [o for o in options if set(item) <= set(o['properties'])
                       and ('kind' not in o['properties'] or 'const' not in o['properties']['kind']
                            or o['properties']['kind']['const'] == item.get('kind'))]
        return options[0] if len(options) == 1 else None

    def walk(item, node, name, path):
        node = resolve(node)
        if not isinstance(node, dict): return item
        if ('anyOf' in node or 'oneOf' in node) and 'properties' not in node:
            chosen = branch(node, item)
            return walk(item, chosen, name, path) if chosen is not None else item
        if 'const' in node:
            expected = node['const']
            if (name in ECHO_IDENTITY_FIELDS and isinstance(expected, str) and isinstance(item, str)
                    and item != expected and item not in foreign and copy_garble(item, expected)):
                restored.append(path); return expected
            if (name in ECHO_LIST_FIELDS and isinstance(expected, list) and isinstance(item, list)
                    and item != expected and len(item) == len(expected)
                    and sorted(json.dumps(v, sort_keys=True) for v in item)
                    == sorted(json.dumps(v, sort_keys=True) for v in expected)):
                restored.append(path); return copy.deepcopy(expected)
            return item
        if isinstance(item, dict) and isinstance(node.get('properties'), dict):
            return {k: walk(v, node['properties'][k], k, path + '/' + k) if k in node['properties'] else v
                    for k, v in item.items()}
        if isinstance(item, list) and isinstance(node.get('items'), dict):
            return [walk(v, node['items'], name, path + '/' + str(i)) for i, v in enumerate(item)]
        return item

    return walk(value, schema, None, ''), restored


def validate_case(raw, response_type, data, payload, key, *, restorations=None):
    """Validate one case against its full schema; return the (echo-restored) case JSON."""
    import jsonschema
    from .budgeted_batches import witness_aliases
    schema = case_schema(response_type, data, witness_aliases(payload, key))
    value, restored = restore_echoes(json.loads(raw), schema, batch_identities(payload))
    jsonschema.validate(value, schema)
    if restorations is not None: restorations.extend(restored)
    return json.dumps(value, ensure_ascii=False) if restored else raw
