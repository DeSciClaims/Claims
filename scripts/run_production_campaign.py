"""Run a sealed, pinned campaign without changing the active production winner."""
import argparse
from dataclasses import replace
import fcntl
import json
import os
from pathlib import Path

from competition.intake_lock import CompetitionBackend
from competition.production_campaign import create_campaign_worker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--network", choices=("mainnet", "testnet"), required=True)
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--max-attempts", required=True, type=int)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.max_attempts <= 2_000_000:
        parser.error("a positive bounded attempt allowance is required")
    backend = CompetitionBackend(base_url=args.backend_url,
        controller_token=os.environ["CLAIMS_COMPETITION_CONTROLLER_TOKEN"])
    root = Path(os.environ["CLAIMS_COMPETITION_PRODUCTION_ROOT"])
    with (root / "campaign-coordinator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        coordinator, adapter = create_campaign_worker(backend, backend_url=args.backend_url,
            campaign_id=args.campaign_id, network=args.network, worker_id=args.worker_id)
        ready = coordinator.check_ready()
        print(json.dumps({**ready, "campaign_id": args.campaign_id}), flush=True)
        if args.check:
            return
        if ready["available_slots"] != ready["worker_slots"]:
            raise RuntimeError("worker must be idle before campaign startup")
        count = 0
        faults = 0
        while count < args.max_attempts:
            state = adapter.action("get")["state"]
            if state not in {"ready", "running"}:
                break
            batch = replace(coordinator, producer_batch_size=min(50, args.max_attempts-count))
            def completed(row):
                nonlocal faults
                print(json.dumps({"campaign_id": args.campaign_id, **row}), flush=True)
                faults += row["status"] in {"infrastructure_fault", "build_failed", "security_violation"}
                if faults >= 5:
                    adapter.action("pause")
                    # The coordinator stops admissions and drains sibling jobs
                    # when a completion callback raises. Do not wait for all 50
                    # batch admissions before enforcing the circuit breaker.
                    raise RuntimeError("campaign paused after repeated execution faults")
            rows = batch.run_available(on_completed=completed)
            count += len(rows)
            if not rows:
                break
        print(json.dumps({"campaign_id": args.campaign_id,
                          "completed_attempts": count, "state": adapter.action("get")["state"]}), flush=True)


if __name__ == "__main__":
    main()
