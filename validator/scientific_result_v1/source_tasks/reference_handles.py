"""Case-local output reference handles with a verbatim quote check.

Judges cite original output data as {kind, handle, path, quote} instead of
typing full JSON pointers. Handles exist only for the components a case may
cite, and each handle lists the property paths it may cite, so a judge never
needs the (often multi-thousand entry) pointer whitelist in its contract, and
cannot borrow another case's objects. The quote is a short excerpt the judge
copies from the cited value; it must appear in that value's original text, so
a handle slip (o17 written as o71) is rejected instead of silently attaching a
verdict to the wrong field.

Only addressing changes. Decoding expands every handle to the canonical
{kind, output_alias, pointer}; the unchanged full case schema then validates
each pointer exactly as before. Nothing is inferred or repaired: an unknown
handle, a path outside the handle's list, or a quote that is not in the cited
value rejects the case (one re-send with the specific reason, as for any
content rejection).
"""
from copy import deepcopy
import json
import re
import unicodedata

MARKER = 'x-claims-reference-handles'
ERROR_KEY = 'x-claims-reference-error'
QUOTE_MAX = 200
COMPONENT = re.compile(r'^/(?:results|shared_context|cross_group_summaries)/\d+(?:/fields/\d+)?'
                       r'|^/(?:relationships|result_groups|tables|sources)/\d+'
                       r'|^/data_code_availability/artifacts/\d+')

INSTRUCTIONS = """
OUTPUT REFERENCES (reference_handles_v1). This overrides earlier instructions to
write output_alias and pointer in output references.
response_handles = {"cite_sets": {"sK": [citable paths]}, "cases": {case_id: {"oN": [original path, "sK"]}}}.
Handle oN of a case is the original object at that path; its citable paths are cite_sets[sK].
A JSON output reference is {"kind":"json","handle":"oN","path":P,"quote":Q}:
- handle: one of THIS case's handles. Never use another case's handles.
- path: one of that handle's citable paths, or one followed by deeper segments that
  exist in the original data under it (e.g. "/value/r02/cells/c06"). "" cites the
  whole object and is offered only where the case permits citing the whole object;
  when it is not listed, cite the property that holds the matching value.
- quote: a short verbatim excerpt (a few words, or the exact number) copied from the
  cited value. It is checked against the original data; a quote that is not in the
  cited value rejects the reference.
CSV references and evidence anchor IDs are unchanged.
"""


def normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def quote_pattern(quote):
    """Whole-token match: '0.82' must not match inside '10.825'."""
    lead = r'(?<![\w.])' if re.match(r'[\w.]', quote) else ''
    tail = (r'(?![\w]|[.,]\d)' if re.search(r'\d$', quote) else r'(?![\w])' if re.search(r'\w$', quote) else '')
    return re.compile(lead + re.escape(quote) + tail)


def component_root(pointer):
    match = COMPONENT.match(pointer)
    if match: return match[0]
    parts = pointer.split('/')
    return '/'.join(parts[:3]) if len(parts) > 2 else pointer


def pointer_enums(schema):
    """Every JSON-pointer whitelist in one case schema (refs resolved)."""
    definitions = schema.get('$defs', {}); found = []
    def resolve(node, seen=()):
        while isinstance(node, dict) and '$ref' in node:
            name = node['$ref'].rsplit('/', 1)[-1]
            if name in seen: return {}
            seen = (*seen, name); node = definitions.get(name, {})
        return node
    def visit(node, seen=()):
        if isinstance(node, dict):
            if '$ref' in node:
                name = node['$ref'].rsplit('/', 1)[-1]
                if name not in seen: visit(definitions.get(name, {}), (*seen, name))
                return
            pointer = resolve(node.get('properties', {}).get('pointer'))
            if isinstance(pointer, dict) and isinstance(pointer.get('enum'), list):
                found.append([p for p in pointer['enum'] if isinstance(p, str)])
            for key, value in node.items():
                if key not in {'enum', 'const', 'default', 'examples', '$defs'}: visit(value, seen)
        elif isinstance(node, list):
            for value in node: visit(value, seen)
    visit({k: v for k, v in schema.items() if k != '$defs'})
    return found


def original_texts(data):
    """pointer -> original JSON literal text for everything the case shows."""
    from .literals import LiteralDocument, scan_document
    out = {}
    document = scan_document(data)
    if document is not None:
        return {pointer: document.literal(pointer) for pointer in document.spans}
    nodes = []
    packet = data.get('packet') if isinstance(data.get('packet'), dict) else None
    if packet and ('assertion_encoding' in packet or 'protocol_id' in packet):
        from .transport import audit_packet
        case = audit_packet(packet)
        nodes = [o.model_dump(mode='json') for o in [*case.objects, *case.relations, *case.context_headers]]
    nodes += [n for n in (data.get('components') or {}).values() if isinstance(n, dict)]
    nodes += [n for n in (data.get('context_headers') or {}).values() if isinstance(n, dict)]
    for node in nodes:
        for prop in node.get('properties', []) or []:
            if isinstance(prop, dict):
                if not (prop.get('present') and prop.get('original_ref')): continue
                root, literal = prop['original_ref']['pointer'], prop.get('value_json')
            elif isinstance(prop, list) and prop and isinstance(prop[0], str):
                if len(prop) == 3 and not prop[1]: continue
                base = node.get('original_pointer')
                if not isinstance(base, str): continue
                root, literal = base + '/' + prop[0].replace('~', '~0').replace('/', '~1'), prop[-1]
            else: continue
            if not isinstance(literal, str): continue
            try: document = LiteralDocument(literal.encode())
            except Exception: continue
            for suffix in document.spans: out[root + suffix] = document.literal(suffix)
    return out


def searchable(literal):
    """Both the decoded value and its raw JSON text, normalized."""
    forms = {normalize(literal)}
    try: value = json.loads(literal)
    except Exception: return forms
    forms.add(normalize(value if isinstance(value, str) else
                        json.dumps(value, ensure_ascii=False, separators=(', ', ': '))))
    return forms


class CaseReferences:
    def __init__(self, allowed, data, alias):
        self.alias = alias
        self.allowed = set(allowed)
        roots = sorted({component_root(p) for p in self.allowed}, key=lambda r: r.encode())
        self.handles = {'o' + str(i): root for i, root in enumerate(roots, 1)}
        self.cite = {}
        for handle, root in self.handles.items():
            paths = set()
            for pointer in self.allowed:
                if pointer == root: paths.add('')
                elif pointer.startswith(root + '/') and component_root(pointer) == root:
                    paths.add('/' + pointer[len(root) + 1:].split('/')[0])
            self.cite[handle] = sorted(paths, key=lambda p: p.encode())
        self.texts = original_texts(data) if data is not None else {}
        self.unverifiable = 0

    def table(self, sets):
        return {h: [root, sets[tuple(self.cite[h])]] for h, root in self.handles.items()}

    def text_under(self, pointer):
        if pointer in self.texts: return searchable(self.texts[pointer])
        forms = set()
        for key, literal in self.texts.items():
            if key.startswith(pointer + '/'): forms |= searchable(literal)
        return forms

    def quote_found(self, quote, pointer):
        forms = self.text_under(pointer)
        if not forms: return None
        pattern = quote_pattern(normalize(quote))
        return any(pattern.search(form) for form in forms)

    def decode(self, ref):
        handle, path, quote = ref.get('handle'), ref.get('path'), ref.get('quote')
        if set(ref) - {'kind', 'handle', 'path', 'quote'} or ref.get('kind', 'json') != 'json':
            raise ValueError('JSON output references must be {"kind":"json","handle","path","quote"} '
                             'using this case\'s response_handles; do not write output_alias or pointer')
        if handle not in self.handles:
            raise ValueError(f'Reference handle {json.dumps(handle)[:40]} is not defined for this case; '
                             f'use only this case\'s handles ({", ".join(list(self.handles)[:12])}'
                             f'{", …" if len(self.handles) > 12 else ""})')
        if not isinstance(path, str) or (path and not path.startswith('/')):
            raise ValueError(f'{handle}: path must be one of its cite entries, e.g. {self.cite[handle][:6]}')
        if not any(path == c or (c and path.startswith(c + '/')) for c in self.cite[handle]):
            if path == '':
                raise ValueError(f'{handle} ({self.handles[handle]}) cannot be cited as a whole object in this case; '
                                 f'cite the property that holds the matching value: {", ".join(self.cite[handle][:8])}')
            raise ValueError(f'{handle}: path {json.dumps(path)[:120]} is not under its citable paths '
                             f'({", ".join(json.dumps(c) for c in self.cite[handle][:8])})')
        if not isinstance(quote, str) or not normalize(quote) or len(quote) > QUOTE_MAX:
            raise ValueError(f'{handle}{path}: quote must be a short non-empty verbatim excerpt of the cited value')
        pointer = self.handles[handle] + path
        found = self.quote_found(quote, pointer)
        if found is None:
            self.unverifiable += 1
        elif not found:
            elsewhere = [h for h, root in self.handles.items() if h != handle and self.quote_found(quote, root)]
            hint = (f' It appears under {", ".join(elsewhere[:3])}; check that you cited the intended handle.'
                    if 0 < len(elsewhere) <= 3 else '')
            raise ValueError(f'Quote {json.dumps(quote, ensure_ascii=False)[:80]} is not in {handle}{path} '
                             f'({pointer}).{hint} Quote a few exact words or the exact number from the cited value.')
        return {'kind': 'json', 'output_alias': self.alias, 'pointer': pointer}


class ReferenceCodec:
    """Built per batch request from the canonical batch schema and its payload."""

    def __init__(self, schema, payload):
        from .case_contracts import case_schema, unpack_case
        from .contracts import MatchResponse, JudgeResponse
        response_type = MatchResponse if payload.get('original_operation') == 'source_match' else JudgeResponse
        self.cases = {}; self.order = []
        for case in payload['cases']:
            data = unpack_case(payload, case)
            aliases = case['payload'].get('authoritative_evidence', {}).get('shared_source_anchor_refs', [])
            allowed = set().union(*map(set, pointer_enums(case_schema(response_type, data, aliases)) or [[]]))
            alias = data.get('output_alias') or (data.get('packet') or {}).get('output_alias')
            self.cases[case['case_id']] = CaseReferences(allowed, data, alias)
            self.order.append(case['case_id'])
        self.schema = self.contract(schema)

    def contract(self, schema):
        """Model-facing schema: every canonical JSON ref becomes a handle ref."""
        result = deepcopy(schema)
        for key in (MARKER, 'x-claims-compact-pointer-generation', 'x-claims-budgeted-json-object', 'x-claims-cache-layout'):
            result.pop(key, None)
        def handle_ref(case_id):
            refs = self.cases[case_id]
            return {'type': 'object', 'title': 'HandleRef', 'additionalProperties': False,
                    'required': ['kind', 'handle', 'path', 'quote'],
                    'properties': {'kind': {'type': 'string', 'const': 'json'},
                                   'handle': ({'type': 'string', 'enum': list(refs.handles)} if len(refs.handles) <= 64
                                              else {'type': 'string', 'pattern': '^o[1-9][0-9]*$'}),
                                   'path': {'type': 'string'},
                                   'quote': {'type': 'string', 'minLength': 1, 'maxLength': QUOTE_MAX}}}
        def is_json_ref(node):
            props = node.get('properties') if isinstance(node, dict) else None
            return (isinstance(props, dict) and 'pointer' in props and isinstance(props.get('kind'), dict)
                    and props['kind'].get('const') == 'json')
        def convert(node, case_id):
            if isinstance(node, list): return [convert(v, case_id) for v in node]
            if not isinstance(node, dict): return node
            if is_json_ref(node) and self.cases[case_id].handles: return handle_ref(case_id)
            return {k: v if k in {'enum', 'const', 'default', 'examples'} else convert(v, case_id)
                    for k, v in node.items()}
        definitions = result.get('$defs', {})
        for name in list(definitions):
            match = re.match(r'Case(\d+)_', name)
            if match and int(match[1]) < len(self.order):
                definitions[name] = convert(definitions[name], self.order[int(match[1])])
        items = result['properties']['items']['properties']
        for case_id in list(items):
            items[case_id] = convert(items[case_id], case_id)
        reachable = set()
        def refs(node):
            if isinstance(node, dict):
                if '$ref' in node:
                    name = node['$ref'].rsplit('/', 1)[-1]
                    if name not in reachable and name in definitions:
                        reachable.add(name); refs(definitions[name])
                for key, value in node.items():
                    if key not in {'$defs', 'enum', 'const', 'default', 'examples'}: refs(value)
            elif isinstance(node, list):
                for value in node: refs(value)
        refs({k: v for k, v in result.items() if k != '$defs'})
        if definitions: result['$defs'] = {k: v for k, v in definitions.items() if k in reachable}
        return result

    def display(self):
        """Each distinct citable-path list is written once per request."""
        from collections import Counter
        counts = Counter(tuple(c) for refs in self.cases.values() for c in refs.cite.values())
        sets = {cite: 's' + str(i) for i, (cite, _) in enumerate(counts.most_common(), 1)}
        return {'cite_sets': {name: list(cite) for cite, name in sets.items()},
                'cases': {case_id: refs.table(sets) for case_id, refs in self.cases.items()}}

    def decode_case(self, case_id, value):
        refs = self.cases[case_id]
        def walk(node):
            if isinstance(node, list): return [walk(v) for v in node]
            if not isinstance(node, dict): return node
            if 'handle' in node or ('pointer' in node and node.get('kind', 'json') == 'json'
                                    and set(node) <= {'kind', 'output_alias', 'pointer', 'handle', 'path', 'quote'}):
                return refs.decode(node)
            return {k: walk(v) for k, v in node.items()}
        try:
            return walk(value)
        except ValueError as exc:
            return {ERROR_KEY: str(exc)[:600]}

    def decode(self, result):
        """Wire envelope -> canonical keyed envelope; per-case errors stay per case."""
        items = result.get('items') if isinstance(result, dict) else None
        if not isinstance(items, dict): return result
        return {**result, 'items': {key: self.decode_case(key, value) if key in self.cases else value
                                    for key, value in items.items()}}

    def unverifiable(self):
        return sum(refs.unverifiable for refs in self.cases.values())


def reference_error(raw):
    """The decode rejection carried by a case result, if any."""
    try: value = json.loads(raw) if isinstance(raw, str) else raw
    except Exception: return None
    return value.get(ERROR_KEY) if isinstance(value, dict) else None
