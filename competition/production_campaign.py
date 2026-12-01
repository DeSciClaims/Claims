"""Pinned, restartable production campaigns using the existing isolated worker."""
from dataclasses import replace
from datetime import UTC, datetime
import gzip
import hashlib
import json
from pathlib import Path

from .handoff_controller import fetch_round_publication
from .production_handoff import FilesystemProductionReleaseStore
from .production_reader import ActiveProductionPackage
from .production_checkpoints import ProductionExecutionCheckpoints
from .pilot_production_worker_factory import create_production_worker
from .pilot_worker_factory import _required
from .publication import canonical_sha256, FROZEN_FIELDS
from .weight_heartbeat import verify_weekly_receipt
from .final_stage import effective_final_stage


class PinnedCampaignReader:
    """A corpus pass pins a published winner without a global production handoff."""
    def __init__(self, active):
        self.active = active

    def read_active(self):
        return self.active


class CampaignCheckpoints(ProductionExecutionCheckpoints):
    # Scientific transport may contain escaped CSV text; decoded packages are
    # independently limited to 210 MB by the mechanical delivery checker.
    max_bytes = 1_280_000_000
    attempt_numbers = (1, 2, 3)


class CampaignBackend:
    def __init__(self, backend, campaign, storage):
        self.backend, self.campaign, self.storage = backend, campaign, storage

    def action(self, action, **payload):
        return self.backend._request("POST",
            "/internal/competition/production/campaigns/action",
            {"action": action, "payload": {"campaign_id": self.campaign["campaign_id"], **payload}})

    def pending_production_papers(self, **kwargs):
        # Sealing a campaign has already created its exact target jobs.
        return []

    def claim_production_job(self, **kwargs):
        if kwargs["network"] != self.campaign["network"] or kwargs["receipt_sha256"] != self.campaign["receipt_sha256"]:
            raise ValueError("campaign claim differs from pinned release")
        return self.action("claim", worker_id=kwargs["worker_id"], lease_seconds=kwargs["lease_seconds"])

    def list_rounds(self, *args, **kwargs):
        return self.backend.list_rounds(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def complete_production_job(self, job_id, *, result, **kwargs):
        metadata = dict(result)
        artifact = metadata.pop("artifact", None)
        if artifact is not None:
            # Preserve original JSON text and CSV strings in a lossless envelope.
            raw = json.dumps(artifact, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
            digest = hashlib.sha256(raw).hexdigest()
            compressed = gzip.compress(raw, mtime=0)
            key = f"production/{self.campaign['network']}/{self.campaign['campaign_id']}/{job_id}/{digest}.json.gz"
            client = self.storage.s3_client
            bucket = self.storage.log_bucket
            client.put_object(Bucket=bucket, Key=key, Body=compressed,
                ContentType="application/gzip",
                Metadata={"sha256": hashlib.sha256(compressed).hexdigest(), "artifact-sha256": digest})
            # Successful completion is acknowledged only after a full authenticated
            # readback. Upload retries reuse the same content-addressed object.
            response = client.get_object(Bucket=bucket, Key=key)
            body = response["Body"]
            try:
                observed = hashlib.sha256()
                while chunk := body.read(1024 * 1024):
                    observed.update(chunk)
            finally:
                body.close()
            if observed.hexdigest() != hashlib.sha256(compressed).hexdigest():
                raise RuntimeError("campaign artifact archive readback mismatch")
            metadata["output_receipt"] = {"bucket": bucket, "object_key": key,
                "sha256": digest, "compressed_sha256": observed.hexdigest(),
                "byte_length": len(raw), "compressed_byte_length": len(compressed),
                "output_schema": self.campaign["output_schema"]}
        return self.action("complete", job_id=job_id, result=metadata, **kwargs)


def create_campaign_worker(backend, *, backend_url, campaign_id, network, worker_id):
    campaign = backend._request("POST", "/internal/competition/production/campaigns/action",
        {"action": "get", "payload": {"campaign_id": campaign_id}})
    if campaign["network"] != network or campaign["state"] not in {"ready", "running", "completed"}:
        raise ValueError("campaign is not sealed and runnable")
    base = create_production_worker(backend, network=network, worker_id=worker_id)
    # A campaign has its own verified pointer. Global winner handoffs cannot
    # replace its package or affect already-running corpus passes.
    root = Path(_required("CLAIMS_COMPETITION_PRODUCTION_ROOT")) / "campaigns" / campaign_id
    publication = fetch_round_publication(backend_url=backend_url, round_id=campaign["round_id"])
    if (publication["bundle_sha256"] != campaign["receipt_sha256"]
        or publication["bundle"]["configuration_sha256"] != campaign["configuration_sha256"]):
        raise ValueError("campaign differs from signed publication")
    bundle = verify_weekly_receipt(publication,
        expected_signer_hotkey=_required("CLAIMS_COMPETITION_PUBLISHER_HOTKEY"), network=network)
    record = backend.get_round(campaign["round_id"])
    stages = backend.list_stages(campaign["round_id"])
    final_name = effective_final_stage(stages)
    final = next(s for s in stages if s["stage"] == final_name)
    results = bundle["results"]
    if (record.get("status") != "published"
        or any(record.get(field) != bundle.get(field) for field in FROZEN_FIELDS)
        or canonical_sha256(record["rules_public"]) != bundle["rules_sha256"]
        or results.get("decision") != "new_crown"
        or results.get("winner_hotkey") != campaign["hotkey"]
        or results.get("production_hotkey") != campaign["hotkey"]
        or not any(e.get("hotkey") == campaign["hotkey"]
            and e.get("package_sha256") == campaign["package_sha256"]
            and e.get("role") == "challenger" for e in final["entries"])):
        raise ValueError("campaign differs from published winner and frozen final stage")
    uploads = [u for u in backend.list_submissions(campaign["round_id"])
        if u.get("hotkey") == campaign["hotkey"] and u.get("package_sha256") == campaign["package_sha256"]
        and u.get("status") in {"accepted", "evaluating", "finished"}]
    if len(uploads) != 1 or not isinstance(uploads[0].get("manifest"), dict):
        raise ValueError("campaign winner has no unique sealed upload")
    package = base.logs.package_for_submission(uploads[0])
    if hashlib.sha256(package).hexdigest() != campaign["package_sha256"]:
        raise ValueError("campaign package checksum mismatch")
    store = FilesystemProductionReleaseStore(root)
    store._write_atomic(root / (campaign["package_sha256"] + ".zip"), package)
    store._write_atomic(root / "campaign-pin.json", json.dumps({
        "purpose": "corpus_campaign", "campaign_id": campaign_id,
        **{k: campaign[k] for k in ("round_id", "receipt_sha256", "package_sha256", "configuration_sha256", "manifest_sha256")}
    }, sort_keys=True).encode())
    now = datetime.now(UTC)
    active = ActiveProductionPackage(campaign["round_id"], campaign["receipt_sha256"],
        campaign["hotkey"], campaign["package_sha256"], now, now, None, package, uploads[0]["manifest"])
    reader = PinnedCampaignReader(active)
    logs = replace(base.logs, max_log_attempts=3)
    adapter = CampaignBackend(backend, campaign, logs)
    def policy_for_release(release):
        if release.package_sha256 != campaign["package_sha256"] or release.receipt_sha256 != campaign["receipt_sha256"]:
            raise ValueError("campaign package changed")
        policy = campaign["worker_policy"]
        # The full configuration is fixed by its signed hash; callers preparing
        # campaigns supply that exact configuration, not an edited worker policy.
        if policy["inference_base_url"] != _required("CLAIMS_PRODUCTION_INFERENCE_BASE_URL"):
            raise ValueError("campaign inference gateway differs from deployed gateway")
        return policy
    coordinator = replace(base, backend=adapter, reader=reader, logs=logs,
        rules_for_release=policy_for_release, output_schema=campaign["output_schema"],
        checkpoints=CampaignCheckpoints(root / "checkpoints"))
    return coordinator, adapter
