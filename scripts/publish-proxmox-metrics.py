#!/usr/bin/env python3
"""Read Proxmox via a PVEAuditor token and publish to a textfile collector."""

import argparse
import json
import os
import re
import ssl
import time
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from importlib import import_module

write_metric = import_module("publish-backup-evidence").write_metric


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def collect(get, nodes, expected):
    cluster = get("/cluster/status")
    quorum = next(item["quorate"] for item in cluster if item["type"] == "cluster")
    resources = get("/cluster/resources?type=vm")
    guests = {item["vmid"]: item["status"] for item in resources if item["type"] in ("qemu", "lxc")}
    if not guests or quorum not in (0, 1):
        raise ValueError("Incomplete Proxmox cluster response")
    lines = [
        f"hia_proxmox_cluster_quorate {quorum}",
        f"hia_proxmox_guests_running {sum(state == 'running' for state in guests.values())}",
        f"hia_proxmox_guests_stopped {sum(state == 'stopped' for state in guests.values())}",
        f"hia_proxmox_expected_guests_unavailable {sum(guests.get(vmid) != 'running' for vmid in expected)}",
    ]
    failed_nodes = []
    for node in nodes:
        try:
            stats = get(f"/nodes/{quote(node)}/status")
            usage = {
                "cpu": stats["cpu"] * 100,
                "memory": 100 * stats["memory"]["used"] / stats["memory"]["total"],
                "swap": 100 * stats["swap"]["used"] / (stats["swap"]["total"] or 1),
                "local_storage": 100 * stats["rootfs"]["used"] / stats["rootfs"]["total"],
            }
            if not all(0 <= value <= 100 for value in usage.values()):
                raise ValueError("Invalid utilization")
        except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError):
            failed_nodes.append(node)
            continue
        lines.extend(f'hia_proxmox_{key}_used_percent{{node="{node}"}} {value:g}' for key, value in usage.items())
    return lines, failed_nodes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Trusted HTTPS origin with /api2/json")
    parser.add_argument("--ca-file", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--node", action="append", required=True)
    parser.add_argument("--expected-guest", type=int, action="append", required=True)
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (url.scheme != "https" or not url.hostname or url.username or url.password or url.query
            or url.fragment or url.path.rstrip("/") != "/api2/json"):
        parser.error("--url must be an HTTPS origin followed by /api2/json")
    if any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*", node) for node in args.node):
        parser.error("invalid Proxmox node name")
    token = os.environ.get("HIA_PROXMOX_API_TOKEN")
    if not token:
        parser.error("HIA_PROXMOX_API_TOKEN must contain the PVEAPIToken value ID=secret")
    opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context(cafile=args.ca_file)))

    def get(path):
        request = Request(args.url.rstrip("/") + path, headers={"Authorization": f"PVEAPIToken={token}"})
        with opener.open(request, timeout=4) as response:
            payload = response.read(1_048_577)
        if len(payload) > 1_048_576:
            raise ValueError("Proxmox response too large")
        return json.loads(payload)["data"]

    observed = int(time.time())
    status, metrics = 0, []
    try:
        metrics, failed_nodes = collect(get, args.node, set(args.expected_guest))
        status = 1
        if failed_nodes:
            print("Node utilization unavailable for: " + ", ".join(failed_nodes))
    except (OSError, ValueError, TypeError, KeyError, StopIteration):
        print("Proxmox API data unavailable. Check reachability, certificate trust and token permissions.")
    metrics.extend((f"hia_proxmox_api_up {status}", f"hia_proxmox_observed_timestamp_seconds {observed}"))
    write_metric(args.directory, "hia-proxmox.prom", "\n".join(metrics))


if __name__ == "__main__":
    main()
