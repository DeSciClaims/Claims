import gzip
import hashlib
import io
import json
from dataclasses import dataclass
from types import SimpleNamespace
import pytest
from competition import production_campaign
from competition.production_campaign import CampaignBackend
from test_competition_production_runner import _active, _lease, Keys, Execution, Logs, Results, PDF
from competition.production_runner import run_production_paper
from test_competition_production_handoff import _fixture, PACKAGE, PACKAGE_SHA, MANIFEST


def test_scientific_production_requests_new_schema_and_keeps_failed_original():
    active = _active()
    artifact = {"schema_version": "claims_scientific_package_v2", "extraction_json": "{}", "csv_files": {}}
    execution, keys = Execution(artifact), Keys()
    results = Results(keys)
    result = run_production_paper(active, _lease(active), network="testnet", worker_id="worker",
        fetch_pdf=lambda *args: PDF, keys=keys, execution=execution, logs=Logs(), results=results,
        inference_base_url="https://gateway.example/v1", allowed_models=("example/model",),
        token_limit=1000, dollar_limit=1.0, output_schema="scientific_result_v1.1")
    assert execution.request["output_schema"] == "scientific_result_v1.1"
    assert result["status"] == "invalid_output" and result["artifact"] == artifact
    assert keys.revoked


def test_campaign_archives_losslessly_before_acknowledgement():
    calls, objects = [], {}
    class Storage:
        def put_object(self, **kw):
            objects[kw["Key"]] = kw["Body"]
        def get_object(self, **kw):
            return {"Body": io.BytesIO(objects[kw["Key"]])}
    class Backend:
        def _request(self, method, path, payload):
            calls.append(payload)
            assert len(objects) == 1
            return {"completed": True}
    adapter = CampaignBackend(Backend(),
        {"campaign_id": "campaign", "network": "mainnet", "output_schema": "scientific_result_v1.1"},
        SimpleNamespace(s3_client=Storage(), log_bucket="private"))
    artifact = {"extraction_json": '{ "value": 1.00 }\n', "csv_files": {"table.csv": 'a,b\r\n"µ",1\r\n'}}
    result = {"status": "completed", "artifact": artifact}
    assert adapter.complete_production_job("a"*64, result=result,
        worker_id="worker", lease_token="lease", log_object_key="log")["completed"]
    raw = gzip.decompress(next(iter(objects.values())))
    assert json.loads(raw) == artifact
    metadata = calls[0]["payload"]["result"]
    assert "artifact" not in metadata
    assert metadata["output_receipt"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["artifact"] == artifact


def test_campaign_fault_guard_stops_admissions_before_finishing_batch(tmp_path, monkeypatch):
    from scripts import run_production_campaign as cli
    from test_competition_production_worker_service import batch_worker
    worker = batch_worker(size=50)
    monkeypatch.setattr(type(worker), "check_ready", lambda _: {"available_slots":3,"worker_slots":3})
    monkeypatch.setattr(type(worker), "_run_claimed", lambda *a: {"status":"build_failed"})
    class Adapter:
        state = "ready"
        def action(self, action):
            if action == "pause": self.state = "paused"
            return {"state":self.state}
    adapter=Adapter()
    monkeypatch.setattr(cli, "create_campaign_worker", lambda *a, **kw:(worker,adapter))
    monkeypatch.setenv("CLAIMS_COMPETITION_PRODUCTION_ROOT",str(tmp_path))
    monkeypatch.setenv("CLAIMS_COMPETITION_CONTROLLER_TOKEN","controller")
    monkeypatch.setattr("sys.argv",["campaign","--campaign-id","corpus","--network","testnet",
        "--backend-url","https://api.example","--worker-id","worker","--max-attempts","50"])
    with pytest.raises(RuntimeError,match="production batch paused"): cli.main()
    assert adapter.state == "paused"
    assert 5 <= len(worker.backend.claims) <= 7


def test_third_scientific_attempt_retains_both_prior_budgets_and_checkpoints(tmp_path):
    from competition.production_campaign import CampaignCheckpoints
    active = _active()
    lease = {**_lease(active), "attempts":3, "result_private":{
        "status":"infrastructure_fault", "billing_observed":True,
        "prompt_and_completion_tokens":200, "inference_cost_usd":0.2,
        "prior_attempts":[{"billing_observed":True,
            "prompt_and_completion_tokens":100,"inference_cost_usd":0.1}]}}
    keys=Keys(expected_tokens=700,expected_dollars=0.7)
    execution=Execution({"schema_version":"claims_scientific_package_v2",
        "extraction_json":"{}","csv_files":{}})
    checkpoints=CampaignCheckpoints(tmp_path)
    class AcknowledgedResults(Results):
        def complete_production_job(self,*args,**kwargs):
            super().complete_production_job(*args,**kwargs)
            return {"completed":True}
    result=run_production_paper(active,lease,network="testnet",worker_id="worker",
        fetch_pdf=lambda *a:PDF,keys=keys,execution=execution,logs=Logs(),results=AcknowledgedResults(keys),
        inference_base_url="https://gateway.example/v1",allowed_models=("example/model",),
        token_limit=1000,dollar_limit=1.0,output_schema="scientific_result_v1.1",
        checkpoints=checkpoints)
    assert keys.created and keys.revoked
    assert execution.request["inference"]["budget"]["remaining_tokens"]==700
    assert execution.request["inference"]["budget"]["remaining_dollar_limit_usd"]==pytest.approx(0.7)
    assert result["token_limit"]==700 and checkpoints.find(lease["job_id"]) is None


@pytest.mark.parametrize("tamper", [None, "signature", "package", "final_stage", "round_rules", "duplicate_upload"])
def test_campaign_pin_verifies_signed_winner_before_writing(tmp_path, monkeypatch, tamper):
    signer, record, stage, receipt = _fixture()
    campaign = {"campaign_id": "corpus", "network": "testnet", "state": "ready",
        "round_id": "week2", "receipt_sha256": receipt["bundle_sha256"],
        "configuration_sha256": record["configuration_sha256"], "hotkey": "winner",
        "package_sha256": PACKAGE_SHA, "manifest_sha256": "7"*64,
        "output_schema": "scientific_result_v1.1", "worker_policy": {}}
    upload = {"hotkey": "winner", "package_sha256": PACKAGE_SHA,
        "status": "accepted", "manifest": MANIFEST}
    if tamper == "signature":
        receipt["bundle"]["results"]["winner_hotkey"] = "other"
    if tamper == "final_stage":
        stage["entries"][0]["package_sha256"] = "8"*64
    if tamper == "round_rules":
        record["rules_public"]["network"] = "mainnet"
    class Backend:
        def _request(self, *args): return campaign
        def get_round(self, *args): return record
        def list_stages(self, *args): return [stage]
        def list_submissions(self, *args): return [upload, upload] if tamper == "duplicate_upload" else [upload]
    @dataclass
    class Coordinator:
        backend: object = None
        reader: object = None
        rules_for_release: object = None
        output_schema: str = "agent_v1"
        checkpoints: object = None
        logs: object = None
    @dataclass
    class PinnedLogs:
        package_for_submission: object
        max_log_attempts: int = 2
    base = Coordinator(logs=PinnedLogs(package_for_submission=lambda _: b"changed" if tamper == "package" else PACKAGE))
    monkeypatch.setattr(production_campaign, "create_production_worker", lambda *a, **kw: base)
    monkeypatch.setattr(production_campaign, "fetch_round_publication", lambda **kw: receipt)
    monkeypatch.setenv("CLAIMS_COMPETITION_PRODUCTION_ROOT", str(tmp_path))
    monkeypatch.setenv("CLAIMS_COMPETITION_PUBLISHER_HOTKEY", signer.ss58_address)
    def build():
        return production_campaign.create_campaign_worker(Backend(), backend_url="https://api.example",
            campaign_id="corpus", network="testnet", worker_id="worker")
    if tamper:
        with pytest.raises(ValueError): build()
        assert not (tmp_path/"campaigns/corpus/campaign-pin.json").exists()
    else:
        coordinator, adapter = build()
        assert coordinator.reader.read_active().package == PACKAGE
        assert coordinator.output_schema == "scientific_result_v1.1"
        assert (tmp_path/"campaigns/corpus/campaign-pin.json").exists()
        assert not (tmp_path/"active.json").exists()


def test_third_campaign_log_has_a_distinct_scoped_path():
    from competition.hippius import HippiusPrivateStorage
    keys=[]
    client=SimpleNamespace(put_object=lambda **kw:keys.append(kw["Key"]))
    storage=HippiusPrivateStorage(client,"packages","logs",max_log_attempts=3)
    key=f"logs/testnet/week2/{'5'*48}/{'a'*64}/{'b'*64}-attempt-3.txt"
    storage.put(key,b"third attempt")
    assert keys==[key]
    with pytest.raises(ValueError):storage.put(key.replace('attempt-3','attempt-4'),b"invalid")
