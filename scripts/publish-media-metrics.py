#!/usr/bin/env python3
"""Read Windows/WSL media state and publish it to an existing textfile collector."""

import argparse
import json
import shutil
import subprocess
import time
from importlib import import_module
from pathlib import Path, PurePosixPath

write_metric = import_module("publish-backup-evidence").write_metric


def command(*args):
    return subprocess.run(args, capture_output=True, timeout=5, check=False)


def running_distros():
    result = command("wsl.exe", "--list", "--running", "--quiet")
    if result.returncode:
        # WSL also uses a nonzero exit code for command or host errors.
        return None
    data = result.stdout
    encoding = "utf-16-le" if b"\x00" in data else "utf-8"
    return {name.strip().lstrip("\ufeff") for name in data.decode(encoding).splitlines()}


def collect(distro, containers, mounts, volume):
    start = int(time.time())
    metrics = [f'hia_media_observed_timestamp_seconds{{host="tv"}} {start}']
    try:
        running = running_distros()
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        running = None

    def append(name, value):
        metrics.append(f'hia_media_{name}{{host="tv"}} {value}')

    if running is not None:
        append("wsl_up", int(distro in running))
    if running is not None and distro in running:
        def wsl(*args):
            return command("wsl.exe", "--distribution", distro, "--exec", *args)

        try:
            response = wsl("docker", "container", "inspect", "--format", "{{json .State}}", "--", *containers)
            missing = response.stderr.count(b"No such container")
            if response.returncode == 0 or missing:
                states = [json.loads(line) for line in response.stdout.decode("utf-8").splitlines()]
                if len(states) + missing == len(containers):
                    append("required_containers_unhealthy", missing + sum(
                        state["Running"] is not True
                        or ("Health" in state and state["Health"]["Status"] != "healthy")
                        for state in states))
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            pass

        try:
            missing = 0
            for mount in mounts:
                response = wsl("findmnt", "--noheadings", "--output", "FSTYPE", "--mountpoint", mount)
                if response.returncode not in (0, 1) or response.stderr:
                    raise ValueError("Mount inspection failed")
                missing += int(response.stdout.strip() not in {b"cifs", b"smb3"})
            append("required_mounts_missing", missing)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

    try:
        storage = shutil.disk_usage(volume)
        if storage.total:
            append("storage_used_percent", f"{100 * storage.used / storage.total:g}")
    except OSError:
        pass
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--distro", required=True)
    parser.add_argument("--container", action="append", required=True)
    parser.add_argument("--mount", action="append", default=[])
    parser.add_argument("--volume", type=Path, required=True)
    args = parser.parse_args()
    if any(not PurePosixPath(path).is_absolute() for path in args.mount):
        parser.error("--mount paths must be absolute WSL paths")
    write_metric(args.directory, "hia-media.prom", "\n".join(
        collect(args.distro, args.container, args.mount, args.volume)))


if __name__ == "__main__":
    main()
