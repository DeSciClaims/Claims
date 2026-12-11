"""Exercise gateway-sized transfers, recovery and hash checks without providers."""
import json
import os

import pytest

from validator.scientific_result_v1.source_tasks.remote import (
    CHUNK_BYTES, MAX_BLOB_BYTES, EvidenceTransportError, RemoteStore,
)
from validator.scientific_result_v1.source_tasks.store import sha

PREFIX = '/internal/competition/scientific/blobs/'


class Protocol:
    def __init__(self):
        self.blobs = {}
        self.uploads = []
        self.downloads = []
        self.fail_after = None
        self.corrupt_index = None
        self.manifest_override = None
        self.lose_final_reply = False
        self.gateway_status = 413

    def _request(self, method, path, payload=None):
        digest, operation = path[len(PREFIX):].split('/', 1)
        if operation == 'transfer':
            if digest in self.blobs:
                status, missing = 'complete', []
            else:
                missing = [i for i, c in enumerate(payload['chunks']) if c['sha256'] not in self.blobs]
                status = 'pending'
                if payload['finalize'] and not missing:
                    data = b''.join(self.blobs[c['sha256']] for c in payload['chunks'])
                    assert sha(data) == digest and len(data) == payload['byte_length']
                    self.blobs[digest] = data
                    status = 'complete'
                    if self.lose_final_reply:
                        self.lose_final_reply = False
                        raise RuntimeError('competition backend is unavailable')
            return {'sha256': digest, 'byte_length': payload['byte_length'], 'status': status, 'missing': missing}
        assert method == 'GET' and operation == 'manifest'
        if self.manifest_override:
            return self.manifest_override
        if digest not in self.blobs:
            raise RuntimeError('competition backend returned HTTP 404')
        raw = self.blobs[digest]
        pieces = [raw[i:i+CHUNK_BYTES] for i in range(0, len(raw), CHUNK_BYTES)]
        return {'sha256': digest, 'byte_length': len(raw), 'chunk_bytes': CHUNK_BYTES,
                'chunks': [{'sha256': sha(p), 'byte_length': len(p)} for p in pieces]}

    def binary(self, method, path, raw=None):
        parts = path[len(PREFIX):].split('/')
        digest = parts[0]
        if method == 'PUT':
            assert len(raw) <= CHUNK_BYTES, 'Never send an oversized binary request'
            if self.fail_after == len(self.uploads):
                raise OSError('Interrupted upload')
            assert sha(raw) == digest
            self.uploads.append(digest)
            self.blobs[digest] = raw
            return json.dumps({'sha256': digest, 'byte_length': len(raw)}).encode()
        if len(parts) == 1:
            raw = self.blobs[digest]
            if len(raw) > CHUNK_BYTES:
                raise EvidenceTransportError(self.gateway_status)
            return raw
        assert parts[1] == 'chunks'
        index = int(parts[2])
        self.downloads.append(index)
        raw = self.blobs[digest][index*CHUNK_BYTES:(index+1)*CHUNK_BYTES]
        assert len(raw) <= CHUNK_BYTES, 'Never send an oversized binary response'
        return bytes([raw[0] ^ 1]) + raw[1:] if self.corrupt_index == index else raw


def connect(tmp_path, protocol):
    store = RemoteStore(tmp_path, protocol)
    store._binary = protocol.binary
    return store


@pytest.mark.parametrize('gateway_status', [413, 500, 502])
def test_random_large_blob_keeps_original_identity_and_reconstructs_on_cold_reader(tmp_path, gateway_status):
    raw = os.urandom(5 * CHUNK_BYTES + 173)
    p = Protocol()
    p.gateway_status = gateway_status
    writer = connect(tmp_path/'writer', p)
    ref = writer.put_blob(sha(raw), raw)
    assert ref.sha256 == sha(raw) and ref.byte_length == len(raw)
    assert p.blobs[sha(raw)] == raw and len(p.uploads) == 6
    cold = connect(tmp_path/'reader', p)
    # A known FileRef uses bounded downloads directly, before an oversized GET.
    assert cold.read(ref) == raw
    assert p.downloads == list(range(6))
    unknown = connect(tmp_path/'unknown-reader', p)
    assert unknown.get_blob(sha(raw)) == raw  # Recover from legacy GET's 413 too.


def test_interrupted_upload_resumes_only_missing_chunks_after_process_restart(tmp_path):
    raw = os.urandom(4 * CHUNK_BYTES + 73)
    p = Protocol()
    p.fail_after = 2
    with pytest.raises(OSError):
        connect(tmp_path, p).put_blob(sha(raw), raw)
    first = list(p.uploads)
    assert sha(raw) not in p.blobs
    p.fail_after = None
    connect(tmp_path, p).put_blob(sha(raw), raw)
    assert len(p.uploads) == 5 and p.uploads[:2] == first and p.blobs[sha(raw)] == raw


def test_lost_final_reply_reuses_the_same_canonical_blob(tmp_path, monkeypatch):
    monkeypatch.setattr('validator.scientific_result_v1.source_tasks.evidence_transport.time.sleep', lambda _: None)
    raw = os.urandom(CHUNK_BYTES + 11)
    p = Protocol()
    p.lose_final_reply = True
    store = connect(tmp_path, p)
    store.put_blob(sha(raw), raw)
    assert len(p.uploads) == 2 and p.blobs[sha(raw)] == raw
    # A fresh uploader also detects an already assembled artifact without PUTs.
    connect(tmp_path/'restart', p).put_blob(sha(raw), raw)
    assert len(p.uploads) == 2


def test_corrupt_download_is_rejected_and_completed_pieces_are_reused(tmp_path):
    raw = os.urandom(2 * CHUNK_BYTES + 37)
    p = Protocol()
    p.blobs[sha(raw)] = raw
    p.corrupt_index = 1
    reader = connect(tmp_path, p)
    with pytest.raises(ValueError, match='Corrupt evidence download chunk'):
        reader.get_blob(sha(raw))
    with pytest.raises(KeyError):
        reader.local.get_blob(sha(raw))
    p.corrupt_index = None
    assert connect(tmp_path, p).get_blob(sha(raw)) == raw
    assert p.downloads == [0, 1, 1, 2]


@pytest.mark.parametrize('bad_size', [MAX_BLOB_BYTES + 1, -1, True, 1.0])
def test_bad_download_manifest_is_rejected_before_reading_any_chunks(tmp_path, bad_size):
    raw = b'x' * (CHUNK_BYTES + 1)
    p = Protocol()
    p.blobs[sha(raw)] = raw
    p.manifest_override = {'sha256': sha(raw), 'byte_length': bad_size, 'chunk_bytes': CHUNK_BYTES, 'chunks': []}
    with pytest.raises(ValueError, match='Invalid evidence download manifest'):
        connect(tmp_path, p).get_blob(sha(raw))
    assert not p.downloads


def test_small_blob_retains_legacy_single_request_path(tmp_path):
    raw = b'original small receipt'
    p = Protocol()
    writer = connect(tmp_path/'writer', p)
    writer.put_blob(sha(raw), raw)
    assert len(p.uploads) == 1
    assert connect(tmp_path/'reader', p).get_blob(sha(raw)) == raw


def test_blob_transfer_retry_scope_is_narrow():
    from validator.scientific_result_v1.source_tasks.evidence_transport import evidence_request
    from types import SimpleNamespace
    backend = SimpleNamespace(_request=lambda *_: 'ok')
    assert evidence_request(backend, 'POST', PREFIX + 'a'*64 + '/transfer', {}) == 'ok'
    with pytest.raises(ValueError):
        evidence_request(backend, 'POST', PREFIX + 'not-a-hash/transfer', {})
