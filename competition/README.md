# Weekly competition controller components

## Operational scoring updates without rescoring

An owner-approved scheduling/audit deployment can retain the current scientific
configuration and rules revision. It does not change models, prompts, samples,
request identities, attempt limits, score denominators or completed judgments.

The trusted service environment pins `CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_FILE`
and `CLAIMS_SCIENTIFIC_OPERATIONAL_RUNTIME_SHA256`. The read-only record binds one
round/configuration/revision, exact before/after implementation hashes and an
allowlist of scheduling/audit source changes. It overrides only paper concurrency
(up to 30), package concurrency (up to 12) and shared request concurrency (up to
1,000). The same hash-bound record must be published under
`operational-runtime:<round_id>` and is available through
`GET /public/competition/rounds/{round_id}/operational-runtime`.

Drain the scoped services before changing the shared gate. Reuse the same state
directory and original policy; do not invoke a scoring-restart amendment.
Requests and durable responses retain their existing keys. Batched audit-head
reads are authoritative snapshots; mutable dispatch ownership still uses the
original CAS protocol. Identical local evidence bytes avoid repeated fsyncs,
with hash/collision verification retained.

An explicitly approved technical recovery is separate from a concurrency update.
Pin `CLAIMS_SCIENTIFIC_TECHNICAL_RECOVERY_FILE` and its `..._SHA256`, and publish
the record at `technical-recovery:<round_id>`. It lists exact failed request hashes
and paper scopes. Recovery adds authorization metadata to internal request
identities; the model-facing instructions, evidence and schema remain identical.
Successful requests and case caches are reused. Only failed cases depending on
an authorized request receive separate recovery cache heads. Original attempts
and receipts remain immutable; each recovery request retains its two-attempt cap.
Resume only the affected HOLD receipts through the normal paper-head API, which
archives their earlier scores before rebuilding their projections. Other papers
and extraction jobs remain unchanged.

On SIGINT, the controller waits for its active evaluation cycle before returning
from `main`. Returning earlier lets Python shut down the executor needed by
ongoing SDK calls and can create validator failures during a service stop.

## Independent submission intake

With `independent_intake: true`, recurring rounds open on the calendar while a
single background evaluator processes closed rounds in deadline order. The main
controller loop snapshots each expiring intake before opening its successor, so
next-round commitments cannot overwrite the preceding deadline-block record.
Inference or judging latency cannot hold up that loop. The backend still rejects
uploads at the immutable UTC deadline even when the controller is unavailable.

Intake freezes models, budgets, reference package and both launch/incumbent stage
plans. Before releasing papers or running jobs, the evaluator resolves the prior
signed, activated outcome. The backend atomically records a one-time
`claims_competition_evaluation_binding_v1` receipt and enforces queue order. The
private `<round_id>.evaluation.json` supplies the sealed package receipt; public
intake rules retain their original hash, and the final publication signs the
binding as well. Legacy rounds keep their existing pre-bound baseline behaviour.

The controller also records actual registration UIDs from the same deadline-block
metagraph used for team resolution. These optional display identities survive a
failed round and do not depend on publishing awards or consensus assignments.
Sparse metagraph lists use each neuron's UID, never its array position. Existing
frozen team snapshots stay unchanged; unavailable optional UID metadata does not
block intake or scoring. The backend preserves signed publication identities
when adding missing display labels.

## Selection and asynchronous consensus

Current round configs set `policy.winner_selection: silver_tiebreak`. The
primary judge pair and tiebreak determine final Silver scores. The normal
statistical improvement, code, copy, team and security rules still select the
production package. Miner votes do not change these scores or veto selection.
The controller publishes at the frozen publication time once evaluation and
audits are complete; it does not run or wait for consensus rounds.

The backend exports frozen competition evaluations to the ordinary
`silver_records`, `adjudication_cases`, `adjudication_votes`,
`adjudication_consensus` and `adjudication_decisions` tables, with namespaced
IDs and the competition round/stage as provenance. Once a stage is exported,
it enqueues a standard materialization job under `weekly:<round_id>:<stage>`.
The existing materializer, preparer and consensus validator consume that job.
They use the ordinary review policy and exclude the producing teams. These
review results appear on the Consensus page and never feed back into weekly
selection. Per-miner competition jobs, pair scores and signed receipts remain
in their dedicated competition tables.

No Gold bank, voting window, or crown-check configuration is needed for new
rounds. The Gold and controller-owned review APIs described below remain only
for replaying historical rounds whose signed rules enabled those mechanisms.
New configurations must not set `review_execution`.

The controller modules in this directory run outside untrusted miner workers.
They lock submissions, release the sample, run and score paper jobs,
and sign the weekly publication. See the Team vault engineering plan for the
round schedule and repository ownership.

`BittensorArchive` supplies historical block hashes, raw commitment metadata,
and block timestamps from the archive-node Subtensor SDK. The SDK's decoded
commitment string is unsuitable for the two-field package commitment.
`HippiusPrivateStorage` reads sealed package objects against their receipt
hashes and writes scoped, checksum-tagged private worker logs. It belongs only
in trusted controller or coordinator processes.
`CompetitionPaperInputs` reads the approved PDF catalog frozen at intake lock.
With `policy.bronze.mode: after_reveal`, selected PDFs receive Bronze only after
sample release. Generation uses durable paper leases, a pinned reference release
lock, and immutable Bronze/full-source bindings. Completed inputs are reused
across miners and retries. The scoring adapter reads the pinned PDF URL and
SHA-256, Bronze artifact, and complete source-span context. Historical rules
without this policy retain their original Bronze-backed catalog.
`CompetitionPackageResolver` checks a leased job against its frozen stage
entry and the selected upload receipt. `TrustedPdfFetcher` reads a pinned PDF
through an allowlisted HTTPS host or a private Hippius S3 client, bounds its
size, checks its SHA-256, and gives only the bytes to the worker.
`run_next_claimed_job` joins these inputs to the existing per-paper Bifrost
key, execution, log, and completion lifecycle.
It now reads the selected upload's manifest and the pinned Bronze paper
metadata before making a worker contract. The Bifrost paper key is restricted
to the models declared by that manifest, after checking the frozen whitelist.
`build_worker_bundle` produces deterministic `input.json`, `request.json`,
one package under its real pip filename, and one PDF. The guest verifies all hashes before it installs the
package; `worker_guest` then invokes `run_one_paper` and writes a result and
full install/execution log. The transport must keep the input directory
unwritable by the miner user, provide a pinned offline wheelhouse, and run the
guest harness as an unprivileged user. The scoped token is transferred
separately and never enters the durable bundle.
`RestrictedSshWorkerTransport` is the default prepared-VM transport. It
requires a preverified SSH host key and sends one tar stream to the VM's
root-owned `claims-worker-control run` command. The dedicated `claims-control`
SSH account has only that sudo permission. The helper serializes jobs on a
reused VM, refuses residual job files, and checks the exact
`nftables` allowlist and pinned gateway address, stages read-only bundle files,
and passes the scoped key to an unprivileged `claims-miner` systemd unit with
resource limits. It rejects miner-created symlink outputs, returns bounded
result/log bytes, and removes its job directory. The image needs a pinned
runtime/wheelhouse and a host firewall allowing the miner process to reach
only the inference endpoint. The earlier `PinnedSshWorkerTransport` remains
for pilot compatibility but is not used by the worker factories.
The `miner` and `miner.agent_v1` package exports are lazy, so the guest harness
loads the canonical Pydantic artifact schema without loading Claims' full
PDF/model runtime.
The Targon Workloads API does not supply an SSH host-key fingerprint, so the
transport cannot safely connect to a newly provisioned VM until that key has
been authenticated through a separate trusted channel. A prepared pilot VM
can use an operator-verified known_hosts entry; automated fresh-VM transport
remains an integration gate.
`TargonVmLifecycle` follows Targon's documented register/deploy/state/delete
API. It creates a separate VM for a job, enforces an hourly price ceiling,
and deletes a failed provision. `DisposableVmExecution` also deletes the VM
after worker transport returns or raises. Automated fresh-VM use still needs
an authenticated SSH host-key source and a preconfigured guest image. The
prepared-VM SSH transport has local tests; live isolation remains unverified.

After the deadline lock, `reveal_selected_sample` verifies the D+600 drand
beacon, uses its seed for the duplicate lottery, and publishes exactly the
papers required by the surviving entrant count. `start_revealed_round` replays
that draw, checks any previously stored duplicate verdicts, writes missing
verdicts, and starts the first stage. It is safe to retry after a crash between
those writes. Both steps require the same frozen package bytes and reviewed
duplicate-link evidence. After intake locks, first create the private
`<round_id>.duplicate-candidates.json` review queue with
`python -m neurons.competition_duplicate_candidates --round-id ID --rounds-dir DIR --backend-url URL`.
Pass each approved public starting package with `--public-base-archive PATH`.
The bounded scanner reads sealed archives without installing them, records
renamed-code structure and shared prompts/resources, subtracts identical public
base files, and compares every qualified package with every other one and the
incumbent. Scan errors are recorded per package. Similarity is review evidence,
not an automatic exclusion threshold; approve links only after human review.
Then create `<round_id>.duplicates.json`
with `python -m neurons.competition_duplicate_review --round-id ID --rounds-dir DIR --backend-url URL --links-file LINKS.json`.
The input file is `{"links":[{"left":"hotkey-a","right":"hotkey-b","reason":"reviewed match"}]}`;
use an empty list when no additional links were found. The receipt binds the
review to the locked archive block, baseline package, qualified package hashes,
and complete candidate report. Reviewed
links may point to the frozen incumbent hotkey. A new version from the incumbent's
team must use a separate qualified hotkey because stage jobs are keyed by hotkey. The backend
freezes its private link list and publishes the hash with the sample. A restarted controller
checks both before starting a stage. Links cannot be supplied in the
pre-deadline round draft.
The round's public policy must freeze `duplicate_verdict_public_at` and
`duplicate_dispute_window.opens_at`/`closes_at` as timezone-aware ISO
timestamps after the submission deadline. The verdict release must be no later
than the dispute window opening. Public intake masks duplicate status and
evidence until that release time.
During that window a hotkey-signed miner can appeal one duplicate exclusion per
team through `claims-miner-uploads`. The backend stores the private reason and
an immutable `pending`, `upheld`, or `overturned` review. An overturned appeal
corrects the public record only; the stage entrants and scores remain frozen.
All appeals must be resolved before the signed final result, which includes
their public summary. The backend checks the summary against its appeal ledger.
Reviewers use the controller-authenticated `GET
/internal/competition/rounds/{round_id}/duplicate-disputes/private` to read
the private reason, then `POST
/internal/competition/rounds/{round_id}/duplicate-disputes/review` with
`{"hotkey":"...","status":"overturned","public_explanation":"..."}`
(`upheld` is the other status).
The explanation is public; it must not quote private code.
The default week-one reference launch releases 320 papers; later staged finals
require at least 500. A versioned mainnet JSON plan can declare a larger
week-one or final count. For later weeks the controller checks that the frozen
weekly dollar budget can fund the declared final count after the duplicate
draw, using the proposal's pre-screen, screen, and final cost formula. A budget
that cannot fund the declared final fails before release.
With one or two challengers, the single stage is capped at 1,000 papers.
For each sampled paper, the controller schedules one reference or incumbent
extraction job and reuses its completed artifact for every challenger on that
paper. It never reruns the baseline separately for each comparison.
Each paper job has one retry after an expired lease or a reported
infrastructure fault. A second failure is terminal; scoring drops the affected
paper for every package. A stale worker cannot complete it, and each attempt
has a distinct private log object.
`ProductionReleaseReader` opens the active release pointer and package through
private owned file descriptors, verifies the package and manifest hashes, and
returns the release to a trusted production runner without executing it. It can read handoffs
and rollbacks atomically. `run_production_paper` checks a leased PDF and the
active release, gives only a paper-scoped key to the disposable VM, revokes it,
checks the structured output, and records private logs and usage. It performs
no Bronze comparison or competition scoring. The backend code now includes a
durable production lease and result store; a separate worker polls those jobs.
The worker polls approved papers after a configured start timestamp and
enqueues them for the active release. Queued work can switch to a new release
after handoff. Product materialization, exhausted-job recovery, and health
checks remain to be built and rehearsed.
Before advancing a staged screen or opening Gold, the controller counts
incumbent package failures on papers without a global infrastructure fault.
The final selector repeats the check. A strict rate above 20% starts a durable
reference rerun on the same sample. The controller requeues the challengers
against the pinned reference package, scores the rerun, and then advances or
opens Gold. A final rerun can publish a signed `reference_fallback` decision
with the production reward share burned if no challenger wins. This path has
local SQLite and PostgreSQL tests but still needs a live worker and handoff
rehearsal.

`weekly_automation.tick_round` is the trusted timer entrypoint. Each call
reads the durable round state and performs one transition: deadline lock,
D+600 release, first-stage start, ready-paper scoring and advancement, Gold
opening or closing, or signed Thursday publication. A process scheduler must
call it repeatedly and provide archive, paper-pool, Bronze, judge, audit, and
signer adapters. It reports `missed_gold_window` if final scores arrive after
the frozen review cutoff. Review closes on schedule: insufficient consensus
retains the LLM tiebreak, and an under-quorum crown check is nonbinding.
`service_loops.run_controller_cycle` and `run_worker_cycle` read every
unpublished round through the controller-authenticated backend API. The
controller advances each once per cycle; a worker claims at most one job per
active round. They return redacted status records and let another round
continue after one fails. The controller's credentialed adapter factory and
service deployment wiring remain.
`python -m neurons.competition_service` is the polling process. It runs in
controller or worker mode, reads the backend token only from its environment,
and loads a trusted `competition.*` adapter module from the Claims checkout.
`--once` runs one cycle for a local rehearsal. `pilot_worker_factory` composes
the worker's Hippius, Bifrost, Targon, PDF and pinned SSH adapters from host
settings and a round JSON file under `CLAIMS_COMPETITION_ROUNDS_DIR`. The file
contains `round_id`, the full public `configuration`, its SHA-256, and sealed
`baseline_upload` / optional `reference_upload` receipts; it contains no
credentials. The factory checks its configuration hash against the backend
before it creates privileged adapters. Set `CLAIMS_WORKER_VM_MODE=persistent`
with the fixed VM UID, public SSH IP and port, and hourly price to reuse the
prepared worker without Targon lifecycle calls. The dedicated SSH host key
must be pinned. A disposable mode remains available for future workers.
`pilot_controller_factory` is the matching trusted controller adapter module.
It reconstructs the provisional Decisions and J1/J2 runtime from the round
file, checks its hash, and binds the archive node, validator signer, paper
pool, and sealed packages. With `policy.review_execution: controller`, it runs
the shared consensus query/verification machinery itself. Review rounds use the
ordinary consensus tables and are linked to the competition. Scoped leases
prevent the standalone daemon from issuing or reclaiming that work. At cutoff,
stored uploads are verified, outcomes frozen, and eligible votes applied to
Silver overrides and crown checks. No separate voter receipt is required for
this mode; historical review modes retain `<round_id>.voters.json`. Code-audit
receipts remain private. Run
`python -m neurons.competition_code_audit --round-id ID --rounds-dir DIR --backend-url URL`
after the final job grid completes. It writes a private
`<round_id>.audit-evidence.json` containing sealed source fingerprints, build
outcomes, gateway usage, denied egress, and claim-count
statistics. Mainnet rules must publish `policy.code_audit` with
`min_completed_papers`,
`max_cap_trip_fraction`, and `max_claim_count_ratio`. When the final grid is
ready, the trusted controller writes the evidence and `<round_id>.audit.json`
automatically; the CLI can also prepare the same receipt. It checks
evaluation-context literals, denied egress and cap trips, and claim-count ratio.
Repeated outputs and embedded paper identifiers do not disqualify packages;
claim validity is determined by ordinary adjudication. The controller recomputes the verdicts
from the sealed evidence and frozen thresholds. Calibrate the thresholds on
week −1 perturbation and baseline runs before a paid round.
To compare candidate thresholds with independently reviewed week −1 controls
and deliberate attacks, run
`python -m neurons.competition_audit_calibration --input private-cases.json --output aggregate-report.json`.
The input is a private JSON object with `schema_version` set to
`claims_code_audit_calibration_v1`, a proposed `policy.code_audit` body under
`policy`, and `cases`. Each case has a unique `case_id`, one frozen
`audit-evidence.json` body under `evidence`, and `expected_checks` keyed by
finalist hotkey, each with Boolean `build`,
`evaluation_context`, `cap_evasion`, and `fragmentation` labels. The report
counts false rejections and missed attacks for each check, and shows whether
the observed numeric controls and attacks can be separated by an upper
threshold. It contains only aggregate counts and input/policy hashes, not
package names or source. Keep the labeled input private; review the report
and freeze chosen thresholds in the public rules before mainnet.
For a testnet round without automatic thresholds, review the sealed source and this evidence, then provide a private
review JSON with `round_id`, `evidence_sha256`, `reviewer`, and one package row
per finalist: `hotkey`, `package_sha256`, and Boolean `checks` for
`evaluation_context`, `cap_evasion`, and `fragmentation`.
Run the same command with `--review-file PATH` to write `<round_id>.audit.json`.
The `build` result is derived from trusted jobs and cannot be overridden.
The controller recomputes the evidence and rejects a stale or altered review;
absent or mismatched files stop the transition. Mainnet cannot use this manual
receipt path.
The signed weekly result publishes the evidence SHA-256 and each finalist's
number of failed checks, while package bytes and detailed findings stay private.
The controller checks voter
qualification against backend consensus records and payout UIDs against the
current metagraph. Calibrating thresholds and checking live archive and signer
compatibility remain integration work.
The competition_round_setup CLI opens intake from an operator draft. It
reconstructs the provisional judge runtime, verifies sealed baseline and
fallback package bytes through Hippius, checks the Monday 12:00 UTC / D+600
default calendar (or an explicit custom schedule), writes matching private and public rules JSON, then creates the
backend round with the exact rules body and its hash. The backend serves
`GET /public/competition/rounds/{round_id}/rules` before the submission
deadline; the dashboard links to it. A different rules body cannot replace
an opened round.
If the draft omits `round_id`, setup derives
`round_<UTC deadline>_<network>` (for example,
`round_20261109T120000Z_mainnet`). An explicit ID is allowed for a rehearsal;
the same ID cannot be reused with different frozen rules.
A custom round draft freezes `policy_public.schedule` with
`mode: custom`, a 1–600 block reveal delay, and UTC Gold close,
publication, and activation times. An optional `replay_gold_window_seconds`
shortens the independent replay's separate 24-hour voting window. It also freezes an earlier duplicate verdict
and dispute window. Both networks accept this mode. The gates are included in
the rules SHA-256 at intake; the later signed result includes that hash. The
rules themselves are not yet signed at intake.
For an accelerated week-one integration rehearsal, set
`policy_public.test_profile` to `testnet_smoke_v1` with a custom schedule. This
public, immutable profile draws exactly two distinct papers and requires one
certified known-answer Gold case. The backend rejects it on mainnet and rejects
a sample of any other size. Qualification, on-chain commitments, signed uploads,
Gold voting rules, worker isolation, and publication checks still apply. It
tests the flow, not the statistical power of the 320-paper launch round.
For a staged testnet rehearsal, use the versioned round config in
`infra/config/competition/rounds/testnet/`. Mainnet has separate launch and
subsequent weekly configs in `infra/config/competition/rounds/mainnet/`. Replace every
`REPLACE_*` value, the package hashes and sizes, reference lock, blocks, and
schedule before opening intake. `policy_public.evaluation` declares the stage
sequence, paper counts, advancement, minimum distinct challengers, and Gold
known-answer count. `configuration_spec` declares both model passes in each
judge configuration, their pinned providers and inference settings, the shared
tiebreak model, the selected Jev or OpenAI Decision routing, and worker limits. Setup expands this
spec into the credential-free public `configuration`, hashes it with the public
rules, and stores the immutable round receipt. Existing rounds without this
versioned plan keep their original stage policy. The mainnet setup CLI requires a supplied
`configuration_spec` and production evaluation plan; its stages are selected
after the duplicate draw: up to three challengers run final only, four to
twelve run screen and final, and larger fields run all three stages. The small
plan remains testnet-only.
The draft's public policy must include `reference_lock_sha256`, the hash
recorded in Bronze manifests for the chosen reference release. The controller
verifies this hash before binding generated Bronze; private paper reads verify
it again. `baseline_selection: active_production` resolves and verifies the
activated winner from its signed originating result. With no activated winner,
the launch configuration uses the sealed reference package. Effective teams
combine declarations, coldkeys, funding evidence and reviewed code links;
unresolved mainnet evidence can wait through prescreen but holds promotion.
The frozen configuration also hashes the competition policy, stage, Gold,
copy, weight, and worker source modules. The controller checks that fingerprint
before scoring; the worker checks it before leasing a job. A midweek code
change therefore stops that round until the pinned build is restored.
For an independent replay, configure a distinct
`CLAIMS_COMPETITION_REPLAY_TOKEN` on the backend. A second validator can read
`GET /internal/competition/replay/rounds/{round_id}/snapshot` only after the
sample release, plus `/paper-pool` for the complete frozen draw pool and
`/bronze/{stage}/{paper_id}` for the same pinned Bronze
artifact and PDF URL. The snapshot contains every qualified locked upload,
including duplicate exclusions, with commitment metadata and sealed object
keys, but no private Gold seed or answers. The replay principal cannot call
primary-round mutation routes and needs separate read-only Hippius access to
fetch package and PDF bytes. `CompetitionReplayInputs` validates the public
rules schema and hash, binds the snapshot's deadline, network, reference
release and package hashes back to those rules, and checks reviewed-link
hashes. `build_replay_initial_plan` checks the
archive-node commitment for each qualified package, redraws the sample from a
separately verified drand beacon and hash-checked full paper pool, reproduces the
duplicate lottery, and derives the first-stage job grid. It needs a separately
transferred baseline package receipt whose bytes match the public hash.
`initialize_replay_runtime` combines these reads with the independent archive
and beacon check, then writes the verified plan into the local replay store.
The store treats the primary runner's later `evaluating` or `finished` status
as the original accepted upload, so a second validator can restart or begin
after primary execution without changing its locked package identities.
After Gold voting closes, `/gold-review` serves public case prompts, the
voter roster, and signed votes, but no private answers or check seed. The
replay client verifies every vote signature, case, team, and exclusion before
returning the closed record. It can independently tally the primary check
cases, including a zero-case finalist. Applying those votes to an
independently generated Silver case set remains a separate policy step.
`align_closed_gold_prompts` measures exact one-to-one prompt overlap and
leaves changed or ambiguous cases unmatched; it does not transfer decisions.
`ReplayStore` persists that grid, leases baseline jobs before challengers,
records worker results, and freezes independent per-paper adjudications and
pair scores. `ReplayRuntimeBackend` combines only those local writes with
read-only Bronze and PDF inputs, so existing worker and scorer components can
be reused. `create_replay_worker_coordinator` connects the existing paper
worker to this private ledger; `advance_ready_stage` can select and enqueue
later stages from its own pair scores. The mocked worker test covers one
paper through execution and scoring, and a restart test covers screen-to-final
advancement. `tick_replay` is a restartable controller step that scores ready
local papers, advances the stage, handles an incumbent failure by rerunning
the same papers against the frozen reference, and stops at a complete final
score grid. Rerun Bronze reads use the original stage even when the primary
validator did not rerun it. Gold integration and its own signed vector still
need implementation; the current
components alone are not an independent validation.
`select_replay_final` can apply the usual crown rules to the local complete
pair grid and frozen local audit once a complete, policy-approved Gold outcome
for the local finalists is supplied. It does not infer one from primary votes.
`replay_weight_plan` then allocates 70/20/10 from that local selection using
an explicit qualification snapshot and independently resolved current UIDs;
it does not sign or submit weights.
The read-only `/qualification?hotkey=...` route returns the qualifying
consensus round IDs and issue times for up to eight payout hotkeys. The replay
client checks distinct rounds, the two-round threshold, and the frozen
seven-day deadline window, plus at least 75% known-answer accuracy in each
source round, before using the verdicts.
`replay_publication_bundle` binds the local sample, pair grid, final audit,
explicit Gold policy/evidence, qualification evidence, and resulting vector.
`sign_replay_publication` signs its canonical hash, and `ReplayStore` accepts
only one valid receipt from the configured second-validator hotkey. Public
delivery uses `ReplayPublicationClient` after the primary round is published;
the backend accepts one receipt signed by its distinct configured replay
publisher hotkey, and the dashboard shows its vector and evidence hashes.
An automatic signing step still needs the Gold policy.
`python -m neurons.competition_replay_service --role controller --round-id ID
--backend-url URL --db-path PATH` runs the replay scoring step repeatedly;
`--role worker --worker-id ID` fills the prepared VM's memory-admitted paper slots for one package per cycle; slots refill as papers finish. `--once`
performs one step. The dedicated `replay_pilot_factory` bootstraps both roles
from a separately verified archive and drand beacon, the read-only replay API,
and a private 0600 `<round_id>.json` file under
`CLAIMS_COMPETITION_REPLAY_ROUNDS_DIR` containing `round_id`,
`baseline_upload`, and optional `reference_upload`. It needs
`CLAIMS_COMPETITION_REPLAY_TOKEN`, `CLAIMS_COMPETITION_NETUID`, the archive,
Hippius, Bifrost, Targon, worker SSH, PDF allowlist, and provisional judge
settings used by the corresponding pilot factories. Set
`CLAIMS_HIPPIUS_REPLAY_LOG_BUCKET` to a separate bucket: replay job IDs can
match primary job IDs, so their private logs must not share an object keyspace.
With `--auto-rounds --db-dir PATH`, the same service discovers private
`<round_id>.json` receipts as they arrive and keeps one local SQLite ledger per
round. A changed receipt is rejected; a fault in one round does not stop the
others.
After the local final score grid is complete, the controller applies the
frozen automatic code thresholds, output-copy check, and denied-egress audit
to its own job and Silver receipts and freezes a private final audit. A
testnet round without a code policy stops at
`ready_for_independent_final_review`; a round with one reports
`final_audit_complete`. `prepare_replay_gold_review` derives a separate Gold
case draw from the replay's frozen Silver receipts using a domain-separated
verified drand seed, requires certified known-answer cases, and stores the
private draw immutably. It gives cases a replay-specific ID so signed votes
cannot be mistaken for primary votes. Miner delivery, separate signed voting,
closure, Gold tally, and automatic vector publication remain to be wired.
The read-only replay API supplies the certified challenge bank once the
primary final stage exists. The pilot controller chooses exact-PDF challenges
for its own finalists and freezes its Gold review when at least 40 qualify.
`tally_replay_gold_review` verifies votes over a replay-specific signed
message, excludes the competing teams, applies quorum and agreement rules,
and reports check outcomes and known-answer accuracy. The backend stores the
separate signed review and vote ledger.
The pilot controller now signs the local review with its own replay wallet,
opens a backend voting window of at least 24 hours, and freezes the closed
vote tally locally. The upload service exposes separate hotkey-signed case
and vote routes. The final vector still needs automatic selection and signing.
Pilot judge providers are set with CLAIMS_JUDGE_J1_A_PROVIDER,
CLAIMS_JUDGE_J1_B_PROVIDER, CLAIMS_JUDGE_J2_A_PROVIDER,
CLAIMS_JUDGE_J2_B_PROVIDER, and CLAIMS_JUDGE_TIEBREAK_PROVIDER. Round setup
requires all five pins. Each OpenRouter request uses only its frozen provider
slug and disables provider fallback. The pins must be chosen after checking
live model endpoints and cost; placeholder slugs are only valid for tests.
For the final stage, it now recomputes each finalist's output-copy verdict
from the frozen private Silver receipt and paired score grid. The 85% accepted
unit overlap and two-standard-error gain rule is applied against the baseline,
and the evidence is included in the signed public result. The final code-audit
evidence collector now binds review to measured worker and sealed package
receipts; the automatic thresholds for cap evasion and fragmentation still
need week −1 calibration. Output repetition and embedded paper IDs are not
audit disqualification criteria.
The disposable worker firewall also counts denied packets for the miner UID.
The trusted SSH transport checks the reviewed two-rule policy before and after
each run, records blocked attempts even when the guest exits unsuccessfully,
and treats any denied egress as a package fault. The final controller recomputes
per-hotkey counts from private worker receipts and blocks a finalist with any
denied egress; it stops publication for a baseline violation. This is one
observable code-integrity check, not a substitute for package and behavioral
audits.

Worker capacity is derived from VM RAM minus the host reserve, divided by the
published per-paper memory hard limit. Every paper has its own isolated slot,
scoped inference key, lease, logs and result. The next package starts after the
current package drains; stage advancement waits for complete scores. The
controller scores ready papers concurrently through a compact readiness API.
The worker's hard limit must match `worker_policy.memory_per_job_bytes` in the
frozen round. Host admission settings live in the infra inventory, with a
separate UID and network counter chain per slot.

## Shared validator and Decision API eligibility

Competition evaluation uses the existing file-agent Silver workflow:
comparison, semantic equivalence groups, eligibility adjudication,
canonicalization and canonical audit, then Silver scoring. Schema checks
run on package outputs; separate diagnostic LLM validation stays disabled.
Comparison and canonicalization use the existing structured DSPy runtimes.
The round's `configuration_spec.workflow_specs` selects their frozen model
references (`J1.0`, `J1.1`, `J2.0`, `J2.1`, or `tiebreak`), output contract,
token/timeout limits, and equivalence-group policy. Provider pins are retained.
No controller-side agent CLI installation is needed for these DSPy stages.

The existing `validator.agent_v1.eligibility_decisions` adapter supplies Jev
requests and response parsing. Each early-stage case receives the normal
negative and positive eligibility assessments, covering every gate and claim
support, including paired cases. Agreeing results can shortcut full judging:

- Prescreen: use at most `floor(prescreen_acceptance_fraction × case_count)`
  cases per paper, ranked by confidence, with case ID breaking ties.
- Screen: use cases meeting `screen_confidence_threshold`.
- Final and week one: use the normal full eligibility judges and appellate
  tiebreak; no Decision API shortcut.

Routing confidence is the minimum certainty of the required predicate and
preference answers across both roles. Predicate truth uses the adapter's 0.5
boundary; certainty uses `max(p, 1-p)`, so confident negative answers remain
eligible for routing. Splits, missing source, refusals and provider failures
go to the full judges. Canonicalization and scoring consume the ordinary
eligibility decisions regardless of their source. Private per-paper routing
receipts record confidence and fallback cases. Jev credentials stay on the
controller; unreported inference cost remains unpriced unless an estimate
rate is explicitly configured.

The frozen routing descriptor is `claims_competition_eligibility_routing_v2`.
It publishes the per-paper scope, predicate boundary, acceptance fraction,
screen threshold, adapter hash and model/provider. Old frozen rounds retain
their original rules and runtime; this routing requires a new round.

The post-deadline seed assigns each screen and final paper J1 or J2. Each
configuration is a separate two-pass panel; only the assigned panel runs on a
paper. A split within that panel can invoke the frozen tiebreak. Pre-screen
uncertain cases use J1. `judge_runtime_config` puts each pass's implementation,
profile, model runtime, model name, endpoint and inference parameters into the
weekly configuration hash. `silver_runtime_config` adds hashes of the Silver
prompt/scorer source files and the embedding model, endpoint and thresholds.
Neither descriptor contains a credential value. `FrozenEvaluationPolicy`
checks both before each paper and Gold known-answer audit, and fails closed if
embeddings are enabled without a trusted controller credential. The embedding
credential can be a scoped gateway key; the controller does not need the
upstream OpenRouter key. The embedding provider remains shared across J1/J2;
different providers by judge would need a separate scoring-path change.
`build_weekly_judges` assembles two explicit
allowlisted model-backed panels with one common tiebreak through the existing
Silver judge factory. `provisional_judges.py` defines the pilot selection:
J1 = Qwen3 32B + gpt-oss-120b; J2 = DeepSeek V3.2 + Llama 4 Maverick;
shared tiebreak = Qwen3 235B A22B Instruct 2507. All use the OpenRouter
chat-completions endpoint, temperature 1, and 8192 maximum output tokens.
`build_provisional_judges()` is opt-in; it reads the controller's
`OPENROUTER_API_KEY` but never puts it in the frozen configuration. Measure
quality, cost, provider behavior, and context truncation before a paid round.
The factory accepts a trusted usage sink for recording judge model calls.
`build_provisional_evaluation_policy()` binds those judges, the selected
Bronze source provider, the weekly dollar budget, and the worker model/token/
lease limits into one configuration hash. `CompetitionControllerInputs` checks
that hash against the backend round before every source, package, judge, or
audit read. `CompetitionWorkerCoordinator` uses the same frozen worker policy
when it leases and runs a paper through the configured VM adapter. The
remaining voter and code-audit providers must be supplied by trusted services.
OpenRouter may route one model ID to multiple providers, so model-ID hashing
alone does not freeze the actual serving endpoint. Pin a tested provider and
deploy artifact before intake.

For each paper key, the controller reads Bifrost's final token and dollar
usage before revoking it. The private completed-job receipt includes
`inference_cost_usd`; the paper score stores the same measured value in its
public-detail field. The public score API exposes only worker token and dollar
usage from that field, never its other contents.
Publication signs a backend-recomputed sum by stage and for the round.
The sum covers completed worker job receipts only. It excludes judge and
Decision API calls, VM time, storage, and spend on expired attempts. A live
Bifrost quota-shape and billing reconciliation test is required before treating
this as an operational cost ledger.

`planned_production_handoff` verifies the signed Thursday result, the frozen
finalist package hash and the following Monday 09:00 UTC gate. The trusted
`FilesystemProductionReleaseStore` can atomically store the sealed package and
switch a private `active.json` pointer; it records the previous release and
can restore it after a breach without replaying the breached result. The
trusted `activate_published_round` coordinator resolves the unique winning
sealed upload through the existing backend and Hippius adapters. The
production service still needs a runner that starts the selected package in
its isolated runtime, records each paper's extraction, and reports health before launch.

The final paper scorer freezes contested claim cases, including primary judge
splits with pairwise credit effects. The backend commits to a private Gold
check seed when the round is created, before any package is evaluated. Gold
preparation independently draws the check from contested claims and caps the
split-case escalation pool using the public sample seed. After voting closes,
the signed result reveals the Gold seed and candidate IDs; the backend verifies
the draw against frozen paper receipts. Decided escalation votes rescore final
pairs, including accepted units and rejected miner claims whose votes reverse
the tiebreak. Check cases alone supply the crown veto. Hidden known-answer
cases from the certified consensus bank are mixed into Gold when at least 40
unused cases match the exact final PDF versions. Their answer keys stay sealed
until closure, then voter and decided-vote accuracy is included in the signed
result. The frozen tiebreak judge also evaluates the same sealed cases after
vote closure; its accuracy and vote hashes appear beside voter accuracy. The
prompt uses a verified source span from the pinned Bronze full
source; cases without that evidence are excluded. Gold waits if the bank cannot supply 40 matching cases. Provisioning
those cases for each fresh final sample and live end-to-end execution remain.

## Weight heartbeat

### Temporary base-burn window

`neurons.competition_weights --burn-window POLICY.json` can apply an operator's
temporary base burn after one exact round publishes its signed results. The
policy binds the network, subnet, round ID, fraction and duration:

```json
{
  "schema_version": "claims_burn_window_v1",
  "network": "testnet",
  "netuid": 530,
  "trigger_round_id": "round_20261122T151842Z_testnet",
  "base_burn_fraction": 0.3788,
  "duration_seconds": 1209600,
  "wait_for_trigger": true
}
```

With `wait_for_trigger`, the service submits no weights before the target's
signed results are available. It verifies the normal publication signature and
miner-pool allocation before applying an override. Signature checks, recipient
identity, 70/20/10 role proportions and vacant-slot burning remain unchanged.
Only the base burn changes: 37.88% leaves 62.12% for the miner roles. Vacant or
unregistered roles still burn, so the actual owner-UID weight can be higher.
The signed publication remains unchanged; the operational override and its
policy hash appear separately in heartbeat logs and durable submission state.

The first accepted weight submission starts the 14-day window. A rejected
submission does not start it. Lost RPC responses use the existing confirmation
recovery and do not trigger a duplicate submission. Start, expiry, trigger receipt
hash and policy hash survive restarts; a different policy cannot reset that
window. Subsequent publications update recipients without restarting the clock.
At expiry the service returns to the latest signed allocation's normal burn
policy (currently 87.5758% base burn). Activation and restoration bypass the
six-hour refresh interval, subject to the chain's submission/reveal rules.

Use `--audit-only --once` to preview without submitting or activating a window.
Keep the policy file after expiry: removing or changing a persisted policy is
rejected rather than silently resetting its lifetime. This feature is deployed
only in the independent weight-service release; existing frozen controller,
validator and worker releases need no fingerprint amendment.

After publication, a dedicated validator-wallet process reads the newest
public signed receipt, verifies its signature and weekly role shares, resolves
hotkeys against the current metagraph, and calls Bittensor `set_weights`
(including its commit-reveal path). It retains the last verified receipt on
disk when the backend is unavailable or the next result is late. A missing
payee UID burns that slot; an unregistered operator or an unverified UID 0
stops submission. It polls every minute and submits when a subnet tempo has
elapsed, with an earlier 1,800-block ceiling to stay below the 5,000-block
validator cutoff.

Run the consensus validator with `--claims.external-competition-weights` so
its per-batch scoring does not submit competing weight vectors. Then start the
separate process using the same validator wallet:

```sh
python -m neurons.competition_weights \
  --backend-url https://claims.example \
  --network mainnet --netuid 111 --subtensor-network finney \
  --wallet-name VALIDATOR_WALLET --wallet-hotkey VALIDATOR_HOTKEY \
  --operator-hotkey OPERATOR_SS58 \
  --cache-path /var/lib/claims/competition-weight-receipt.json
```

Use `--once --audit-only` to check the latest receipt and current UID mapping
without a transaction. The process has not been run against a live chain or
deployed; its signature, fallback, projection, and cadence paths have local
tests.

For a second validator, use its own validator wallet and a separate cache path,
and pass `--independent`. That mode verifies its separately signed replay
receipt and reads `/independent-results`; it keeps the last verified vector
while the newest round is still awaiting its independent Gold review. Set
`claims_competition_weights_independent: true` for that validator's opt-in
infra unit. Its normal validator weight path must also be disabled with
`--claims.external-competition-weights`.

### Versioned production campaigns

A corpus campaign pins one published winner and a frozen list of paper/PDF
versions. It has its own private output history, leases, retries, costs and
progress. It does not update the normal production winner pointer or weights.
The controller verifies the publication signature, frozen final-stage entrant,
sealed upload and package checksum before execution. Campaigns can run a
published winner independently of the normal production handoff schedule.

Campaign tracking uses the Supabase campaign tables and the controller-only
`/internal/competition/production/campaigns/action` API. Create requires the full
configuration matching the published configuration hash. Add targets in batches,
then seal against the ordered `(paper_id, source_sha256, source_url)` manifest
checksum before any lease can be issued. First admissions reserve the frozen
per-paper inference allowance; retries retain their prior usage. Original
scientific JSON and table CSVs are archived losslessly in private Hippius storage
and verified by authenticated full-body checksum readback before completion.
Mechanical delivery is checked; no production scientific adjudication is implied.

Run `scripts/run_production_campaign.py` with an explicit campaign ID, network,
backend URL, worker ID and bounded `--max-attempts`. `--check` verifies and pins
package bytes and checks worker capacity without issuing inference keys or
claiming jobs. The dedicated worker must have the scientific-capable harness.
Do not run a continuous production coordinator on the same sandbox concurrently.

Admin `/admin/production` displays each campaign separately. The public count is
a distinct-paper union of successful legacy and campaign extractions; additional
versions, retries and failures never increase it. Prior artifacts are retained.
