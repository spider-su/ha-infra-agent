#!/usr/bin/env python3
"""Publish a verified backup event to an existing Prometheus textfile collector."""

import argparse
import json
import os
import tempfile
import sys
from datetime import datetime, timezone
from pathlib import Path


SOURCES = ("backup-restic-daily", "backup-restic-weekly", "backup-postgres", "backup-k3s-etcd",
           "backup-home-assistant", "backup-immich-db", "backup-immich-photos", "backup-offsite")


def write_metric(directory, filename, content):
    # The collector only reads *.prom, so atomic replacement never reveals a partial file.
    fd, temp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(content + "\n")
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), 0o640)
        os.replace(temp, directory / filename)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def publish_restic(directory, source, status, now):
    if not isinstance(status, dict):
        raise ValueError("Restic status must be an object")
    observed = status.get("observed_at")
    if type(observed) is not int or not 0 <= now - observed < 180:
        raise ValueError("Restic observation is missing, stale or future-dated")

    attempts = [f'hia_restic_observed_timestamp_seconds{{source="{source}"}} {observed}']
    successful = {}
    for key, stage in (("backup", "creation"), ("full_check", "integrity")):
        result = status.get(key)
        if not isinstance(result, dict):
            raise ValueError(f"{key} must be an object")
        outcome = result.get("status")
        if outcome in ("UNKNOWN", "RUNNING"):
            continue
        completed = result.get("completed_at")
        if outcome not in ("OK", "ERROR") or type(completed) is not int or not 0 < completed <= observed:
            raise ValueError(f"invalid {key} result")
        label = f'source="{source}",stage="{stage}"'
        attempts.append(f'hia_restic_last_attempt_failed{{{label}}} {int(outcome == "ERROR")}')
        if outcome == "OK":
            successful[stage] = f'hia_backup_last_success_timestamp_seconds{{{label}}} {completed}'
    for stage, metric in successful.items():
        write_metric(directory, f"hia-{source}-{stage}.prom", metric)
    write_metric(directory, f"hia-{source}-restic-attempts.prom", "\n".join(attempts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--source", choices=SOURCES, required=True)
    stage = parser.add_mutually_exclusive_group(required=True)
    stage.add_argument("--stage", choices=("creation", "integrity", "restore"))
    stage.add_argument("--offsite-reachable", choices=("0", "1"))
    stage.add_argument("--restic-status", action="store_true", help="Read systemd status JSON from stdin")
    parser.add_argument("--verified-at", help="Actual event time as ISO 8601 with UTC offset")
    args = parser.parse_args()
    if args.restic_status:
        if args.source not in ("backup-restic-daily", "backup-restic-weekly") or args.verified_at:
            parser.error("--restic-status requires a Restic source and uses the observation clock")
        try:
            publish_restic(args.directory, args.source, json.load(sys.stdin), int(datetime.now(timezone.utc).timestamp()))
        except ValueError as exc:
            parser.error(str(exc))
        return
    if args.stage:
        try:
            event = datetime.fromisoformat((args.verified_at or "").replace("Z", "+00:00"))
            if event.tzinfo is None or not 0 < event.timestamp() <= datetime.now(timezone.utc).timestamp():
                raise ValueError
        except (ValueError, OverflowError, OSError):
            parser.error("--verified-at must specify a past event with a timezone")
        filename = f"hia-{args.source}-{args.stage}.prom"
        metric = (f'hia_backup_last_success_timestamp_seconds{{source="{args.source}",stage="{args.stage}"}} '
                  f'{int(event.timestamp())}')
    else:
        if args.source != "backup-offsite" or args.verified_at:
            parser.error("--offsite-reachable requires backup-offsite and uses the observation clock")
        filename = "hia-backup-offsite-reachability.prom"
        metric = (f'hia_backup_destination_reachable{{source="{args.source}"}} {args.offsite_reachable}\n'
                  f'hia_backup_destination_observed_timestamp_seconds{{source="{args.source}"}} '
                  f'{int(datetime.now(timezone.utc).timestamp())}')
    write_metric(args.directory, filename, metric)


if __name__ == "__main__":
    main()
