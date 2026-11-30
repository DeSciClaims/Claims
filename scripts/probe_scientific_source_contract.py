"""One-factor DSPy source-contract probes using synthetic, nonprivate evidence.

No provider pinning, transport retries, or repairs of invalid model answers.
These diagnostics do not change competition configuration or published scores.
"""
import argparse
import copy
import json
import os
from pathlib import Path

import jsonschema

from validator.scientific_result_v1.source_tasks.contracts import SourceTaskBatch
from validator.scientific_result_v1.source_tasks.errors import safe_message
from validator.scientific_result_v1.source_tasks.operations import ROOT, SCOPE_OVERRIDE
from validator.scientific_result_v1.source_tasks.response_schema import response_schema, compact_schema
from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime, StrictAdapter, BudgetedObjectAdapter
from validator.scientific_result_v1.source_tasks.store import canonical, sha


VARIANTS = ('original', 'without_outcome_branches', 'without_constants',
            'without_outcome_branches_or_constants', 'json_object', 'portable_source_contract')


class OriginalTransportRuntime(SourceTaskRuntime):
    """Keep the control arm unchanged when the production adapter is fixed."""
    def create_adapter(self, schema):
        return BudgetedObjectAdapter(schema) if schema.get('x-claims-budgeted-json-object') else StrictAdapter(schema)


def probe_runtime(variant, **kwargs):
    cls = SourceTaskRuntime if variant == 'portable_source_contract' else OriginalTransportRuntime
    return cls(**kwargs)


def generation_schema(schema, variant):
    if variant not in VARIANTS:
        raise ValueError('Unknown contract probe variant')
    result = copy.deepcopy(schema)
    if variant in {'without_outcome_branches', 'without_outcome_branches_or_constants'}:
        # The common object properties remain; only redundant conditional
        # branches are removed for this controlled transport experiment.
        result.pop('anyOf', None)
    if variant in {'without_constants', 'without_outcome_branches_or_constants'}:
        def walk(node):
            if isinstance(node, list):
                return [walk(value) for value in node]
            if not isinstance(node, dict):
                return node
            value = {key: copy.deepcopy(item) if key in {'const', 'enum', 'default', 'examples'}
                     else walk(item) for key, item in node.items()}
            if 'const' in value:
                value['enum'] = [value.pop('const')]
            return value
        result = walk(result)
    if variant == 'json_object':
        result['x-claims-budgeted-json-object'] = True
    return result


def fixture():
    data = {
        'tile_id': 'synthetic-tile-1',
        'authoritative_evidence': {'anchors': [{
            'anchor_id': 'synthetic-text-1', 'document_uid': 'synthetic-paper',
            'source_sha256': sha(b'synthetic nonprivate paper'),
            'exact_text': ('A randomized experiment included 40 adults. After 6 weeks, '
                           'mean systolic blood pressure was 120 mmHg in the treatment '
                           'group and 130 mmHg in the control group, with 20 adults '
                           'in each group. Both values are unadjusted arithmetic means.')}]},
        'task_instructions': 'Construct one scientific-result card from the supplied source only.',
    }
    instructions = '\n'.join((ROOT / name).read_text() for name in
                             ('criteria.txt', 'system.txt', 'source_card.txt')) + '\n' + SCOPE_OVERRIDE
    instructions += ('\nReturn exactly one JSON object matching the supplied response contract. '
                     'Use every binding ID exactly. No Markdown or trailing prose.')
    return instructions, data


def run(*, model, key, output, variants, repeat=1):
    instructions, data = fixture()
    original = compact_schema(response_schema(SourceTaskBatch, data))
    output.mkdir(parents=True, exist_ok=True)
    (output / 'canonical-contract.json').write_bytes(canonical(original))
    reports = []
    for variant in variants:
        schema = generation_schema(original, variant)
        for ordinal in range(1, repeat + 1):
            runtime = probe_runtime(variant, model=model, api_key=key, reasoning_effort='none')
            directory = output / (variant + '-' + str(ordinal))
            payload = {**data, 'stage_schema': schema}
            directory.mkdir(parents=True, exist_ok=True)
            (directory / 'input.json').write_bytes(canonical({'instructions': instructions, 'payload': payload}))
            report = {'model': model, 'variant': variant, 'ordinal': ordinal,
                      'canonical_contract_sha256': sha(canonical(original)),
                      'generation_schema_sha256': sha(canonical(schema)), 'passed': False}
            try:
                answer = runtime.generate(instructions=instructions, payload=payload,
                                          output_dir=directory, stage='source-contract-probe')
                # Generation may use a more portable shape. Acceptance always
                # uses the complete original schema plus Pydantic invariants.
                jsonschema.validate(answer, original)
                SourceTaskBatch.model_validate(answer, strict=True)
                (directory / 'validated-answer.json').write_bytes(canonical(answer))
                report['passed'] = True
            except Exception as exc:
                report.update(error_type=type(exc).__name__, error=safe_message(exc, [key])[:4000])
            report['usage'] = runtime.usage
            reports.append(report)
            (output / 'summary.json').write_text(json.dumps(reports, indent=2))
            print(json.dumps(report), flush=True)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--model', default='qwen/qwen3.8-flash')
    parser.add_argument('--variant', action='append', choices=VARIANTS)
    parser.add_argument('--repeat', type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be positive')
    if args.env_file:
        from dotenv import dotenv_values
        values = dotenv_values(args.env_file)
    else:
        values = os.environ
    key = values.get('OPENROUTER_API_KEY')
    if not key:
        parser.error('OPENROUTER_API_KEY is required')
    run(model=args.model, key=key, output=args.output_dir,
        variants=args.variant or ['original', 'json_object'], repeat=args.repeat)


if __name__ == '__main__':
    main()
