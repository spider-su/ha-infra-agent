#!/usr/bin/env python3
"""Publish a verified backup event to an existing Prometheus textfile collector."""

import argparse
import os
import tempfile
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--source", choices=SOURCES, required=True)
    stage = parser.add_mutually_exclusive_group(required=True)
    stage.add_argument("--stage", choices=("creation", "integrity", "restore"))
    stage.add_argument("--offsite-reachable", choices=("0", "1"))
    parser.add_argument("--verified-at", help="Actual event time as ISO 8601 with UTC offset")
    args = parser.parse_args()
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
