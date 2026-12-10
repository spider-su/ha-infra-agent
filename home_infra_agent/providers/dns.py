"""Check an expected IPv4 answer from one specified DNS resolver."""
import ipaddress
import re
import subprocess

from ..errors import ConfigError
from .base import TaskProvider


def validate_dns(config):
    if set(config) != {"type", "server", "name", "expected"}:
        raise ConfigError("DNS requires server, name and expected")
    for key in ("server", "expected"):
        try:
            if not isinstance(config[key], str):
                raise ValueError
            ipaddress.IPv4Address(config[key])
        except ValueError:
            raise ConfigError(f"DNS {key} must be an IPv4 address") from None
    name = config["name"]
    if not isinstance(name, str) or len(name) > 253 or not all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in name.rstrip(".").split(".")
    ):
        raise ConfigError("DNS name must be a hostname")


class DnsProvider(TaskProvider):
    def execute(self, task_id, config, timeout):
        try:
            result = subprocess.run(
                ["dig", "-r", "+short", "+tries=1", "+nosearch", "@" + config["server"],
                 config["name"].rstrip(".") + ".", "A"],
                capture_output=True, text=True, timeout=timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "UNKNOWN", {}
        if result.returncode:
            return "UNKNOWN", {}
        addresses = set()
        for line in result.stdout.splitlines():
            try:
                addresses.add(str(ipaddress.IPv4Address(line.strip())))
            except ValueError:
                continue
        matches = addresses == {config["expected"]}
        return ("OK" if matches else "ERROR"), {
            "dns_answer": ", ".join(sorted(addresses)), "dns_matches": matches,
        }
