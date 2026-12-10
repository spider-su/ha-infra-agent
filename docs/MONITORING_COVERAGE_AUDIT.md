# Infrastructure monitoring coverage audit

Audit date: 2026-12-09. This is a work plan and evidence inventory, not a
claim that the proposed checks are deployed or that backups are recoverable.
The configuration used in Kubernetes is generated separately by the Helm chart
in `ops-autopilot`; adding files here alone does not deploy a job.

## Existing coverage and evidence

- Proxmox and network jobs use ICMP; preserve their MQTT topics and entity IDs.
- The Kubernetes provider already lists nodes and workloads using a read-only
  service account. Production Prometheus has kube-state-metrics and
  node-exporter. Its scrape and evaluation intervals are 60 seconds.
- On 2026-12-09, read-only Kubernetes API inspection reported three Ready
  nodes. The PostgreSQL CronJob was unsuspended, scheduled monthly, and
  reported last success at 2026-12-01 03:02:07 UTC. The `ops-autopilot`
  roadmap says the job is disabled; reconcile that discrepancy before
  relying on either statement. Job success does not establish artifact
  independence, integrity, or restore success.
- On the same inspection, `investory-dev` was an Argo application with
  `Suspended` health. A check must allow explicitly suspended applications;
  blindly counting every non-Healthy application would create a false alert.
- `ops-home-infra` documents daily Hitachi and weekly Toshiba Restic jobs,
  both on-site. Historical evidence of a snapshot or partial restore is not
  evidence of current freshness or full recoverability. Off-site completeness,
  Immich off-host backup and independent restores remain unverified.

## Implementation sequence

1. Establish read-only, timestamped evidence for each backup source: successful
   creation, integrity check and isolated restore are separate assertions with
   separate ages. Define per-source warning/error thresholds and expected
   cadence, including monthly dumps. A missing, stale, future-dated, malformed
   or inaccessible source must not report healthy. An exporter or existing
   metrics must establish the evidence; do not infer it from a running timer.
2. Inventory actual Prometheus series and labels for Proxmox, Ceph, Kubernetes,
   Argo and media before writing queries. Account for scrape freshness, empty
   vectors, suspended applications and intentionally stopped guests. Do not
   grant privileged API access or deploy new collectors without reviewing their
   permissions and network boundaries.
3. Add independently scheduled, configuration-first jobs, retaining existing
   ping and Kubernetes tasks. Validate thresholds, transport/auth failures,
   missing data, recovery, isolation, source age and MQTT discovery against
   the existing golden fixtures. DNS resolution and certificate expiry require
   an appropriate read-only data source; HTTP reachability alone proves neither.
4. Add opt-in chart configuration and least-privilege egress/RBAC only after
   source contracts are verified. Test rendered manifests, isolated MQTT, CI,
   and a reviewed deployment; verify actual runtime, source freshness and HA
   discovery after rollout. Keep the external watchdog independent.

## Status semantics

`ERROR` takes precedence for an observed operational failure. `UNKNOWN` takes
precedence over `WARN` when another required task lacks evidence; an unknown
required task must never make the overall job `OK` or advance its last
successful run. `WARN` denotes known degradation. Source freshness, job
execution freshness and agent availability are different signals. The agent's
job freshness is not proof that the underlying backup is recent.
