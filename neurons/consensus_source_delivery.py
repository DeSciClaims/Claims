"""Hash-bound transport aliases for public consensus PDFs, not scientific inputs."""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

POLICY = 'claims_consensus_source_delivery_v1'


def prepare_source_delivery(assignments: list[dict[str, Any]], endpoint: str = '') -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Return delivery copies; keep the stored assignment and all PDF hashes intact.

    Signed URLs, other buckets and sources without an exact SHA-256 are never
    rewritten. The only allowed aliases are Hippius's documented public regions.
    """
    if not endpoint:
        return assignments, []
    target = urlsplit(endpoint)
    if (target.scheme != 'https' or target.hostname not in {'eu-central-1.hippius.com', 'us-east-1.hippius.com'}
        or target.username or target.password or target.port not in {None, 443}
        or target.path not in {'', '/'} or target.query or target.fragment):
        raise ValueError('Consensus PDF endpoint must be a public Hippius regional HTTPS origin')
    copied = deepcopy(assignments)
    mappings: dict[tuple[str, str, str], dict[str, str]] = {}
    for assignment in copied:
        payload = assignment.get('payload')
        if not isinstance(payload, dict):
            continue
        for item in payload.get('cases') or []:
            case = item.get('case') if isinstance(item, dict) else None
            document = case.get('source_document') if isinstance(case, dict) else None
            if not isinstance(document, dict):
                continue
            original = document.get('source_url')
            digest = document.get('source_sha256')
            if not isinstance(original, str) or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest):
                continue
            source = urlsplit(original)
            try:
                eligible = (source.scheme == 'https' and source.hostname in {'s3.hippius.com', 'us-east-1.hippius.com'}
                            and source.port in {None, 443} and not source.username and not source.password
                            and source.path.startswith('/claims-papers/') and not source.query and not source.fragment)
            except ValueError:
                eligible = False
            if not eligible:
                continue
            delivery = urlunsplit(('https', target.netloc, source.path, '', ''))
            if delivery == original:
                continue
            document['source_url'] = delivery
            mapping = {'paper_id': str(document.get('paper_id') or ''), 'source_sha256': digest,
                       'original_url': original, 'delivery_url': delivery}
            mappings[(mapping['paper_id'], digest, original)] = mapping
    return copied, [mappings[k] for k in sorted(mappings)]
