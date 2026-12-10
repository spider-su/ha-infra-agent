# Infrastructure monitoring

The agent ships separate backup jobs, Ceph, GitOps and media jobs, and additional
Proxmox, network and K3s tasks. The agent schedules the checks, publishes to
MQTT and exposes per-task results under `/api/jobs/<job-id>`. Each backup job
uses `home/backup-<source>/state`; new infrastructure jobs use `home/ceph/state`,
`home/gitops/state` and `home/media/state`. The external watchdog runs separately.

| Job | Source and permissions | Cadence |
| --- | --- | --- |
| Restic daily and weekly, Home Assistant, Immich DB and photos, off-site | Owner publishes verified events to existing Prometheus. Backup credentials stay with the owner. | 15m |
| PostgreSQL | kube-state-metrics reports the monthly CronJob's last successful execution when enabled. Artifact integrity and restore evidence are separate. | 15m |
| K3s etcd backup | K3s `ETCDSnapshotFile` list, newest ready snapshot. Off-cluster integrity and restore evidence are separate. | 15m |
| Proxmox | Existing ICMP and read-only Proxmox telemetry. | 60s |
| Ceph | Existing Prometheus querying Ceph mgr metrics when configured. | 5m |
| Network | Existing ICMP, direct DNS to each Pi-hole, HTTP routes and CA-verified TLS leaf expiry. | 10m |
| K3s | Existing workload lists, local Prometheus, ready snapshot records. | Existing interval |
| GitOps | Argo server health, namespace-scoped Application list. | 5m |
| Media | Dell LAN reachability, native Jellyfin health, Immich API, read-only media telemetry. | 5m |

## Evidence and thresholds

The backup task exposes `verified_at`, `age_seconds`, `expected_seconds` and
`evidence_status`. An absent or implausibly future timestamp is UNKNOWN. A
sample older than its warning or error limit reports WARN or ERROR. Set limits
per task with `evidence.expectedSeconds`, `warnSeconds` and `errorSeconds`.
Current creation defaults are 30h/40h for daily Restic, 8d/9d for weekly
Restic, 33d/36d for a monthly PostgreSQL dump, 18h/30h for K3s snapshots,
and 30h/48h for the other daily objectives. Daily objectives without a live
source are proposed thresholds. Integrity defaults to 35d/45d and restore
verification to 95d/120d. Adjust to the owner policies before promotion.
The job's execution time and agent availability are published separately.

Use `scripts/publish-backup-evidence.py` from existing backup and verification
procedures with a Prometheus textfile directory that the publisher may write and
the exporter may read. For example, after a successful isolated restore, pass
`--source backup-restic-weekly --stage restore --verified-at <actual-event-time>`
and `--directory <collector-directory>`. The utility publishes only the event
it is given. Publish creation only after artifact completion, integrity only
after the required check, and restore only after an accepted restore. An
off-site reachability probe can publish `--source backup-offsite
--offsite-reachable 0|1`. Its observation expires after 26 hours. Scope this
job to the critical document copy and use the destination for verification.

CPU, memory, swap, local disk, PVC and media thresholds use WARN at 85% and
ERROR at 95%. Ceph raw utilization uses 75% and 85%. TLS warns at 21 days and
errors at 7 days. A failed TLS trust check is an error. Query lookback is
three minutes against the 60-second default scrape cadence. Set
`health.onMissing: UNKNOWN` for telemetry checks. Each health rule may set its
own `onFailure`. An Argo Application is excluded only when it is on the
explicit `suspendedApps` list and reports Suspended.

## Source setup

- Use standard Ceph mgr Prometheus metrics for cluster health, OSD groups,
  MON quorum, PG state and raw storage. Prometheus must scrape a single active
  mgr endpoint or otherwise deduplicate replicas. The quorum threshold is two MONs
  for the current three-MON cluster. Validate series on the installed Ceph
  version before promotion.
- A Proxmox collector should query the read-only API with a privilege-separated
  `PVEAuditor` token and validated CA. Publish `hia_proxmox_api_up`,
  `hia_proxmox_cluster_quorate`, `hia_proxmox_guests_running`,
  `hia_proxmox_guests_stopped`, `hia_proxmox_expected_guests_unavailable` and
  `hia_proxmox_{cpu,memory,swap,local_storage}_used_percent{node="..."}`.
  Derive the expected set from the reviewed guest inventory. The initial
  running IDs are 100, 101, 102, 103, 107, 110, 201, 202 and 203. Count an
  expected guest that is absent from the source as unavailable. Stopped
  templates and legacy guests remain visible as counts.
- On the Dell media host, publish `hia_media_wsl_up`,
  `hia_media_required_containers_unhealthy`, `hia_media_required_mounts_missing`
  and `hia_media_storage_used_percent` with `host="tv"`, using read-only
  health and filesystem inspection. Export only the volumes and mounts
  declared required by the owner. Keep JellyHA as the source for detailed
  Jellyfin entities.
- Prometheus jobs need query access on TCP 9090. The Kubernetes service account
  needs list-only access to the existing resources, `etcdsnapshotfiles`, and
  `applications.argoproj.io` in the Argo namespace. No backup keys or kubeconfig
  should be mounted in the agent. For local DNS jobs install `dig` (included in
  the container) and permit TCP/UDP 53 to both designated Pi-hole addresses.
  Allow only the configured internal HTTP service routes and configured Prometheus access.

## Home Assistant and rollout

In Home Assistant, open the MQTT integration and find the new devices by job
name. Add a card for Status, Freshness, and each backup's creation, integrity and
restore evidence states and ages. Find the devices by unique ID prefix
`home_infra_agent_<job-id>_`. Existing Proxmox and network ping identifiers
are preserved.

The GitOps chart mounts the opt-in configuration when `monitoringCoverage.enabled`
is true. First pin a verified image, render with the dev overlay, and confirm
all mounts and the list-only RBAC. After an approved rollout, inspect
`/health` for invalid jobs, `/api/jobs` for execution, and each required task
for source observations. Compare timestamp and value samples against their
source. Verify HA discovery and freshness on an isolated broker before testing
alerts. If a source is UNKNOWN, check connectivity, labels, permissions, and
its last evidence timestamp. HTTP 401/403 requires correcting the read-only
credential or role. To roll back, disable the coverage overlay, restore the
last verified image if needed, and confirm the existing ping and K3s jobs.

Use the supplied `scripts/publish-proxmox-metrics.py` and
`scripts/publish-media-metrics.py` from the existing host monitoring schedule.
Run `--help` for their required inputs. Configure Prometheus to scrape their
textfile exporter with a cadence of one minute. Collect at least once per
minute. The queries discard producer observations after three minutes, even
if the exporter continues serving an old file. The Proxmox collector reports
root filesystem usage and uses CA validation for all API reads. The media
collector checks the running distribution, expected containers, explicit CIFS
mounts and the configured Windows volume. Docker inspection requires access
to the existing local Docker context. Keep that access on the media host.

The Restic source can be collected once per minute via the ops-home-infra
systemd status reader. Pipe its JSON into the evidence publisher on the
authorized host supplying the textfile directory:

```sh
python3 scripts/restic_status.py |
  python3 scripts/publish-backup-evidence.py --source backup-restic-daily \
    --directory /path/to/approved/textfile-directory --restic-status
```

The example combines the two repositories' scripts. Use `backup-restic-weekly`
for Toshiba. A failed full-data check reports ERROR even when the most recent
backup succeeded. A sampled check cannot update the integrity timestamp.
Previous successes remain available for age tracking, and missing or stale
attempt observations report UNKNOWN. Publish accepted restore evidence
separately. Keep one integration writer per source and stage.
