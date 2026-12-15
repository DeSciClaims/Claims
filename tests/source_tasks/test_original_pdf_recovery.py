import hashlib
from io import BytesIO
from types import SimpleNamespace

import pytest

from validator.scientific_result_v1.source_tasks import remote

PDF = b'%PDF frozen recovery source'
SHA = hashlib.sha256(PDF).hexdigest()
META = {'round_id': 'round', 'paper_id': 'paper', 'source_sha256': SHA,
        'source_url': 'https://project.supabase.co/storage/v1/object/public/claims-papers/source.pdf'}
SIGNED = 'https://project.supabase.co/storage/v1/object/sign/claims-papers/source.pdf?token=temporary'


class Response(BytesIO):
    headers = {}
    def geturl(self): return SIGNED


def backend(delivered=None):
    calls = []
    def source(round_id, paper_id):
        calls.append((round_id, paper_id))
        return delivered if delivered is not None else {**META, 'download_url': SIGNED}
    return SimpleNamespace(get_scientific_source=source, calls=calls)


def test_cache_miss_recovery_uses_signed_source_and_persists_pdf(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAIMS_PAPER_DELIVERY_API_URL', 'https://retired-api.example')
    monkeypatch.setenv('CLAIMS_PAPER_DELIVERY_TOKEN', 'must-not-be-sent')
    monkeypatch.setenv('CLAIMS_COMPETITION_PDF_HTTPS_HOSTS', 'project.supabase.co')
    for key in ['CLAIMS_HIPPIUS_ACCESS_KEY_ID', 'CLAIMS_HIPPIUS_SECRET_ACCESS_KEY']:
        monkeypatch.delenv(key, raising=False)
    client = backend();store = remote.RemoteStore(tmp_path, client);requests = []
    def missing(*args): raise remote.EvidenceTransportError(404)
    monkeypatch.setattr(store, '_binary', missing)
    def reference(client, method, path):
        assert method == 'GET' and path.endswith('/source-references/' + SHA)
        return META
    monkeypatch.setattr(remote, 'evidence_request', reference)
    def build(handler):
        def open(request, **kwargs):
            requests.append(request)
            assert request.full_url == SIGNED
            assert request.get_header('Authorization') is None
            assert request.get_header('Apikey') is None
            return Response(PDF)
        return SimpleNamespace(open=open)
    monkeypatch.setattr('urllib.request.build_opener', build)
    assert store.get_blob(SHA) == PDF
    assert store.get_blob(SHA) == PDF
    assert client.calls == [('round', 'paper')]
    assert len(requests) == 1


@pytest.mark.parametrize('changed', [
    {**META, 'source_sha256': 'a' * 64, 'download_url': SIGNED},
    {**META, 'paper_id': 'other', 'download_url': SIGNED},
    META,
])
def test_recovery_rejects_invalid_delivery_without_falling_back(tmp_path, monkeypatch, changed):
    monkeypatch.setattr('urllib.request.build_opener', lambda *a: pytest.fail('must not download'))
    store = remote.RemoteStore(tmp_path, backend(changed))
    with pytest.raises(ValueError, match='scope/hash|download URL'):
        store._fetch_original(META, SHA)


def test_recovery_checks_original_hash_before_metadata_request(tmp_path):
    client = backend();store = remote.RemoteStore(tmp_path, client)
    with pytest.raises(ValueError, match='reference hash'):
        store._fetch_original(META, 'a' * 64)
    assert not client.calls
