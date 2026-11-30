"""Compare DSPy JSON transports on saved, previously authorized source requests.

No response repair, provider pinning or retries. This read-only replay does not
reuse scientific scores or modify the original journal. Private mainnet inputs
require separate explicit authorization; the default test data is public Shukla.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3

import jsonschema

from validator.scientific_result_v1.source_tasks.runtime import (
    SourceTaskRuntime, StrictAdapter, SourceContractAdapter, ObjectContractAdapter,
)
from validator.scientific_result_v1.source_tasks.store import canonical, sha
from validator.scientific_result_v1.source_tasks.errors import safe_message


OPERATIONS = ('source_card_review', 'source_match', 'secondary')


def select_requests(database):
    selected = {}
    with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True) as c:
        for (raw,) in c.execute("SELECT b.data FROM heads h JOIN blobs b ON b.sha=h.sha "
                                "WHERE h.key LIKE 'model-completion:%' ORDER BY h.key"):
            completion = json.loads(raw)
            if completion['usage']['model'].removeprefix('openrouter/') != 'deepseek/deepseek-v4-flash-0731':
                continue
            digest = completion['receipt']['request']['sha256']
            row = c.execute('SELECT data FROM blobs WHERE sha=?', (digest,)).fetchone()
            if row is None or sha(row[0]) != digest:
                raise ValueError('Saved request missing or changed')
            request = json.loads(row[0]); operation = request['operation']
            if operation in OPERATIONS and operation not in selected:
                selected[operation] = (digest, request)
    if set(selected) != set(OPERATIONS):
        raise ValueError('Need saved source review, matching and scientific review requests')
    return [selected[name] for name in OPERATIONS]


class ProbeRuntime(SourceTaskRuntime):
    transport = 'json_schema'

    def create_adapter(self, schema):
        if self.transport == 'json_object':
            return ObjectContractAdapter(schema)
        if schema.get('title') in {'SourceTaskBatch', 'SourceReviewResponse'}:
            return SourceContractAdapter(schema)
        class ValidatedSchemaAdapter(StrictAdapter):
            def parse(self, signature, completion):
                from validator.scientific_result_v1.sources import strict_json
                jsonschema.validate(strict_json(completion), self.schema)
                return super().parse(signature, completion)
        return ValidatedSchemaAdapter(schema)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--env-file', type=Path)
    parser.add_argument('--repeat', type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 3:
        parser.error('Use one to three repetitions per request/transport')
    from dotenv import dotenv_values
    values = dotenv_values(args.env_file) if args.env_file else os.environ
    key = values.get('OPENROUTER_API_KEY')
    if not key:
        parser.error('OPENROUTER_API_KEY is required')
    requests = select_requests(args.journal)
    args.output.mkdir(parents=True, exist_ok=True)
    reports = []
    for digest, request in requests:
        for repeat in range(args.repeat):
            # Alternate order to avoid always favoring the warm-cache arm.
            for transport in (('json_schema', 'json_object') if repeat % 2 == 0 else ('json_object', 'json_schema')):
                runtime = ProbeRuntime(model=request['route']['model'], api_key=key, reasoning_effort='none')
                runtime.transport = transport
                name = request['operation'] + '-' + transport + '-' + str(repeat + 1)
                report = {'request_sha256': digest, 'operation': request['operation'], 'transport': transport,
                          'repeat': repeat + 1, 'passed': False}
                try:
                    result = runtime.generate(instructions=request['instructions'],
                        payload={**request['payload'], 'stage_schema': request['stage_schema']},
                        output_dir=args.output / name, stage='json-transport-probe')
                    # Wire keyed objects have already been decoded by the adapter.
                    # Canonical Pydantic validation must still succeed.
                    from validator.scientific_result_v1.source_tasks.contracts import SourceReviewResponse, MatchResponse, JudgeResponse
                    contract = {'source_card_review': SourceReviewResponse,
                                'source_match': MatchResponse, 'secondary': JudgeResponse}[request['operation']]
                    contract.model_validate(result, strict=True)
                    report['passed'] = True
                except Exception as exc:
                    report.update(error_type=type(exc).__name__, error=safe_message(exc, [key])[:2000])
                report['usage'] = runtime.usage
                reports.append(report)
                (args.output / 'summary.json').write_bytes(canonical(reports))
                print(json.dumps({k: v for k, v in report.items() if k != 'usage'}), flush=True)
    return reports


if __name__ == '__main__':
    main()
