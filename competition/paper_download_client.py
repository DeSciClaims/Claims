"""Resolve an immutable PDF hash using the backend's read-only delivery API."""
import json
import re
import urllib.parse
import urllib.request


def resolve_download(api_url, token, digest):
    origin = urllib.parse.urlsplit(api_url)
    if (origin.scheme != 'https' or not origin.hostname or origin.username or origin.password
        or origin.port not in {None, 443} or origin.path not in {'', '/'} or origin.query or origin.fragment):
        raise ValueError('PDF delivery API must be an HTTPS origin')
    if not token or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('PDF delivery token/hash is missing or invalid')
    class NoRedirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise ValueError('PDF delivery API redirects are forbidden')
    request = urllib.request.Request(api_url.rstrip('/') + '/internal/paper-downloads/' + digest,
        headers={'Accept': 'application/json', 'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.build_opener(NoRedirects()).open(request, timeout=30) as response:
            raw = response.read(100_001)
        if len(raw) > 100_000:
            raise ValueError('PDF delivery response is too large')
        result = json.loads(raw)
        if result.get('source_sha256') != digest or not isinstance(result.get('download_url'), str):
            raise ValueError('PDF delivery response differs from frozen source')
        return result['download_url']
    except Exception as exc:
        raise ValueError('Backend PDF delivery is unavailable or invalid') from exc
