# Process-isolated scientific judging

This optional mode gives each active paper its own Python interpreter, SDK clients,
and asynchronous I/O loop. It addresses contention when many judge calls share one
controller process. Models, scientific prompts, sampling, retries and Q scoring use
the existing implementation.

```mermaid
flowchart TD
  A[Controller: choose ready papers] --> B[Bounded process admission]
  B --> C[Paper process: its own SDK and I/O loop]
  C --> D[Read saved sources, miner outputs and completed judgments]
  D --> E[Existing shared request gate across all processes]
  E --> F[Existing independent judge roles and models]
  F --> G[Persist native receipts and paper scores]
  G --> H[Controller: stage results, advancement and publication]
```

The controller sends only the round, stage, paper and frozen policy identifiers to
the child. Credentials remain in the existing trusted service environment. The
child fetches the original inputs from the backend; it does not execute miners or
advance stages. A fresh interpreter avoids inheriting live threads, sockets or SDK
locks from the controller.

Completed judgments and model attempts remain in the existing evidence store.
The native scorer handles cached results and interrupted work. A child crash is an
evaluator error: the process wrapper does not manufacture a miner score or retry
the paper automatically. Process diagnostics remain private on the trusted host.

Process admission waits before any model-call deadline starts. All children still
share the same host-wide request gate; adding processes does not multiply the
approved LLM concurrency. Each paper keeps its configured output concurrency.

## Activation

The default remains the existing threaded mode. An approved, hash-pinned operational
deployment record must add `scoring_processes` to `runtime_settings`, for example:

```json
{
  "scoring_max_workers": 20,
  "scoring_processes": 4,
  "max_submissions_per_paper": 4,
  "shared_max_llm_requests": 128
}
```

This example admits four paper processes; other ready papers wait in the controller.
The process count must be between one and eight and cannot exceed the paper-worker
limit. The deployment must attest the changed source files and implementation hash
using the existing operational-runtime mechanism. An environment flag alone cannot
enable this mode.

Use a graceful service stop with `KillSignal=SIGINT` and `TimeoutStopSec=infinity`.
Children defer service-stop signals while saving their judgments; the controller
drains active scoring before exiting. Do not force-kill the process group during a
configuration change.

## Qualification before production

Offline tests cover independent child processes and I/O loops, bounded paper and
host-wide request admission, native scorer delegation, stale-policy rejection,
crashes, retained private diagnostics, graceful service signals, and identical real
DSPy/LiteLLM HTTP bodies against a local mock server.

Live performance remains a separate qualification step. Compare representative
saved papers in an isolated diagnostic assessment, holding source data, miners,
models, prompts and scientific policy constant. Measure resolved checks per minute,
timeouts, C/T/P completion, cost, CPU and memory. SDK initialization and model-call
time must be reported separately. Four processes are a starting configuration,
not a measured throughput guarantee.

Do not activate this mode on an in-progress assessment until that comparison
demonstrates an improvement and the deployment record is prepared. Completed work
must be retained when moving between modes.
