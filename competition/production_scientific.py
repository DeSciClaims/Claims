"""Mechanical scientific delivery checks, without paid scientific adjudication."""
from pathlib import Path
import tempfile
from validator.scientific_result_v1.package import materialize
from validator.scientific_result_v1.source_tasks.packages import Package


def check_delivery(artifact, paper_id):
    if not isinstance(artifact, dict) or artifact.get("schema_version") != "claims_scientific_package_v2":
        raise ValueError("scientific production requires original JSON and CSV transport")
    with tempfile.TemporaryDirectory(prefix="claims-production-delivery-") as directory:
        root = Path(directory) / "package"
        materialize(artifact, root, paper_id=paper_id, max_bytes=210_000_000)
        package = Package(root, "production", filename="extraction.json", paper_id=paper_id)
        if not package.gate.gate_bit:
            raise ValueError("scientific production mechanical delivery failed")
