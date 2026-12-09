"""Matching over bounded chunks of the complete original JSON.

A whole-package scan larger than the profile's chunk size is split into
disjoint original subtrees, packed in document order. By default every chunk
is inspected in parallel. With scan_chunk_early_stop, chunks run best-ranked
first in waves of 1, 2, 4, ... and later waves ask only for requirements still
without a witness; the search stops once every requirement has one. Absence
and omission are certified only after every chunk answered; full_search=True
scans every chunk for every requirement (used once a judge claims an omission).
"""
from .contracts import MatchResponse, MatchResult, RequirementMatch, SearchCoverage
from .literals import escape
from .operations import Hold
from .store import canonical, sha

SCOPE = 'ORIGINAL_JSON_CHUNK'
INSTRUCTIONS = (
    'This case shows ONE chunk of the complete original extraction JSON: original_json_excerpts maps each '
    'original pointer to the exact original JSON at that pointer. The other chunks are inspected in separate '
    'cases, so report only correspondences found in this chunk and leave a requirement empty when this chunk '
    'holds nothing for it. context_headers are partial identity context from other chunks; they cannot be '
    'cited. The candidate hints only order the search; they never restrict it. Compare every authored '
    'requirement, including its qualifications, with the original submitted information. This is '
    'correspondence, not a source-truth judgment: the scientific judge separately checks the original paper. '
    'Do not require omitted raw source evidence in this retrieval step. To certify full inspection of this '
    'chunk, inspected_component_ids may be the exact full ID list OR the object {"manifest_sha256": '
    'inspection_manifest_sha256}. Only certify that manifest after inspecting every excerpt and computed '
    'closure view in this chunk; otherwise return LOOKUP_UNRESOLVED. Never invent a match.')


def whole_size(index):
    return len(index.doc.text) + sum(len(canonical(c.model_dump(mode='json'))) for c in index.closures)


def units(doc, limit):
    """Disjoint original subtrees in document order; an oversize subtree is split into its children."""
    out = []
    def visit(pointer, node):
        a, b = doc.spans[pointer]
        if b - a <= limit or not isinstance(node, (dict, list)) or not node:
            out.append(pointer); return
        for key, value in (node.items() if isinstance(node, dict) else enumerate(node)):
            visit(pointer + '/' + escape(key), value)
    if not isinstance(doc.value, dict):
        return ['']
    for key, value in doc.value.items():
        if isinstance(value, list) and value:
            for i, item in enumerate(value): visit('/' + escape(key) + '/' + str(i), item)
        else:
            visit('/' + escape(key), value)
    return out


def under(pointer, root):
    return pointer == root or pointer.startswith(root + '/')


IDENTITY = frozenset({'id', 'title', 'name', 'question', 'investigation', 'group_id', 'field', 'field_group',
                      'label', 'field_path', 'parent_field_id'})


def headers(index, keys, roots, budget):
    """Identity-only headers for objects outside this chunk, capped at budget bytes in a fixed order.

    Full headers repeat field values from other chunks and could exceed the chunk itself; headers are
    partial and uncitable, so trimming them never changes what a chunk can certify.
    """
    out, size = {}, 0
    for key, header in index.match_context(keys).items():
        if any(under(header['original_ref']['pointer'], u) for u in roots): continue
        header = dict(header, properties=[p for p in header['properties'] if p['name'] in IDENTITY])
        n = len(canonical(header))
        if size + n > budget: break
        out[key] = header; size += n
    return out


def plan(index, limit):
    """Deterministic for one document and limit, so identical chunks are shared and cached."""
    cache = index.__dict__.setdefault('_scan_chunks', {})
    if limit in cache: return cache[limit]
    doc = index.doc
    closures = [(c.original_ref.pointer, c.model_dump(mode='json')) for c in index.closures]
    chunks, current, size = [], [], 0
    for unit in units(doc, limit):
        a, b = doc.spans[unit]
        n = b - a + sum(len(canonical(view)) for pointer, view in closures if under(pointer, unit))
        if current and size + n > limit:
            chunks.append(current); current, size = [], 0
        current.append(unit); size += n
    if current: chunks.append(current)
    owned = [dict(units=c, components=[], closures=[view for pointer, view in closures if any(under(pointer, u) for u in c)])
             for c in chunks]
    for key in sorted(index.components, key=lambda s: s.encode()):
        home = next((c for c in owned if any(under(key, u) for u in c['units'])), None)
        # A split oversize component is inspected with its first piece.
        home = home or next((c for c in owned if any(under(u, key) for u in c['units'])), None)
        if home is None: raise ValueError('Original component outside every scan chunk')
        home['components'].append(key)
    cache[limit] = owned
    return owned


def chunked_match(index, task, ops, role, hints, required, limit, full_search=False):
    from concurrent.futures import ThreadPoolExecutor
    from .diagnostic_dispatch import worker_limit
    chunks = plan(index, limit)
    original_properties = {p.original_ref.pointer for o in [*index.objects, *index.relations]
                           for p in o.properties if p.present}

    def scan(item):
        (ordinal, chunk), local, required = item
        keys, roots = chunk['components'], chunk['units']
        data = dict(task=task.model_dump(mode='json'), output_alias=index.alias, scan_scope=SCOPE,
            scan_chunk=dict(ordinal=ordinal, count=len(chunks)),
            original_json_excerpts={u: index.doc.literal(u) for u in roots},
            computed_closure_views=chunk['closures'],
            context_headers_are_partial=True, context_headers=headers(index, keys, roots, limit // 4),
            inspection_component_ids=keys, inspection_manifest_sha256=sha(canonical(keys)),
            required_requirement_ids=required, candidate_hints=[k for k in hints if k in set(keys)],
            retrieval_instructions=INSTRUCTIONS)

        def validate(response):
            if response.task_id != task.task_id or response.output_alias != index.alias:
                raise ValueError('Wrong budgeted matching identity')
            if len(response.inspected_component_ids) != len(keys) or set(response.inspected_component_ids) != set(keys):
                raise ValueError('Chunk inspection changed')
            requirements = [r.requirement_id for r in response.matches]
            if len(requirements) != len(set(requirements)) or set(requirements) != set(required):
                raise ValueError('Every source requirement needs a correspondence or explicit empty result')
            for match in response.matches:
                for ref in match.output_refs:
                    index.resolve(ref)
                    if ref.kind != 'json' or not any(under(ref.pointer, u) for u in roots):
                        raise ValueError('Match points outside this original JSON chunk')
                    if task.scope_kind == 'SOURCE_CONTEXT' and ref.pointer in index.components and ref.pointer not in original_properties:
                        raise ValueError('Context correspondence must cite original properties, not complete object/closure roots')
            assigned = [r for m in response.matches for r in m.output_refs]
            if response.state == 'ABSENT' and assigned: raise ValueError('ABSENT correspondence cannot have matched references')
            if response.state in {'MATCHED', 'AMBIGUOUS'} and not assigned: raise ValueError('Matched correspondence needs requirement references')

        return local.request(role, 'source_match', data, MatchResponse, validate=validate)

    def run(batch, open_ids):
        parallel = hasattr(ops, 'scoped') and len(batch) > 1
        children = [ops.scoped() for _ in batch] if parallel else [ops] * len(batch)
        work = [(item, local, open_ids) for item, local in zip(batch, children)]
        try:
            if parallel:
                with ThreadPoolExecutor(max_workers=worker_limit(ops, nested=True)) as executor:
                    return list(executor.map(scan, work))
            return [scan(item) for item in work]
        finally:
            if parallel:
                # Keep every paid run in the ledger even if another chunk failed.
                for local in children:
                    ops.used.extend(local.used); ops.run_refs.extend(local.run_refs)
                    ops.packet_refs.extend(local.packet_refs); ops.response_refs.update(local.response_refs)

    # full_search=True finishes a search that early stop would end: every chunk, every requirement.
    early = bool(ops.budgeted_profile.get('scan_chunk_early_stop')) and not full_search
    numbered = list(enumerate(chunks, 1))
    if early:
        # Best-ranked chunks first: exact source hits and ranked candidates lead.
        position = {key: i for i, key in reversed(list(enumerate(hints)))}
        best = lambda chunk: min((position[k] for k in chunk['components'] if k in position), default=len(hints))
        numbered.sort(key=lambda item: (best(item[1]), item[0]))
    matches = {key: [] for key in required}; scanned = []; responses = []
    wave = 1
    while len(scanned) < len(numbered):
        batch = numbered[len(scanned):len(scanned) + (wave if early else len(numbered))]
        open_ids = [key for key in required if not matches[key]] if early else required
        answers = run(batch, open_ids)
        if any(r.state == 'LOOKUP_UNRESOLVED' for r in answers):
            raise Hold('EVALUATOR', 'A chunk of the complete original JSON was not resolved; no exhaustive omission claim')
        for response in answers:
            for m in response.matches: matches[m.requirement_id].extend(m.output_refs)
        scanned += [chunk for _, chunk in batch]; responses += answers; wave *= 2
        # A positive witness for every requirement ends the search; absence still needs every chunk.
        if early and all(matches.values()): break
    unique = lambda refs: list({canonical(r): r for r in refs}.values())
    candidates = unique([r for refs in matches.values() for r in refs])
    available = sorted(index.components, key=lambda s: s.encode())
    inspected = sorted((k for c in scanned for k in c['components']), key=lambda s: s.encode())
    complete = len(scanned) == len(chunks)
    if complete and inspected != available: raise ValueError('Scan chunks do not cover the complete original index')
    ambiguous = any(r.state == 'AMBIGUOUS' for r in responses)
    return MatchResult(task_id=task.task_id, output_alias=index.alias,
        state=('AMBIGUOUS' if ambiguous else 'MATCHED') if candidates else 'ABSENT',
        matches=[RequirementMatch(requirement_id=k, output_refs=unique(v)) for k, v in matches.items()],
        candidate_refs=candidates, coverage=SearchCoverage(index_sha256=index.sha256,
            available_component_ids=ops.store.put(available), inspected_component_ids=ops.store.put(inspected),
            available_components=len(available), inspected_components=len(inspected), exhaustive_fallback_completed=complete),
        explanation=('Complete original JSON and computed closures inspected in ' + str(len(chunks)) +
            ' bounded chunks against the authored requirements.') if complete else
            ('Every requirement has an original witness in the ' + str(len(scanned)) + ' best-ranked of ' + str(len(chunks)) +
             ' bounded chunks; the search stopped there, so no omission is certified.'))
