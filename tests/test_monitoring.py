import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from home_infra_agent.config import discover_jobs, validate_task
from home_infra_agent.evidence import evaluate_evidence
from home_infra_agent.errors import ConfigError
from home_infra_agent.mqtt import discovery_configs
from home_infra_agent.providers.dns import DnsProvider
from home_infra_agent.providers.kubernetes import argo_health, snapshot_health


ROOT = Path(__file__).parents[1]
CADENCE = dict(timestampField="epoch", expectedSeconds=100, warnSeconds=120, errorSeconds=150)


@pytest.mark.parametrize(("epoch", "status"), [
    (1000, "OK"), (880, "WARN"), (850, "ERROR"), (None, "UNKNOWN"),
    ("2026-01-03T00:00:00", "UNKNOWN"), (1200, "UNKNOWN"), (float("inf"), "UNKNOWN"),
])
def test_evidence_thresholds(epoch, status):
    summary = evaluate_evidence({"epoch": epoch}, CADENCE, now=datetime.fromtimestamp(1000, timezone.utc))
    assert summary["evidence_status"] == status
    assert summary["expected_seconds"] == 100
    assert (summary["age_seconds"] is None) == (status == "UNKNOWN")


def test_evidence_schema_refuses_invalid_thresholds():
    task = dict(type="http", url="https://example.invalid",
                extract={"epoch": {"path": "$.epoch", "type": "number"}},
                evidence=CADENCE | {"warnSeconds": 10})
    with pytest.raises(ConfigError, match="intervals"):
        validate_task("test", task)


def test_configured_backup_http_isolated_failures_and_recovery():
    class Source(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.headers["Authorization"] == "Bearer fixture"
            self.send_response(self.server.code)
            self.end_headers()
            self.wfile.write(self.server.payload)

    jobs, errors = discover_jobs(ROOT / "config/jobs")
    assert not errors
    job = next(job for job in jobs if job.id == "backup-postgres")
    source = job.task_configs["creation_epoch"]
    with ThreadingHTTPServer(("127.0.0.1", 0), Source) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        source["url"] = f"http://127.0.0.1:{server.server_port}"
        source["auth"] = {"type": "bearer", "tokenEnv": "TEST_MONITOR_TOKEN"}
        # Run the production creation task independently with the same MQTT config.
        job.task_configs = {"creation_epoch": source}
        try:
            from unittest.mock import patch
            with patch.dict("os.environ", {"TEST_MONITOR_TOKEN": "fixture"}):
                server.code, server.payload = 200, b'{"status":"success","data":{"result":[]}}'
                unknown = job.run()
                assert unknown.status == "UNKNOWN"
                server.code = 401
                assert job.run().status == "ERROR"
                server.code, server.payload = 200, b"not-json"
                assert job.run().status == "ERROR"
                now = datetime.now(timezone.utc).timestamp()
                server.payload = json.dumps({"status": "success", "data": {
                    "result": [{"value": [now, str(now - 40 * 86400)]}]}}).encode()
                assert job.run().status == "ERROR"
                server.payload = json.dumps({"status": "success", "data": {
                    "result": [{"value": [now, str(now)]}]}}).encode()
                recovered = job.run()
                assert recovered.status == "OK"
                assert recovered.values["creation_epoch.verified_at"]
                for result in (unknown, recovered):
                    configs = dict(discovery_configs(job, result))
                    assert "homeassistant/sensor/home_infra_agent_backup-postgres_creation_epoch_verified_at/config" in configs
        finally:
            server.shutdown()
            worker.join()


def test_argo_suspension_is_explicit_and_operations_are_monitored():
    def app(name, health, phase="Succeeded"):
        return {"metadata": {"name": name}, "status": {"health": {"status": health},
                "sync": {"status": "Synced"}, "operationState": {"phase": phase}}}

    a, b = app("active", "Healthy"), app("on-hold", "Suspended")
    assert argo_health([a, b], ["on-hold"])[0] == "OK"
    assert argo_health([a, b], [])[0] == "WARN"
    assert argo_health([app("active", "Healthy", "Failed")], [])[0] == "ERROR"
    assert argo_health([app("active", "Unknown")], [])[0] == "UNKNOWN"


def test_snapshot_selects_latest_ready_and_timezone_aware_entry():
    snapshots = [{"status": {"readyToUse": ready, "creationTime": stamp}} for ready, stamp in [
        (True, "2026-12-07T12:00:04Z"), (True, "malformed"), (False, "2026-12-08T12:00:04Z")]]
    assert snapshot_health(snapshots) == ("OK", {
        "ready_snapshots": 1, "last_snapshot": "2026-12-07T12:00:04+00:00"})
    assert snapshot_health(snapshots[1:])[0] == "UNKNOWN"


def test_dns_detects_wrong_answer_and_timeout(monkeypatch):
    from subprocess import CompletedProcess, TimeoutExpired

    task = {"server": "192.0.2.1", "expected": "192.0.2.5", "name": "example.test", "type": "dns"}
    validate_task("dns", task)
    provider = DnsProvider()

    def reply(argv, **kwargs):
        assert "@192.0.2.1" in argv and kwargs["timeout"] == 2
        return CompletedProcess(argv, 0, stdout="192.0.2.6\n")

    monkeypatch.setattr("subprocess.run", reply)
    assert provider.execute("dns", task, 2)[0] == "ERROR"

    def timeout(*args, **kwargs):
        raise TimeoutExpired("dig", 2)

    monkeypatch.setattr("subprocess.run", timeout)
    assert provider.execute("dns", task, 2)[0] == "UNKNOWN"


@pytest.mark.parametrize("filename", ["publish-proxmox-metrics", "publish-media-metrics", "publish-backup-evidence"])
def test_collector_entrypoints(filename):
    from subprocess import run
    from sys import executable

    result = run([executable, str(ROOT / "scripts" / (filename + ".py")), "--help"],
                 capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr.decode()


def test_proxmox_expected_guest_inventory_and_node_metrics(monkeypatch):
    from importlib import import_module

    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    collector = import_module("publish-proxmox-metrics")
    responses = {
        "/cluster/status": [{"type": "cluster", "quorate": 1}],
        "/cluster/resources?type=vm": [{"type": "qemu", "vmid": 103, "status": "running"},
                                       {"type": "lxc", "vmid": 109, "status": "stopped"}],
        "/nodes/home-lab-0/status": {"cpu": 0.1, "memory": {"used": 4, "total": 8},
                                    "swap": {"used": 0, "total": 0}, "rootfs": {"used": 5, "total": 100}},
    }
    metrics, failures = collector.collect(responses.__getitem__, ["home-lab-0", "home-lab-1"], {103, 202})
    assert "hia_proxmox_expected_guests_unavailable 1" in metrics
    assert "hia_proxmox_guests_stopped 1" in metrics
    assert 'hia_proxmox_memory_used_percent{node="home-lab-0"} 50' in metrics
    assert failures == ["home-lab-1"]


def test_restic_full_failure_survives_successful_backup(tmp_path, monkeypatch):
    from importlib import import_module

    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    publisher = import_module("publish-backup-evidence")
    source = "backup-restic-daily"
    now = 10000
    good = {"status": "OK", "completed_at": now - 20}
    bad = {"status": "ERROR", "completed_at": now - 10}
    payload = {"observed_at": now, "backup": good, "full_check": good, "sample_check": good}
    publisher.publish_restic(tmp_path, source, payload, now)
    integrity = tmp_path / f"hia-{source}-integrity.prom"
    original = integrity.read_text()

    publisher.publish_restic(tmp_path, source, dict(payload, full_check=bad), now)
    attempts = (tmp_path / f"hia-{source}-restic-attempts.prom").read_text()
    assert f'source="{source}",stage="creation"}} 0' in attempts
    assert f'source="{source}",stage="integrity"}} 1' in attempts
    assert integrity.read_text() == original
    with pytest.raises(ValueError, match="stale"):
        publisher.publish_restic(tmp_path, source, payload, now + 180)
