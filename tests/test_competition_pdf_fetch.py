import hashlib
from io import BytesIO
from types import SimpleNamespace
from urllib.request import Request

import pytest

from competition.pdf_fetch import TrustedPdfFetcher, _AllowedRedirects


PDF = b"%PDF-1.7\ntrusted sample\n"
SHA = hashlib.sha256(PDF).hexdigest()


class Response(BytesIO):
    def __init__(self, content=PDF, url="https://papers.example.org/paper.pdf", length=None):
        super().__init__(content)
        self.url = url
        self.headers = {"Content-Length": str(len(content) if length is None else length)}

    def geturl(self):
        return self.url


def test_https_fetch_checks_host_redirect_size_and_hash():
    fetcher = TrustedPdfFetcher(
        allowed_https_hosts=("papers.example.org",), max_pdf_bytes=100,
        http_open=lambda url, timeout: Response(),
    )
    assert fetcher.fetch("https://papers.example.org/paper.pdf", SHA) == PDF
    with pytest.raises(ValueError, match="approved HTTPS"):
        fetcher.fetch("https://internal.example.org/admin", SHA)
    with pytest.raises(ValueError, match="approved HTTPS"):
        _AllowedRedirects(fetcher._https_url).redirect_request(
            Request("https://papers.example.org/paper.pdf"), None, 302, "redirect", {},
            "http://127.0.0.1/private",
        )
    changed = TrustedPdfFetcher(
        allowed_https_hosts=("papers.example.org",),
        http_open=lambda url, timeout: Response(content=b"changed"),
    )
    with pytest.raises(ValueError, match="locked source hash"):
        changed.fetch("https://papers.example.org/paper.pdf", SHA)
    oversized = TrustedPdfFetcher(
        allowed_https_hosts=("papers.example.org",), max_pdf_bytes=5,
        http_open=lambda url, timeout: Response(),
    )
    with pytest.raises(ValueError, match="size limit"):
        oversized.fetch("https://papers.example.org/paper.pdf", SHA)


def test_private_hippius_fetch_uses_trusted_s3_client():
    calls = []

    def get_object(**kwargs):
        calls.append(kwargs)
        return {"ContentLength": len(PDF), "Body": BytesIO(PDF)}

    fetcher = TrustedPdfFetcher(
        allowed_s3_buckets=("claims-papers",),
        s3_client=SimpleNamespace(get_object=get_object),
        hippius_endpoint="https://s3.hippius.com",
    )
    assert fetcher.fetch("s3://claims-papers/2026/paper.pdf", SHA) == PDF
    assert fetcher.fetch("https://s3.hippius.com/claims-papers/2026/paper.pdf", SHA) == PDF
    assert calls == [
        {"Bucket": "claims-papers", "Key": "2026/paper.pdf"},
        {"Bucket": "claims-papers", "Key": "2026/paper.pdf"},
    ]
    with pytest.raises(ValueError, match="approved S3"):
        fetcher.fetch("s3://other-bucket/secret.pdf", SHA)


def test_retired_delivery_settings_do_not_override_direct_storage(monkeypatch):
    monkeypatch.setenv('CLAIMS_PAPER_DELIVERY_API_URL', 'https://api.claims.test')
    monkeypatch.setenv('CLAIMS_PAPER_DELIVERY_TOKEN', 'retired-token')
    calls = []
    def get_object(**kwargs):
        calls.append(kwargs)
        return {'ContentLength': len(PDF), 'Body': BytesIO(PDF)}
    fetcher = TrustedPdfFetcher(allowed_s3_buckets=('claims-papers',),
        s3_client=SimpleNamespace(get_object=get_object), hippius_endpoint='https://s3.hippius.com')
    assert fetcher.fetch('https://s3.hippius.com/claims-papers/paper.pdf', SHA) == PDF
    assert calls == [{'Bucket': 'claims-papers', 'Key': 'paper.pdf'}]


def test_private_supabase_reads_original_object_and_scopes_credentials(monkeypatch):
    origin = 'https://project.supabase.co'
    url = origin + '/storage/v1/object/public/claims-papers/paper.pdf'
    authenticated = url.replace('/public/', '/authenticated/')
    monkeypatch.setenv('CLAIMS_COMPETITION_PDF_SUPABASE_URL', origin)
    monkeypatch.setenv('CLAIMS_COMPETITION_PDF_SUPABASE_KEY', 'storage-secret')
    calls = []
    def build(handler):
        def open(request, **kwargs):
            calls.append((request, handler))
            return Response(url=request.full_url)
        return SimpleNamespace(open=open)
    monkeypatch.setattr('urllib.request.build_opener', build)
    fetcher = TrustedPdfFetcher(allowed_https_hosts=('project.supabase.co', 'papers.example.org'))
    assert fetcher.fetch(url, SHA) == PDF
    request, handler = calls[0]
    assert request.full_url == authenticated
    assert request.get_header('Authorization') == 'Bearer storage-secret'
    assert request.get_header('Apikey') == 'storage-secret'
    assert 'storage-secret' not in repr(fetcher)
    with pytest.raises(ValueError, match='redirects'):
        handler.redirect_request(request, None, 302, '', {}, origin + '/other')
    for bad in [url.replace('/claims-papers/', '/other/'), url.replace('paper.pdf', '../secret'),
                url.replace('paper.pdf', '%2E%2E/secret')]:
        with pytest.raises(ValueError, match='bucket'):
            fetcher.fetch(bad, SHA)
    with pytest.raises(ValueError, match='Supabase storage'):
        fetcher.fetch(url + '?token=unexpected', SHA)
    with pytest.raises(ValueError, match='locked source hash'):
        fetcher.fetch(url, 'a' * 64)
    with pytest.raises(ValueError, match='size limit'):
        TrustedPdfFetcher(allowed_https_hosts=('project.supabase.co',), max_pdf_bytes=3).fetch(url, SHA)
    fetcher.fetch('https://papers.example.org/paper.pdf', SHA)
    assert calls[-1][0].get_header('Authorization') is None
    assert calls[-1][0].get_header('Apikey') is None
    with pytest.raises(ValueError, match='credential is unavailable'):
        TrustedPdfFetcher(allowed_https_hosts=('project.supabase.co',), supabase_key='').fetch(url, SHA)
    with pytest.raises(ValueError, match='HTTPS origin'):
        TrustedPdfFetcher(allowed_https_hosts=('project.supabase.co',),
            supabase_url=origin + '/unsafe').fetch(url, SHA)


def test_signed_storage_download_still_checks_host_hash_and_redirects(monkeypatch):
    signed = 'https://project.supabase.co/storage/v1/object/sign/claims-papers/paper.pdf?token=temporary'
    handlers = []
    def build(handler):
        handlers.append(handler)
        return SimpleNamespace(open=lambda *a, **kw: Response(url=signed))
    monkeypatch.setattr('urllib.request.build_opener', build)
    fetcher = TrustedPdfFetcher(allowed_https_hosts=('project.supabase.co',))
    assert fetcher.fetch_download(signed, SHA) == PDF
    with pytest.raises(ValueError, match='redirects'):
        handlers[0].redirect_request(Request(signed), None, 302, '', {}, signed)
    with pytest.raises(ValueError, match='approved HTTPS'):
        fetcher.fetch_download('https://elsewhere.test/private.pdf', SHA)
    with pytest.raises(ValueError, match='locked source hash'):
        fetcher.fetch_download(signed, 'a' * 64)
