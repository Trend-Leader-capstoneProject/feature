# Exhibition API CD — approved scope and progress

2026-12-02 KST. User approved B-2 as the target, implementing the shared B-1 foundation first. This is a separate feature branch from PR #142. Do not merge or deploy without Level 3 approval.

## CD-01 evidence (user-reported Lightsail read-only checks)

Ubuntu 24.04 / amd64, Docker installed, existing GHCR images, separate Auth and Reader containers, shared exhibition DB, Caddy routing and profile volume. Both internal health/ready endpoints succeeded; public health, categories and trend list returned HTTP 200 with TLS validation. Auth observed revision d3a9f27c6b41, Reader has no alembic_version SELECT (1142 as expected); direct Reader grants are SELECT on five trend/category tables, Auth has database SELECT and user-related table DML only. Supply timer inactive/disabled, service inactive. Reader restart policy no; preserve pending explicit review. This is not a complete security or schema audit. Existing public health is routed to a separate container, not either deployment target.

Archived v1/v2 hashes matched the supplied files; v2 is a one-off resume helper, not a reusable deployment command. No original secrets or host-specific configuration are committed. Original v2 reference SHA256 311647bb13ab15e60d7a0485295f018c76575dab761e6d509f961026c2b155d1.

## CD-02 approved contract

- Reuse existing CI and GHCR, build on GitHub-hosted runner, identify exact approved source commit and registry manifest digest; local image ID is separate. Verify actual provenance and CI success, not merely string syntax. Package permissions and current pull authentication still need verification.
- Only Auth and Reader API replacement; preserve role-specific env and secrets, existing names, aliases, mounts, restart/security/resource policies, DB, Caddy, Nginx, legacy health and rollback containers. No schema, grants, data import, source API calls, scheduler/state/journal changes or supply activation. Migration guard remains blocked.
- check and verify are read-only; apply requires specific release and explicit approval, rechecks preconditions under exclusive server lock, stages both stopped, validates configuration, replaces sequentially by immutable ID, verifies actual target APIs and external routed endpoints. No fixed item count or empty-articles requirement. Data preservation and TTL checks are independent of shape validation.
- Retain old containers; durable deployment-specific journal (no secret values), handle interruption/unknown state with HOLD and explicit recovery; rollback by immutable IDs, never restore DB or supply state. No automatic replay, deletion or unreviewed widening of access.
- Workflow concurrency and server lock; Environment approval, protected trusted branch/ref and reviewed release only. No pull_request_target deployment, no public-repo self-hosted runner on production. No general SSH shell or Docker group grant to deployment principal. Restricted root-owned entrypoint and fixed registry/image authorization required before direct remote execution; keep host key verification and existing firewall safety.
- B-1: CI/build/publish plus existing operator SSH invoking protected helper. B-2 adds restricted remote invocation after network/permissions review. If direct SSH is impractical, do not weaken firewall or delay app integration.

## CD-03 implementation status

Only pure contract foundation in this increment: release identifier syntax, v2 OOM default normalization, minimum list shape independent of supply count. No Docker/network/CLI execution, apply, journal, workflow or server changes implemented yet. A syntactically valid release is NOT authorized. Empty list allowed structurally, not evidence of successful data preservation. Full response schema and baseline comparison must be handled in later verification.

Local isolated tests: cd tools/exhibition_cd && python -B -m unittest -v (7 tests passed on identical source blobs). No production tests. Next: read-only check adapter with protected expected runtime contract, then isolated apply/recovery tests and release workflow. CD-04 deployment-ready status remains OPEN. Existing PR #142 and WSL B-2 probe/approval/cooldown/budget remain independent and unchanged.

### Runtime inventory increment

Added a check-only CLI: fixed Docker container/network inspect and systemctl show, role-specific running image/config fingerprint/security/alias/mount checks, DB health and internal network, inactive/disabled supply timer and inactive service. No apply or Docker mutation. Expected image and fingerprints are explicitly provided by the operator; these inputs are not release authorization. Fingerprint parity with archived v2 checked on synthetic Reader/Auth fixtures. Partial check deliberately returns RUNTIME_INVENTORY_PASS and deployment_ready=false; exact bind source identity, full configuration equality, DB identity/revision/grants, HTTP checks, trusted release approval and server deployment lock/journal still required before apply. Local unittest: 12 passed (7 contract + 5 preflight). No actual Lightsail or Docker test yet. Run only from a trusted reviewed checkout; do not install as a privileged remote command at this stage.
