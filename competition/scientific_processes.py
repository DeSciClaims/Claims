"""Isolate complete paper judging in fresh interpreters, never fork SDK threads.

Only frozen identifiers cross stdin. Children fetch the original saved inputs
and use the native scorer, attempt ledger and host-wide request gate. Waiting
for a process slot happens before any model request deadline starts.
"""
from pathlib import Path
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

KIND = 'claims_scientific_paper_process_v1'
FIELDS = {'kind', 'request_id', 'round_id', 'stage', 'paper_id', 'backend_url',
          'configuration_sha256', 'rules_revision'}


def validate_request(value):
    if not isinstance(value, dict) or set(value) != FIELDS or value['kind'] != KIND:
        raise ValueError('Invalid paper-process request')
    for key in ('round_id', 'paper_id'):
        if (not isinstance(value[key], str) or not 1 <= len(value[key]) <= 512
                or any(ord(c) < 32 for c in value[key])):
            raise ValueError('Invalid paper-process identity')
    if (value['stage'] not in {'prescreen', 'screen', 'final', 'week_one', 'rerun'}
            or type(value['rules_revision']) is not int or value['rules_revision'] < 1
            or not isinstance(value['request_id'], str)
            or not re.fullmatch('[0-9a-f]{32}', value['request_id'])
            or not isinstance(value['configuration_sha256'], str)
            or not re.fullmatch('[0-9a-f]{64}', value['configuration_sha256'])):
        raise ValueError('Invalid paper-process frozen binding')
    if not isinstance(value['backend_url'], str):
        raise ValueError('Invalid paper-process backend')
    url = urlsplit(value['backend_url'])
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or (url.scheme != 'https' and not (
                url.scheme == 'http' and url.hostname in {'127.0.0.1', 'localhost', '::1'}))):
        raise ValueError('Paper-process backend must be credential-free HTTPS')
    return value


class PaperProcessError(RuntimeError):
    """An evaluator process failed; never turn this into a miner fault."""


class ScientificPaperProcesses:
    def __init__(self, *, round_id, configuration_sha256, rules_revision,
                 backend_url, workers, evidence_root, command=None):
        if type(workers) is not int or not 1 <= workers <= 8:
            raise ValueError('Scientific process workers must be between one and eight')
        self.binding = dict(round_id=round_id, configuration_sha256=configuration_sha256,
                            rules_revision=rules_revision, backend_url=backend_url)
        validate_request(dict(kind=KIND, request_id='0'*32, stage='screen',
                              paper_id='preflight', **self.binding))
        self.slots = threading.BoundedSemaphore(workers)
        self.directory = Path(evidence_root) / 'paper-processes'
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        root = Path(__file__).resolve().parents[1]
        bootstrap = ('import sys; sys.path.insert(0, '+repr(str(root))+'); '
                     'from competition.scientific_process_worker import main; '
                     'raise SystemExit(main())')
        # An explicit command is useful for offline transport tests. Production
        # factory always selects this fixed, repository-owned worker entry point.
        self.command = command or [sys.executable, '-I', '-c', bootstrap]
        self.log_lock = threading.Lock()

    def _event(self, request, **value):
        event = dict(time=time.time(), request_id=request['request_id'],
                     round_id=request['round_id'], stage=request['stage'],
                     paper_id=request['paper_id'], **value)
        with self.log_lock:
            with (self.directory/'events.jsonl').open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(event, separators=(',', ':'))+'\n')

    def __call__(self, *, round_id, stage, paper_id,
                 expected_configuration_sha256, expected_rules_revision):
        if (round_id != self.binding['round_id']
                or expected_configuration_sha256 != self.binding['configuration_sha256']
                or expected_rules_revision != self.binding['rules_revision']):
            raise ValueError('Process scorer differs from the frozen controller')
        request = validate_request(dict(kind=KIND, request_id=uuid4().hex,
                                       stage=stage, paper_id=paper_id, **self.binding))
        queued = time.monotonic()
        self._event(request, event='queued')
        with self.slots:
            started = time.monotonic()
            log = self.directory/(request['request_id']+'.stderr.log')
            descriptor = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'wb') as stderr:
                # DSPy initializes a disk cache even though these LMs disable
                # response caching. Keep its SQLite files process-local too.
                cache=self.directory/'sdk-cache'/request['request_id']
                cache.mkdir(parents=True,exist_ok=True,mode=0o700)
                environment={**os.environ,'DSPY_CACHEDIR':str(cache)}
                process = subprocess.Popen(self.command, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=stderr, close_fds=True,env=environment)
                self._event(request, event='started', pid=process.pid,
                            queue_seconds=started-queued)
                # No new paper-level deadline. Native bounded model calls and
                # immutable attempt accounting still run inside the child.
                output, _ = process.communicate(json.dumps(request).encode()+b'\n')
            try:
                if process.returncode != 0 or len(output) > 1_000_000:
                    raise PaperProcessError('Scientific child exited without a valid result')
                envelope = json.loads(output)
                if (not isinstance(envelope, dict)
                        or set(envelope) != {'kind', 'request_id', 'pid', 'result', 'timings'}
                        or envelope['kind'] != KIND or envelope['request_id'] != request['request_id']
                        or envelope['pid'] != process.pid
                        or not isinstance(envelope['result'], dict)
                        or not isinstance(envelope['result'].get('status'), str)):
                    raise PaperProcessError('Scientific child result binding differs')
                timings=envelope['timings']
                if (not isinstance(timings,dict)
                    or set(timings)!={'sdk_initialization_seconds','scoring_seconds'}
                    or any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in timings.values())):
                    raise PaperProcessError('Scientific child timings are invalid')
            except (ValueError, PaperProcessError):
                self._event(request, event='process_failed', pid=process.pid,
                            elapsed_seconds=time.monotonic()-started)
                # Retain private stderr on the trusted host; never expose its
                # source/provider content or fabricate a zero score here.
                raise PaperProcessError('Scientific evaluator process failed; retained diagnostics') from None
            self._event(request, event='finished', pid=process.pid,
                        elapsed_seconds=time.monotonic()-started,
                        **timings,
                        status=envelope['result']['status'])
            return envelope['result']
