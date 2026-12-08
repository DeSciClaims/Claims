# Resuming scientific publication

Publication includes the verified seed-continuation reference when a paper
retains its original sampling commitment across an approved rules revision.
This is evidence metadata; it does not change the seed, source, extraction,
judgments, score formula or recorded Q values.

For an operator recovery after a publication failure, the completed protected
`*.audit-evidence.json` can be reused with `scripts/resume_scientific_publication.py`.
Supply its exact SHA-256 and the frozen round/configuration identifiers. Run a
preflight without `--publish` first. The launcher must use the existing controller
environment, runtime and authorized preparation-exclusion adapter.

Recovery rejects a changed audit file, sample, comparison plan, package pool,
receipt revision, source-preparation exclusion, seed authorization, round policy,
score grid or evidence head. It validates the seed authorizations and adds their
references to the previously verified lineage. The normal code, team, security,
selection, signing and independent backend publication checks still run.

Only the explicitly hash-pinned completed audit is reused. This is not an
automatic cache or a waiver for unverified outputs. Repeated checks during that
one-shot publication refresh the authoritative heads and score-grid identities.
Terminal worker/evaluation reads and identical copy diagnostics are reused within
that one-shot process; nonterminal inputs and changed evidence are rejected.
No extraction or LLM judging runs. The signed publication request is retained
privately before transmission, allowing transport recovery without another audit.
