"""Compose a trusted pilot controller from frozen rules and private receipts.

Voter and code-audit receipts are loaded only at their respective gates. A
missing or incomplete receipt stops the transition; the factory never grants
an implicit code pass or invents a qualified voter.
"""

from __future__ import annotations

import os

import json
from pathlib import Path
from typing import Any, Mapping

from .chain_archive import BittensorArchive, LazySubtensor
from .code_audit import automatic_code_audit, collect_final_code_evidence, verify_code_audit_receipt, audit_file_prefix
from .controller_inputs import CompetitionControllerInputs, build_provisional_evaluation_policy
from .duplicate_candidate_setup import load_candidate_report
from .duplicate_review import verify_duplicate_review
from .hippius import HippiusPrivateStorage, hippius_s3_client
from .judge_usage import JudgeUsageCapture
from .package_inputs import CompetitionPackageResolver
from .paper_inputs import CompetitionPaperInputs
from .pilot_worker_factory import FrozenWorkerRules, _required, _round_file
from .provisional_judges import validate_provisional_judge_routes
from .publication import canonical_sha256
from .round_setup import _canonical_bytes, _write_once
from .weekly_automation import FinalAudit


_MINER_ONLY_CUTOVER_ROUND = "round_20261109T120000Z_mainnet"
_PAYOUT_CUTOVER_CONFIGURATION_SHA256 = frozenset({
    "b3afcaba4014102cc85f90d33ab3898e77971d73d670fe9f927eeb7517b94de1",
    "eb76780bfe0ce0ca08863d0ad46873c78ace4592942bf417c51adfc970d70349",
    "47f637e58a67d7e23130869b24f03d4e306d8529e0c67cbb84fd2493025aa949",
})
_PAYOUT_ONLY_SOURCE_FILES = frozenset({
    "legacy_weight_carry.py", "replay_publication.py", "replay_weights.py",
    "result_controller.py", "weight_heartbeat.py", "weights.py",
    "pilot_controller_factory.py", "intake_lock.py",
})


def _payout_only_runtime_cutover(
    round_id: str, configuration: Mapping[str, Any], runtime: Mapping[str, Any],
) -> bool:
    """Allow this already-scored round to change only payout source files.

    The original source hashes remain in the frozen round. This explicit
    exception does not accept changes to any scorer, judge, model, or budget.
    """
    if (round_id != _MINER_ONLY_CUTOVER_ROUND
        or canonical_sha256(configuration) not in _PAYOUT_CUTOVER_CONFIGURATION_SHA256):
        return False
    if any(configuration.get(key) != runtime.get(key)
           for key in set(configuration) | set(runtime)
           if key != "competition_policy_runtime"):
        return False
    original = configuration.get("competition_policy_runtime", {}).get("source_sha256")
    current = runtime.get("competition_policy_runtime", {}).get("source_sha256")
    if not isinstance(original, dict) or not isinstance(current, dict):
        return False
    changed = {name for name in set(original) | set(current)
               if original.get(name) != current.get(name)}
    if canonical_sha256(configuration) == "47f637e58a67d7e23130869b24f03d4e306d8529e0c67cbb84fd2493025aa949":
        return changed == {"intake_lock.py", "pilot_controller_factory.py"}
    return {"weights.py", "result_controller.py"} <= changed <= _PAYOUT_ONLY_SOURCE_FILES


def _registered_uids(neurons):
    """Use actual chain UIDs, never the order of a sparse neuron list."""
    result = {}
    for neuron in neurons:
        value = getattr(neuron, 'uid', None)
        try:
            uid = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError('Chain registration UID unavailable') from exc
        hotkey = str(neuron.hotkey)
        if str(uid) != str(value) or uid < 0 or uid > 2147483647 or hotkey in result or uid in result.values():
            raise ValueError('Chain registration UID ambiguous')
        result[hotkey] = uid
    return result


def prepare_evaluation(row, backend):
    from .evaluation_binding import prepare_evaluation as prepare
    return prepare(row, backend)


def create_intake_inputs(row, backend):
    """Archive and sealed storage only: no judges or evaluation baseline needed."""
    import bittensor as bt
    from types import SimpleNamespace
    chain = BittensorArchive(LazySubtensor(lambda: bt.Subtensor(
        network=_required("CLAIMS_ARCHIVE_SUBTENSOR_NETWORK"))))
    client = hippius_s3_client(endpoint=_required("CLAIMS_HIPPIUS_ENDPOINT"),
        access_key_id=_required("CLAIMS_HIPPIUS_ACCESS_KEY_ID"),
        secret_access_key=_required("CLAIMS_HIPPIUS_SECRET_ACCESS_KEY"))
    storage = HippiusPrivateStorage(client, _required("CLAIMS_HIPPIUS_PACKAGE_BUCKET"),
                                    _required("CLAIMS_HIPPIUS_LOG_BUCKET"))
    def close():
        chain.subtensor.close()
        client.close()
    return SimpleNamespace(archive=chain, netuid=int(_required("CLAIMS_COMPETITION_NETUID")),
                           package_for_submission=storage.package_for_submission, close=close)


def _late_receipt(round_id: str, suffix: str) -> dict[str, Any]:
    root = Path(_required("CLAIMS_COMPETITION_ROUNDS_DIR"))
    with (root / f"{round_id}.{suffix}.json").open("rb") as handle:
        body = handle.read(1_000_001)
    if len(body) > 1_000_000:
        raise ValueError("trusted competition receipt exceeds one megabyte")
    record = json.loads(body)
    if not isinstance(record, dict) or record.get("round_id") != round_id:
        raise ValueError("trusted competition receipt belongs to another round")
    return record


def _qualified_snapshot(backend: Any, round_id: str, hotkeys: list[str]) -> dict[str, bool]:
    response = backend.qualification_snapshot(round_id, hotkeys)
    rows = response.get("hotkeys")
    if (response.get("round_id") != round_id or not isinstance(rows, list)
        or len(rows) != len(hotkeys)
        or {row.get("hotkey") for row in rows} != set(hotkeys)
        or any(not isinstance(row.get("qualified"), bool) for row in rows)):
        raise ValueError("backend qualification snapshot is incomplete")
    return {row["hotkey"]: row["qualified"] for row in rows}


def _voters(backend: Any, round_id: str) -> list[dict[str, str]]:
    record = _late_receipt(round_id, "voters")
    voters = record.get("voters")
    if (not isinstance(voters, list) or not voters
        or any(not isinstance(row, dict)
               or not isinstance(row.get("voter_hotkey"), str)
               or not row["voter_hotkey"]
               or not isinstance(row.get("team_id"), str)
               or not row["team_id"] for row in voters)):
        raise ValueError("qualified voter roster is incomplete")
    hotkeys = [row["voter_hotkey"] for row in voters]
    if len(set(hotkeys)) != len(hotkeys):
        raise ValueError("qualified voter roster repeats a hotkey")
    qualified = _qualified_snapshot(backend, round_id, hotkeys)
    if not all(qualified.values()):
        raise ValueError("voter roster contains an unqualified hotkey")
    entrant_teams: dict[str, set[str]] = {}
    for submission in backend.list_submissions(round_id):
        entrant_teams.setdefault(submission["hotkey"], set()).add(submission["team_id"])
    if any(row["voter_hotkey"] in entrant_teams
           and entrant_teams[row["voter_hotkey"]] != {row["team_id"]}
           for row in voters):
        raise ValueError("voter team differs from an entrant declaration")
    return [{"voter_hotkey": row["voter_hotkey"], "team_id": row["team_id"]}
            for row in voters]


def _duplicate_links(backend: Any, round_id: str) -> list[tuple[str, str, str]]:
    root = Path(_required("CLAIMS_COMPETITION_ROUNDS_DIR"))
    record = backend.get_round(round_id)
    report = load_candidate_report(root / f"{round_id}.duplicate-candidates.json")
    from .duplicate_review import duplicate_admission_record
    record = duplicate_admission_record(backend, record, report)
    return verify_duplicate_review(
        _late_receipt(round_id, "duplicates"), round_id=round_id,
        round_record=record,
        submissions=[{**row, "team_id": row.get("declared_team_id", row["team_id"])}
                     for row in backend.list_submissions(round_id)],
        candidate_report=report,
    )


def _team_code_links(backend: Any, round_id: str) -> list[list[str]]:
    """Family links restrict slots; only duplicate links restrict execution."""
    record = backend.get_round(round_id)
    policy_hash = record.get("rules_public", {}).get("policy", {}).get("code_grouping_policy_sha256")
    if policy_hash is None:
        return [list(link) for link in _duplicate_links(backend, round_id)]
    receipt = backend.runtime_request(round_id, "/code-review")
    if not receipt or receipt["policy_sha256"] != policy_hash:
        raise ValueError("backend code-family review is missing or uses a different policy")
    return [[item["left"], item["right"], item["reason"]] for item in receipt["team_links"]]


def _final_audit(
    backend: Any, chain: BittensorArchive, round_id: str,
    *, owner_hotkey: str, operator_hotkey: str,
    fetch_package: Any,
) -> FinalAudit:
    stages = backend.list_stages(round_id)
    if not stages:
        raise ValueError("final code audit has no stage")
    entries = stages[-1]["entries"]
    finalists = {row["hotkey"]: row for row in entries if row["role"] == "challenger"}
    baselines = [row for row in entries if row["role"] in {"incumbent", "reference"}]
    if not finalists or len(baselines) != 1:
        raise ValueError("final code audit has no frozen entrants")
    evidence = collect_final_code_evidence(
        round_id, backend=backend, fetch_package=fetch_package,
    )
    round_record = backend.get_round(round_id)
    revision = int(round_record.get("rules_revision", 1))
    audit_prefix = audit_file_prefix(round_id,revision,evidence)
    policy = (round_record.get("rules_public") or {}).get("policy", {}).get("code_audit")
    if round_record.get("network") == "mainnet" and policy is None:
        raise ValueError("mainnet code audit has no frozen automatic thresholds")
    if policy is not None:
        directory = Path(_required("CLAIMS_COMPETITION_ROUNDS_DIR"))
        _write_once(directory / f"{audit_prefix}.audit-evidence.json",
                    _canonical_bytes(evidence), 0o600)
        _write_once(directory / f"{audit_prefix}.audit.json",
                    _canonical_bytes(automatic_code_audit(evidence, policy)), 0o600)
    suffix=(audit_prefix[len(round_id)+1:]+'.audit') if audit_prefix!=round_id else 'audit'
    record = _late_receipt(round_id,suffix)
    code_passed = verify_code_audit_receipt(record, evidence, policy=policy)
    if set(code_passed) != set(finalists):
        raise ValueError("final code audit omits a finalist")
    payout_hotkeys = sorted(set(finalists) | {baselines[0]["hotkey"]})
    qualified = _qualified_snapshot(backend, round_id, payout_hotkeys)
    metagraph = chain.subtensor.metagraph(netuid=int(_required("CLAIMS_COMPETITION_NETUID")))
    hotkeys = list(metagraph.hotkeys)
    if (not hotkeys or hotkeys[0] != owner_hotkey or operator_hotkey not in hotkeys
        or len(hotkeys) != len(set(hotkeys))):
        raise ValueError("current metagraph owner or operator is invalid")
    uid_by_hotkey = {hotkey: uid for uid, hotkey in enumerate(hotkeys)}
    production_team_id = (baselines[0]["team_id"]
                          if baselines[0]["role"] == "incumbent" else None)
    failure_counts = {
        item["hotkey"]: sum(not value for value in item["checks"].values())
        for item in record["packages"]
    }
    return FinalAudit(
        code_passed, qualified, uid_by_hotkey, production_team_id,
        failure_counts, canonical_sha256(evidence),
    )


def create_bronze_inputs(row: Mapping[str, Any], backend: Any) -> Any:
    """Trusted preparation needs signed backend writes, but no chain connection."""
    from types import SimpleNamespace
    import bittensor as bt
    from neurons.backend_client import ClaimsBackendClient
    from .bronze_generation import configured_bronze_preparer
    from .policy_runtime import policy_runtime_config
    from .silver_runtime import silver_runtime_config

    if int(row.get("rules_revision", 1)) > 1:
        from .rule_amendments import sync_current_rules
        row = sync_current_rules(backend, row)

    round_id = str(row["round_id"])
    document = _round_file(round_id)
    if row.get("evaluation_binding") is not None and document.get("binding") != row["evaluation_binding"]:
        raise ValueError("private evaluation binding differs from backend")
    configuration = document.get("configuration")
    from .operational_runtime import compatible as operational_compatible
    if (not isinstance(configuration, dict)
        or canonical_sha256(configuration) != row["configuration_sha256"]
        or document.get("configuration_sha256") != row["configuration_sha256"]
        or (configuration.get("competition_policy_runtime") != policy_runtime_config()
            and not operational_compatible(round_id,configuration,rules_revision=row.get('rules_revision',1))
            and not _payout_only_runtime_cutover(
                round_id, configuration,
                {**configuration, "competition_policy_runtime": policy_runtime_config()},
            ))
        or (configuration.get("scientific_scoring",{}).get("protocol_id")!="claims-source-task-v1" and configuration.get("silver_runtime") != silver_runtime_config())):
        raise ValueError("Bronze preparation runtime differs from frozen round")
    if configuration.get("scientific_scoring",{}).get("protocol_id")=="claims-source-task-v1":
        from .scientific_factory import create_source_preparer
        from .pdf_fetch import TrustedPdfFetcher
        client=hippius_s3_client(endpoint=_required("CLAIMS_HIPPIUS_ENDPOINT"),access_key_id=_required("CLAIMS_HIPPIUS_ACCESS_KEY_ID"),secret_access_key=_required("CLAIMS_HIPPIUS_SECRET_ACCESS_KEY"))
        fetcher=TrustedPdfFetcher(allowed_https_hosts=tuple(x for x in os.environ.get("CLAIMS_COMPETITION_PDF_HTTPS_HOSTS","").split(",") if x),
            allowed_s3_buckets=tuple(x for x in os.environ.get("CLAIMS_COMPETITION_PDF_S3_BUCKETS","").split(",") if x),s3_client=client,hippius_endpoint=_required("CLAIMS_HIPPIUS_ENDPOINT"))
        return SimpleNamespace(prepare_bronze=create_source_preparer(row,backend,configuration,fetcher),close=lambda:None)
    wallet = bt.Wallet(name=_required("CLAIMS_COMPETITION_WALLET_NAME"),
        hotkey=_required("CLAIMS_COMPETITION_WALLET_HOTKEY"),
        path=_required("CLAIMS_COMPETITION_WALLET_PATH"))
    if wallet.hotkey.ss58_address != _required("CLAIMS_COMPETITION_PUBLISHER_HOTKEY"):
        raise ValueError("Bronze wallet differs from configured signer")
    client = hippius_s3_client(endpoint=_required("CLAIMS_HIPPIUS_ENDPOINT"),
        access_key_id=_required("CLAIMS_HIPPIUS_ACCESS_KEY_ID"),
        secret_access_key=_required("CLAIMS_HIPPIUS_SECRET_ACCESS_KEY"))
    validator_client = ClaimsBackendClient(base_url=backend.base_url, wallet=wallet,
                                          network=str(row["network"]))
    return SimpleNamespace(prepare_bronze=configured_bronze_preparer(backend, validator_client, client),
                           close=lambda: None)


def create_controller_inputs(row: Mapping[str, Any], backend: Any) -> CompetitionControllerInputs:
    """Bind archive, signer, provisional judges and late-stage trusted receipts."""
    if int(row.get("rules_revision", 1)) > 1:
        from .rule_amendments import sync_current_rules
        row = sync_current_rules(backend, row)
    round_id = str(row["round_id"])
    document = _round_file(round_id)
    configuration = document.get("configuration")
    if not isinstance(configuration, dict):
        raise ValueError("trusted round file has no frozen configuration")
    if configuration.get("scientific_scoring", {}).get("protocol_id") != "claims-source-task-v1":
        validate_provisional_judge_routes(configuration, network=str(row["network"]))
    rules = FrozenWorkerRules(round_id, str(row["configuration_sha256"]), configuration,
                              rules_revision=int(row.get("rules_revision", 1)))
    if document.get("configuration_sha256") != rules.configuration_sha256:
        raise ValueError("trusted round file differs from frozen configuration")
    baseline = document.get("baseline_upload")
    reference = document.get("reference_upload")
    if not isinstance(baseline, dict) or (reference is not None and not isinstance(reference, dict)):
        raise ValueError("trusted round file has no sealed baseline receipt")
    if (baseline.get("package_sha256") != row.get("baseline_package_sha256")
        or (row.get("incumbent_hotkey") is not None
            and baseline.get("hotkey") != row["incumbent_hotkey"])):
        raise ValueError("controller baseline differs from frozen round")
    links = document.get("linked_pairs", [])
    if (not isinstance(links, list)
        or any(not isinstance(pair, list) or len(pair) != 3
               or any(not isinstance(value, str) or not value for value in pair)
               for pair in links)):
        raise ValueError("reviewed duplicate links are malformed")
    if links:
        raise ValueError("duplicate links must be reviewed after the intake lock")
    import bittensor as bt

    wallet = bt.Wallet(
        name=_required("CLAIMS_COMPETITION_WALLET_NAME"),
        hotkey=_required("CLAIMS_COMPETITION_WALLET_HOTKEY"),
        path=_required("CLAIMS_COMPETITION_WALLET_PATH"),
    )
    signer = wallet.hotkey
    expected_signer = _required("CLAIMS_COMPETITION_PUBLISHER_HOTKEY")
    if signer.ss58_address != expected_signer:
        raise ValueError("controller wallet differs from configured publication signer")
    operator = _required("CLAIMS_COMPETITION_OPERATOR_HOTKEY")
    owner = _required("CLAIMS_COMPETITION_OWNER_HOTKEY")
    client = hippius_s3_client(
        endpoint=_required("CLAIMS_HIPPIUS_ENDPOINT"),
        access_key_id=_required("CLAIMS_HIPPIUS_ACCESS_KEY_ID"),
        secret_access_key=_required("CLAIMS_HIPPIUS_SECRET_ACCESS_KEY"),
    )
    storage = HippiusPrivateStorage(
        client, _required("CLAIMS_HIPPIUS_PACKAGE_BUCKET"),
        _required("CLAIMS_HIPPIUS_LOG_BUCKET"),
    )
    papers = CompetitionPaperInputs(
        backend, round_id, str(row["reference_release_id"]),
        expected_pool_sha256=row.get("paper_pool_sha256"),
    )
    packages = CompetitionPackageResolver(backend, storage, baseline, reference)
    process_paper_scorer = None
    if configuration.get("scientific_scoring",{}).get("protocol_id")=="claims-source-task-v1":
        from .scientific_factory import create_scientific_policy
        policy=create_scientific_policy(row,backend,configuration)
        judge_usage_capture=JudgeUsageCapture()
        from .operational_runtime import active
        deployment=active(row)
        processes=deployment['runtime_settings'].get('scoring_processes') if deployment else None
        if processes is not None:
            from .scientific_processes import ScientificPaperProcesses
            process_paper_scorer=ScientificPaperProcesses(round_id=round_id,
                configuration_sha256=row['configuration_sha256'],
                rules_revision=int(row.get('rules_revision',1)), backend_url=backend.base_url,
                workers=processes, evidence_root=_required('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT'))
    else:
        routing = configuration.get("decision_routing")
        if not isinstance(routing, dict):
            raise ValueError("pilot Decisions routing is missing from frozen rules")
        judge_usage_capture = JudgeUsageCapture()
        policy = build_provisional_evaluation_policy(
            paper_inputs=papers,
            decision_api_key=_required(
                "JEV_API_KEY" if routing.get("provider") == "jev"
                else "CLAIMS_COMPETITION_DECISION_API_KEY"),
            weekly_budget_usd=float(configuration["weekly_budget_usd"]),
            worker_policy=configuration["worker_policy"],
            prescreen_fraction=float(routing["prescreen_acceptance_fraction"]),
            screen_threshold=float(routing["screen_confidence_threshold"]),
            decision_api_base=str(routing["api_base"]),
            decision_provider=str(routing.get("provider", "openai")),
            decision_model=str(routing.get("model", "gpt-6-luna")),
            judge_specs=configuration.get("judge_specs"),
            workflow_specs=configuration.get("workflow_specs"),
            judge_usage_sink=judge_usage_capture.record,
            rules_revision=int(row.get("rules_revision", 1)),
        )
    if policy.configuration_sha256 != rules.configuration_sha256 or policy.configuration != configuration:
        if not _payout_only_runtime_cutover(round_id, configuration, policy.configuration):
            raise ValueError("controller model runtime differs from frozen round")
        # The policy constructor validates the live source fingerprint. The
        # explicit payout-only audit above is the sole exception for this
        # already-frozen round; rebuilding it with replace() would rerun that
        # constructor check against the historical fingerprint.
        object.__setattr__(policy, "configuration", configuration)
        object.__setattr__(policy, "configuration_sha256", rules.configuration_sha256)
    netuid = int(_required("CLAIMS_COMPETITION_NETUID"))
    from neurons.backend_client import ClaimsBackendClient
    from .bronze_generation import configured_bronze_preparer
    from .consensus_runner import CompetitionConsensusRunner
    validator_client = (ClaimsBackendClient(base_url=backend.base_url, wallet=wallet, network=str(row["network"]))
        if hasattr(backend, "base_url") else None)
    public = row.get("rules_public", {}).get("policy", {})
    bronze = (configured_bronze_preparer(backend, validator_client, client)
              if public.get("bronze", {}).get("mode") == "after_reveal" else None)
    chain_network = _required("CLAIMS_ARCHIVE_SUBTENSOR_NETWORK")
    chain = BittensorArchive(LazySubtensor(lambda: bt.Subtensor(network=chain_network)))
    consensus = (CompetitionConsensusRunner(backend=backend, validator_client=validator_client,
        wallet=wallet, chain=chain, netuid=netuid, network=str(row["network"]))
        if public.get("review_execution") == "controller" else None)
    def resolve_teams(rid):
        saved = backend.runtime_request(rid, "/teams")
        if saved is not None:
            return saved
        graph = chain.subtensor.metagraph(netuid=netuid, block=int(backend.get_round(rid)["deadline_block"]))
        payload = {"netuid": netuid,
            "members": [{"hotkey": str(n.hotkey), "coldkey": str(n.coldkey)} for n in graph.neurons],
            "reviewed_code_links": _team_code_links(backend, rid)}
        try:
            payload['uid_by_hotkey'] = _registered_uids(graph.neurons)
        except ValueError:
            # Optional display metadata cannot block team resolution or intake.
            import logging
            logging.getLogger(__name__).warning('Registration UID metadata unavailable; retaining team identity snapshot')
        return backend.runtime_request(rid, "/teams", payload)
    return CompetitionControllerInputs(
        archive=chain, chain=chain, netuid=netuid, signer=signer,
        operator_hotkey=operator, paper_inputs=papers, packages=packages,
        evaluation=policy, weekly_budget_usd=float(configuration["weekly_budget_usd"]),
        process_paper_scorer=process_paper_scorer,
        judge_usage_capture=judge_usage_capture,
        identity_preparer=resolve_teams, consensus_runner=consensus,
        rules_revision=int(row.get("rules_revision", 1)),
        bronze_preparer=bronze,
        linked_pairs=(), duplicate_review_reader=lambda rid: _duplicate_links(backend, rid),
        qualified_voters=lambda rid: _voters(backend, rid),
        audited_finalists=lambda rid: _final_audit(
            backend, chain, rid, owner_hotkey=owner, operator_hotkey=operator,
            fetch_package=packages,
        ),
    )
