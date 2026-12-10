"""Evaluate timestamped observations independently of the scheduler's freshness."""
from datetime import datetime, timezone
from math import isfinite

from .errors import ConfigError


def validate_evidence(spec, fields):
    if not isinstance(spec, dict) or set(spec) != {"timestampField", "expectedSeconds", "warnSeconds", "errorSeconds"}:
        raise ConfigError("evidence requires timestampField, expectedSeconds, warnSeconds and errorSeconds")
    if not isinstance(spec["timestampField"], str) or spec["timestampField"] not in fields:
        raise ConfigError("evidence.timestampField must name a configured field")
    limits = [spec[key] for key in ("expectedSeconds", "warnSeconds", "errorSeconds")]
    if any(type(value) is not int for value in limits) or not 0 < limits[0] <= limits[1] < limits[2]:
        raise ConfigError("evidence intervals must be positive integer seconds in increasing order")
    if set(fields) & set(EVIDENCE_FIELDS):
        raise ConfigError("evidence output fields overlap with configured fields")


EVIDENCE_FIELDS = ("verified_at", "age_seconds", "expected_seconds", "evidence_status")


def evaluate_evidence(values, spec, *, now=None):
    raw = values.get(spec["timestampField"])
    now = datetime.now(timezone.utc) if now is None else now
    result = {"expected_seconds": spec["expectedSeconds"], "evidence_status": "UNKNOWN",
              "verified_at": None, "age_seconds": None}
    try:
        if isinstance(raw, str):
            timestamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                return result
        elif type(raw) in {int, float} and isfinite(raw) and raw > 0:
            timestamp = datetime.fromtimestamp(raw, timezone.utc)
        else:
            return result
        age = (now - timestamp).total_seconds()
    except (ValueError, OverflowError, OSError):
        return result
    if age < -60:
        return result
    age = max(0, int(age))
    status = "ERROR" if age >= spec["errorSeconds"] else "WARN" if age >= spec["warnSeconds"] else "OK"
    result.update(verified_at=timestamp.astimezone(timezone.utc).isoformat(timespec="seconds"),
                  age_seconds=age, evidence_status=status)
    return result
