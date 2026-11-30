"""Replay up to three saved rejected source requests in an isolated diagnostic.

The evidence database is read-only. No heads, clocks, scores, or competition
services are changed. Summaries contain hashes and counts; private text stays
in the specified local trace directory and is sent only to its original model.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sqlite3

from validator.scientific_result_v1.source_tasks.contracts import SourceTaskBatch, SourceTile
from validator.scientific_result_v1.source_tasks.runtime import SourceTaskRuntime
from validator.scientific_result_v1.source_tasks.source import validate_card_batch
from validator.scientific_result_v1.source_tasks.store import canonical, sha


OPERATIONS = ('source_card', 'source_card_consolidate', 'source_card_atomize')


def saved_requests(database):
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as c:
        rows = c.execute("SELECT blobs.data FROM heads JOIN blobs ON heads.sha=blobs.sha "
                         "WHERE heads.key LIKE 'model-completion:%' ORDER BY heads.key")
        selected = {}
        for row in rows:
            completion = json.loads(row[0])
            if 'invalid_parameter_error' not in (completion.get('error') or ''):
                continue
            receipt = completion['receipt']
            digest = receipt['request']['sha256']
            raw = c.execute('SELECT data FROM blobs WHERE sha=?', (digest,)).fetchone()
            if raw is None:
                raise ValueError('Saved request missing from local journal')
            if sha(raw[0]) != digest:
                raise ValueError('Saved request hash mismatch')
            request = json.loads(raw[0])
            operation = request['operation']
            if operation not in OPERATIONS or operation in selected:
                continue
            if request['route']['model'].removeprefix('openrouter/') != 'qwen/qwen3.8-flash':
                continue
            selected[operation] = (digest, request)
            if len(selected) == len(OPERATIONS):
                break
    return list(selected.values())


def replay(database, output, *, key=None, adapter_file=None, dry_run=False):
    runtime_class = SourceTaskRuntime
    if adapter_file:
        name = 'validator.scientific_result_v1.source_tasks._isolated_adapter_replay'
        spec = importlib.util.spec_from_file_location(name, adapter_file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        runtime_class = module.SourceTaskRuntime
    requests = saved_requests(database)
    reports = []
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    for digest, request in requests:
        report = {'request_sha256': digest, 'operation': request['operation'],
                  'model': request['route']['model'], 'dry_run': dry_run,
                  'adapter_sha256': sha(Path(adapter_file or __import__(runtime_class.__module__, fromlist=['x']).__file__).read_bytes())}
        if not dry_run:
            runtime = runtime_class(model=request['route']['model'], api_key=key, reasoning_effort='none')
            phase = 'generation_and_canonical_schema'
            try:
                payload = {**request['payload'], 'stage_schema': request['stage_schema']}
                answer = runtime.generate(instructions=request['instructions'], payload=payload,
                    output_dir=output / digest, stage='isolated-' + request['operation'])
                phase = 'source_ownership_and_preservation'
                batch = SourceTaskBatch.model_validate(answer, strict=True)
                data = request['payload']
                validate_card_batch(batch, SourceTile.model_validate(data['tile'], strict=True),
                    [a['anchor_id'] for a in data['authoritative_evidence']['anchors']],
                    data.get('required_preserved_evidence_anchor_ids', []))
                report.update(passed=True, outcome=batch.outcome, cards=len(batch.cards),
                              requirements=sum(len(card.requirements) for card in batch.cards))
            except Exception as exc:
                # Provider traces retain details locally; avoid emitting source
                # text embedded in validation exception messages to stdout.
                report.update(passed=False, phase=phase, error_type=type(exc).__name__)
            report['usage'] = [{key: value for key, value in record.items()
                                if key in {'provider', 'provider_request_id', 'usage', 'elapsed_seconds', 'event'}}
                               for record in runtime.usage]
        reports.append(report)
        (output / 'summary.json').write_bytes(canonical(reports))
        print(json.dumps(report), flush=True)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--adapter-file', type=Path)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    key = os.environ.get('CLAIMS_SCIENTIFIC_SOURCE_READER_API_KEY') or os.environ.get('OPENROUTER_API_KEY')
    if not args.dry_run and not key:
        parser.error('Existing source-reader API key is required')
    replay(args.journal, args.output_dir, key=key, adapter_file=args.adapter_file, dry_run=args.dry_run)


if __name__ == '__main__':
    main()
