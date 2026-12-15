"""Trusted controller adapter for locking uploads against block D.

The controller process holds archive-node, backend, and Hippius credentials.
None of these objects are available in the miner worker VM.
"""

from __future__ import annotations

import json
import hashlib
import gzip
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping, Protocol

from .commitments import ArchiveSnapshot, build_archive_snapshot


class ArchiveReader(Protocol):
    def get_block_hash(self, block: int) -> str: ...

    def get_commitment_metadata(
        self, netuid: int, hotkey_ss58: str, block: int | None = None,
    ) -> Mapping[str, Any] | str: ...


class CompetitionBackend:
    supports_rules_revisions = True

    def __init__(self, *, base_url: str, controller_token: str) -> None:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
            raise ValueError("backend URL must be HTTPS or loopback")
        if not controller_token:
            raise ValueError("competition controller token is required")
        self.base_url = base_url.rstrip("/")
        self.controller_token = controller_token

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None,
        *, not_found_none: bool = False, compress: bool = False,
    ) -> Any:
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        headers = {
            "Authorization": "Bearer " + self.controller_token,
            "Content-Type": "application/json",
        }
        if compress:
            if body is None:
                raise ValueError("compressed request needs a body")
            body = gzip.compress(body, compresslevel=6, mtime=0)
            headers["Content-Encoding"] = "gzip"
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and not_found_none:
                return None
            raise RuntimeError(f"competition backend returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise RuntimeError("competition backend is unavailable") from exc

    def runtime_request(self, round_id: str, suffix: str, payload: dict | None = None):
        return self._request("GET" if payload is None else "POST",
            "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + suffix, payload)

    def get_round(self, round_id: str) -> dict[str, Any]:
        return self._request("GET", "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe=""))

    def list_rule_amendments(self, round_id: str, *, limit: int = 25,
                             before_revision: int | None = None) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise ValueError("invalid rule amendment page size")
        query = {"limit": limit}
        if before_revision is not None:
            query["before_revision"] = before_revision
        return self._request("GET", "/public/competition/rounds/"
            + urllib.parse.quote(round_id, safe="") + "/rules/amendments?"
            + urllib.parse.urlencode(query))

    def list_pending_rounds(self, network: str) -> list[dict[str, Any]]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        return self._request("GET", "/internal/competition/rounds?network=" + network)

    def recurrence_state(self, network: str) -> dict[str, Any]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        return self._request("GET", "/internal/competition/recurrence-state?network=" + network)

    def evaluation_gate(self, round_id: str) -> dict[str, Any]:
        return self._request("GET", "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/evaluation-gate")

    def bind_evaluation(self, round_id: str, binding: dict[str, Any]) -> dict[str, Any]:
        return self.runtime_request(round_id, "/evaluation-binding", {"binding": binding})

    def close_empty_round(self, round_id: str) -> dict[str, Any]:
        return self.runtime_request(round_id, "/no-contest", {})

    def list_published_rounds(self, network: str) -> list[dict[str, Any]]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        return self._request("GET", "/internal/competition/rounds/published?network=" + network + "&view=handoff")

    def enqueue_production_job(self, job: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/internal/competition/production/jobs", job)

    def pending_production_papers(
        self, *, network: str, receipt_sha256: str,
        created_after: str, limit: int,
    ) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({
            "network": network, "receipt_sha256": receipt_sha256,
            "created_after": created_after, "limit": limit,
        })
        return self._request(
            "GET", "/internal/competition/production/papers/pending?" + query,
        )

    def claim_production_job(
        self, *, network: str, receipt_sha256: str, worker_id: str,
        lease_seconds: int,
    ) -> dict[str, Any] | None:
        return self._request("POST", "/internal/competition/production/jobs/claim", {
            "network": network, "receipt_sha256": receipt_sha256,
            "worker_id": worker_id, "lease_seconds": lease_seconds,
        })

    def complete_production_job(
        self, job_id: str, *, worker_id: str, lease_token: str,
        result: dict[str, Any], log_object_key: str,
    ) -> dict[str, bool]:
        return self._request(
            "POST", "/internal/competition/production/jobs/"
            + urllib.parse.quote(job_id, safe="") + "/complete", {
                "worker_id": worker_id, "lease_token": lease_token,
                "result": result, "log_object_key": log_object_key,
            },
        )

    def completed_production_jobs(
        self, *, network: str, after_job_id: str = "", limit: int = 100,
    ) -> list[dict[str, Any]]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        query = urllib.parse.urlencode({
            "network": network, "after_job_id": after_job_id, "limit": limit,
        })
        return self._request(
            "GET", "/internal/competition/production/jobs/completed?" + query,
        )

    def completed_production_result(self, *, network: str, job_id: str) -> dict[str, Any]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        query = urllib.parse.urlencode({"network": network})
        return self._request(
            "GET", "/internal/competition/production/jobs/"
            + urllib.parse.quote(job_id, safe="") + "/result?" + query,
        )

    def production_graph(self, *, network: str, job_id: str) -> dict[str, Any]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        query = urllib.parse.urlencode({"network": network})
        return self._request(
            "GET", "/internal/competition/production/jobs/"
            + urllib.parse.quote(job_id, safe="") + "/graph?" + query,
        )

    def production_health(self, *, network: str, receipt_sha256: str) -> dict[str, Any]:
        if network not in {"mainnet", "testnet"}:
            raise ValueError("unknown competition network")
        query = urllib.parse.urlencode({
            "network": network, "receipt_sha256": receipt_sha256,
        })
        return self._request("GET", "/internal/competition/production/health?" + query)

    def retry_terminal_production_job(
        self, *, job_id: str, receipt_sha256: str, reason: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST", "/internal/competition/production/jobs/"
            + urllib.parse.quote(job_id, safe="") + "/retry", {
                "receipt_sha256": receipt_sha256, "reason": reason,
            },
        )

    def create_round(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/internal/competition/rounds", payload)

    def list_submissions(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/submissions"
        return self._request("GET", path)

    def list_duplicate_disputes(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/duplicate-disputes"
        return self._request("GET", path)

    def private_duplicate_disputes(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/duplicate-disputes/private"
        return self._request("GET", path)

    def review_duplicate_dispute(
        self, round_id: str, *, hotkey: str, status: str, public_explanation: str,
    ) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/duplicate-disputes/review"
        return self._request("POST", path, {
            "hotkey": hotkey, "status": status,
            "public_explanation": public_explanation,
        })

    def worker_inference_cost_summary(self, round_id: str) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/costs"
        return self._request("GET", path)

    def worker_cost_ledger(self, round_id: str) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/cost-ledger"
        return self._request("GET", path)

    def qualification_snapshot(self, round_id: str, hotkeys: list[str]) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/qualification"
        return self._request("POST", path, {"hotkeys": hotkeys})

    def lock_round(self, round_id: str, snapshot: ArchiveSnapshot) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/lock"
        return self._request("POST", path, {
            "archive_block": snapshot.block,
            "archive_block_hash": snapshot.block_hash,
            "selected": list(snapshot.selected),
        })

    def reveal_sample(self, round_id: str, receipt: dict[str, Any]) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/sample"
        return self._request("POST", path, receipt)

    def list_sample(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/sample"
        return self._request("GET", path)

    def list_paper_pool(self, round_id: str, *, reference_release_id: str) -> list[dict[str, Any]]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/paper-pool?reference_release_id="
                + urllib.parse.quote(reference_release_id, safe=""))
        return self._request("GET", path)

    def get_scientific_source(self,round_id,paper_id):
        return self._request("GET","/internal/competition/scientific/sources/"+
            urllib.parse.quote(round_id,safe="")+"/"+urllib.parse.quote(paper_id,safe=""))

    def get_bronze_source(
        self, round_id: str, *, stage: str, paper_id: str,
        reference_release_id: str,
    ) -> dict[str, Any]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/bronze/" + urllib.parse.quote(stage, safe="")
                + "/" + urllib.parse.quote(paper_id, safe="")
                + "?reference_release_id=" + urllib.parse.quote(reference_release_id, safe=""))
        return self._request("GET", path)

    def mark_duplicates(self, round_id: str, verdicts: list[dict[str, Any]]) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/duplicates"
        return self._request("POST", path, {"verdicts": verdicts})

    def enqueue_jobs(self, round_id: str, jobs: list[dict[str, Any]], *,
                     expected_configuration_sha256: str | None = None,
                     expected_rules_revision: int | None = None) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/jobs"
        payload = {"jobs": jobs}
        if expected_configuration_sha256 is not None:
            payload["expected_configuration_sha256"] = expected_configuration_sha256
        if expected_rules_revision is not None:
            payload["expected_rules_revision"] = expected_rules_revision
        return self._request("POST", path, payload)

    def list_stages(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/stages"
        return self._request("GET", path)

    def start_stage(
        self, round_id: str, stage: str, entries: list[dict[str, Any]],
        *, expected_configuration_sha256: str | None = None,
        expected_rules_revision: int | None = None,
    ) -> dict[str, Any]:
        if stage not in {"prescreen", "screen", "final", "week_one"}:
            raise ValueError("unknown competition stage")
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + stage)
        payload = {"entries": entries}
        if expected_configuration_sha256 is not None:
            payload["expected_configuration_sha256"] = expected_configuration_sha256
        if expected_rules_revision is not None:
            payload["expected_rules_revision"] = expected_rules_revision
        return self._request("POST", path, payload)

    def start_reference_rerun(
        self, round_id: str, reference: Mapping[str, Any],
        *, expected_configuration_sha256: str | None = None,
        expected_rules_revision: int | None = None,
    ) -> dict[str, Any]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/reference-rerun")
        payload = {key: reference[key] for key in ("hotkey", "package_sha256", "team_id")}
        if expected_configuration_sha256 is not None:
            payload["expected_configuration_sha256"] = expected_configuration_sha256
        if expected_rules_revision is not None:
            payload["expected_rules_revision"] = expected_rules_revision
        return self._request("POST", path, payload)

    def list_stage_scores(self, round_id: str, stage: str) -> list[dict[str, Any]]:
        if stage not in {"prescreen", "screen", "final", "week_one", "rerun"}:
            raise ValueError("unknown competition stage")
        base = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + stage + "/scores")
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self._request("GET", base + f"?limit=1000&offset={offset}")
            rows.extend(page["scores"])
            if page["next_offset"] is None:
                return rows
            if page["next_offset"] <= offset:
                raise RuntimeError("competition score pagination did not advance")
            offset = page["next_offset"]

    def list_stage_pairs(self, round_id: str, stage: str) -> list[dict[str, Any]]:
        if stage not in {"prescreen", "screen", "final", "week_one", "rerun"}:
            raise ValueError("unknown competition stage")
        base = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + stage + "/pairs")
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self._request("GET", base + f"?limit=1000&offset={offset}")
            rows.extend(page["pairs"])
            if page["next_offset"] is None:
                return rows
            if page["next_offset"] <= offset:
                raise RuntimeError("competition pair pagination did not advance")
            offset = page["next_offset"]

    def request_common_replacement(self,round_id,stage,exclusion_receipt):
        scope='/'.join(urllib.parse.quote(v,safe='') for v in (round_id,stage))
        status=self._request('GET','/internal/competition/scientific/stages/'+scope+'/recovery')
        return self._request('POST','/internal/competition/scientific/replacements/'+scope,{
            'exclusion_receipt':exclusion_receipt,'expected_sample_revision':status['sample_revision'],
            'next_precommitted_paper_id':status['next_precommitted_paper_id']})

    def complete_scientific_stage(self,round_id,stage):
        scope='/'.join(urllib.parse.quote(v,safe='') for v in (round_id,stage))
        return self._request('POST','/internal/competition/scientific/stages/'+scope+'/complete',{})

    def record_pair_score(
        self, round_id: str, stage: str, payload: dict[str, Any],
    ) -> dict[str, Any]:
        if stage not in {"prescreen", "screen", "final", "week_one", "rerun"}:
            raise ValueError("unknown competition stage")
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + stage + "/pairs")
        return self._request("POST", path, payload)

    def freeze_gold_voters(self, round_id: str, voters: list[dict[str, str]]) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/gold/voters"
        return self._request("POST", path, {"voters": voters})

    def list_gold_known_answer_candidates(self, round_id: str) -> list[dict[str, Any]]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/gold/known-answer-candidates")
        return self._request("GET", path)

    def create_gold_cases(self, round_id: str, cases: list[dict[str, Any]]) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/gold/cases"
        return self._request("POST", path, {"cases": cases})

    def list_gold_cases(self, round_id: str, *, include_answers: bool = False) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/gold/cases"
        if include_answers:
            path += "?include_answers=true"
        return self._request("GET", path)

    def list_gold_voters(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/gold/voters"
        return self._request("GET", path)

    def list_gold_votes(self, round_id: str) -> list[dict[str, Any]]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/gold/votes"
        return self._request("GET", path)

    def close_gold_voting(self, round_id: str) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/gold/close"
        return self._request("POST", path)

    def claim_job(self, round_id: str, *, worker_id: str, lease_seconds: int, hotkey: str | None = None, stage: str | None = None,
                  expected_configuration_sha256: str | None = None,
                  expected_rules_revision: int | None = None) -> dict[str, Any] | None:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/jobs/claim"
        payload = {"worker_id": worker_id, "lease_seconds": lease_seconds}
        if hotkey is not None:
            payload["hotkey"] = hotkey
        if stage is not None:
            payload["stage"] = stage
        if expected_configuration_sha256 is not None:
            payload["expected_configuration_sha256"] = expected_configuration_sha256
        if expected_rules_revision is not None:
            payload["expected_rules_revision"] = expected_rules_revision
        return self._request("POST", path, payload)

    def defer_job(self, job_id: str, *, worker_id: str, lease_token: str) -> bool:
        result = self._request("POST", "/internal/competition/jobs/"
            + urllib.parse.quote(job_id, safe="") + "/defer", {
                "worker_id":worker_id,"lease_token":lease_token})
        return result["deferred"]

    def ready_papers(self, round_id: str, stage: str, *, limit: int = 32) -> list[str]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + urllib.parse.quote(stage, safe="") + "/ready-papers?limit=" + str(limit))
        return self._request("GET", path)

    def list_paper_jobs(self, round_id: str, stage: str, paper_id: str) -> list[dict[str, Any]]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + urllib.parse.quote(stage, safe="")
                + "/papers/" + urllib.parse.quote(paper_id, safe="") + "/jobs")
        return self._request("GET", path)

    def get_paper_evaluation(self, round_id: str, stage: str, paper_id: str) -> dict[str, Any] | None:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + urllib.parse.quote(stage, safe="")
                + "/papers/" + urllib.parse.quote(paper_id, safe="") + "/evaluation")
        return self._request("GET", path, not_found_none=True)

    def list_evaluation_provenance(self, round_id: str, stage: str) -> list[dict[str, Any]]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + urllib.parse.quote(stage, safe="") + "/evaluation-provenance")
        rows = []
        while True:
            page = self._request("GET", path + "?limit=1000&offset=" + str(len(rows)))
            if not isinstance(page, list) or len(rows) + len(page) > 100_000:
                raise ValueError("invalid evaluation provenance page")
            rows.extend(page)
            if len(page) < 1000:
                return rows

    def rules_snapshot(self, round_id: str, revision: int) -> dict[str, Any]:
        path = "/public/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/rules"
        return self._request("GET", path + "?revision=" + str(revision))

    def rules_amendments(self, round_id: str) -> dict[str, Any]:
        path = "/public/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/rules/amendments?limit=100"
        result = self._request("GET", path)
        rows = list(result["amendments"])
        while len(result["amendments"]) == 100:
            result = self._request("GET", path + "&before_revision=" + str(rows[-1]["to_revision"]))
            rows.extend(result["amendments"])
            if len(rows) > 1000:
                raise ValueError("rules amendment history exceeds limit")
        return {**result, "amendments": rows}

    def freeze_paper_evaluation(
        self, round_id: str, stage: str, paper_id: str,
        *, input_sha256: str, result_private: dict[str, Any],
        expected_configuration_sha256: str | None = None,
        expected_rules_revision: int | None = None,
    ) -> dict[str, Any]:
        path = ("/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="")
                + "/stages/" + urllib.parse.quote(stage, safe="")
                + "/papers/" + urllib.parse.quote(paper_id, safe="") + "/evaluation")
        payload = {
            "input_sha256": input_sha256, "result_private": result_private,
        }
        if expected_configuration_sha256 is not None:
            payload["expected_configuration_sha256"] = expected_configuration_sha256
        if expected_rules_revision is not None:
            payload["expected_rules_revision"] = expected_rules_revision
        return self._request("POST", path, payload)

    def complete_job(
        self, job_id: str, *, worker_id: str, lease_token: str,
        result: dict[str, Any], log_object_key: str | None,
    ) -> dict[str, Any]:
        path = "/internal/competition/jobs/" + urllib.parse.quote(job_id, safe="") + "/complete"
        return self._request("POST", path, {
            "worker_id": worker_id, "lease_token": lease_token,
            "result": result, "log_object_key": log_object_key,
        })

    def record_score(self, job_id: str, score: dict[str, Any]) -> dict[str, Any]:
        path = "/internal/competition/jobs/" + urllib.parse.quote(job_id, safe="") + "/score"
        return self._request("POST", path, score)

    def publish_round(self, round_id: str, signed_receipt: dict[str, Any]) -> dict[str, Any]:
        path = "/internal/competition/rounds/" + urllib.parse.quote(round_id, safe="") + "/publish"
        return self._request("POST", path, signed_receipt, compress=True)


def read_sealed_package(
    s3_client: Any, *, bucket: str, upload: Mapping[str, Any],
    max_package_bytes: int = 100_000_000,
) -> bytes:
    """Read only the sealed object in a private receipt, bounded in memory."""
    key = str(upload["package_object_key"])
    if not key.startswith("sealed/") or ".." in key or not bucket:
        raise ValueError("invalid sealed package location")
    expected_size = int(upload["package_size_bytes"])
    if not 0 < expected_size <= max_package_bytes:
        raise ValueError("package exceeds controller size limit")
    response = s3_client.get_object(Bucket=bucket, Key=key)
    if int(response.get("ContentLength", -1)) != expected_size:
        raise ValueError("sealed package length differs from upload receipt")
    body = response["Body"]
    try:
        package = body.read(expected_size + 1)
    finally:
        body.close()
    if len(package) != expected_size or hashlib.sha256(package).hexdigest() != upload["package_sha256"]:
        raise ValueError("sealed package differs from upload receipt")
    return package


def snapshot_round(
    *, round_record: Mapping[str, Any], submissions: list[dict[str, Any]],
    archive: ArchiveReader, netuid: int,
    package_for_upload: Callable[[Mapping[str, Any]], bytes],
    qualified_hotkey: Callable[[str], bool],
) -> ArchiveSnapshot:
    """Build the lock payload from trusted archive and frozen qualification data."""
    if round_record["status"] != "open":
        raise ValueError("round must be open before lock")
    block = int(round_record["deadline_block"])
    if netuid < 0:
        raise ValueError("netuid must be nonnegative")
    block_hash = archive.get_block_hash(block)
    if not block_hash:
        raise RuntimeError("archive node has not finalized the deadline block")

    def public_key(hotkey: str) -> bytes:
        from bittensor_wallet import Keypair

        key = Keypair(ss58_address=hotkey).public_key
        if not isinstance(key, bytes) or len(key) != 32:
            raise ValueError("invalid hotkey public key")
        return key

    return build_archive_snapshot(
        deadline_block=block,
        block_hash=block_hash,
        uploads=submissions,
        commitment_for_hotkey=lambda hotkey, at_block: archive.get_commitment_metadata(
            netuid, hotkey, block=at_block,
        ),
        package_for_upload=package_for_upload,
        hotkey_public_key=public_key,
        qualified_hotkey=qualified_hotkey,
    )
