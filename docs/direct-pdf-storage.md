# Direct PDF retrieval on trusted services

The generic PDF fetcher reads the original PDF from its frozen storage URL
without calling `/internal/paper-downloads/{digest}`. Scientific source preparation
already prefers the expiring signed storage URL returned by the authenticated
`/internal/competition/scientific/sources/{round_id}/{paper_id}` metadata endpoint.
That existing metadata/signing path remains in use and does not require a storage
key on the controller. Stored URLs, source hashes, miner inputs and scientific
scoring do not change. Prepared PDF bytes are cached for worker execution.

`TrustedPdfFetcher` verifies the allowed host or bucket, maximum PDF size and
frozen SHA-256. Private Hippius reads use the existing trusted S3 client. Private
Supabase reads authenticate directly to the configured origin and
`claims-papers` bucket; credentials are never forwarded through redirects or
sent to another host. Miner sandboxes receive PDF bytes, not storage credentials.

## Runtime configuration

Keep the existing `CLAIMS_COMPETITION_PDF_HTTPS_HOSTS` and
`CLAIMS_COMPETITION_PDF_S3_BUCKETS` allowlists. Existing Hippius client settings
remain unchanged. Services fetching original private Supabase URLs directly
need these settings; preparation using supplied signed URLs does not:

- `CLAIMS_COMPETITION_PDF_SUPABASE_URL`: the project's HTTPS origin.
- `CLAIMS_COMPETITION_PDF_SUPABASE_KEY`: a protected credential permitting reads
  of the required PDF objects.

The Supabase origin must also be in the HTTPS host allowlist. The fetcher accepts
frozen public-style or authenticated-style object paths and reads the same object
through the authenticated storage endpoint. Missing credentials or a failed hash
check produce an error; there is no fallback to the removed API.

Retired `CLAIMS_PAPER_DELIVERY_API_URL` and `CLAIMS_PAPER_DELIVERY_TOKEN` settings
are ignored. Remove them from service configuration during cutover.

## Deployment order

1. Confirm read access to every required source store: existing metadata-issued
   signed URLs for scientific preparation, or storage credentials for direct
   original-URL readers such as the exporter. Do not make buckets public or
   change frozen URLs to work around missing credentials.
2. Deploy this fetcher to controller/source-preparation and production services,
   and the matching direct-source exporter in Claims-Backend-Service.
3. Verify a frozen PDF from each store against its recorded hash, then remove
   the backend's standalone download endpoint. Existing pinned runtimes must be
   upgraded too; updating repository main alone does not update their code.

This code change does not restart a controller, change round rules, rerun miner
packages, or deploy a service.
