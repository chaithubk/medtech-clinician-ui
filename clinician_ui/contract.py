"""Telemetry contract validation against vendored JSON Schemas (fail closed).

Uses fastjsonschema (pure Python, draft-04/06/07). jsonschema >= 4.18 pulls
rpds-py (Rust), which forces a Rust toolchain build into the device image.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

import fastjsonschema

from .contract_compat import ACCEPT_NEWER_MINOR, REJECT, check_version, strip_unknown_fields

log = logging.getLogger(__name__)
LOG_INTERVAL_S = 60.0


def _reject_constant(name: str) -> float:
    """json.loads accepts NaN and Infinity, which are not JSON and pass every range check."""
    raise ValueError(f"non-finite number {name}")


class ContractError(ValueError):
    """Payload or schema does not satisfy the pinned telemetry contract."""


class VersionMismatchError(ContractError):
    """Payload `version` is not accepted by the pinned contract (ADR 0003).

    Not a schema violation: callers drop the payload and keep the last valid state.
    """


class OutOfRangeError(ContractError):
    """A value is outside a schema minimum/maximum (ADR 0002 validity limit).

    The payload is well formed but not credible: callers drop it and keep the last
    valid state instead of treating the stream as broken.
    """


class SchemaContract:
    """One payload type validated against one vendored JSON Schema."""

    kind = "telemetry"

    def __init__(self, schema_path: Path, pin_version: Optional[str] = None) -> None:
        self.schema_path = schema_path
        self.pin_version = pin_version  # "3.0.0"; None skips the version rule
        self.version_rejections = 0
        self._last_logged: Dict[str, float] = {}
        try:
            schema = json.loads(Path(schema_path).read_text())
            self._validate = fastjsonschema.compile(schema)
            self._schema = schema
        except (OSError, ValueError, fastjsonschema.JsonSchemaDefinitionException) as exc:
            raise ContractError(f"Cannot load {self.kind} schema from {schema_path}: {exc}") from exc
        if not isinstance(schema.get("required"), list) or not isinstance(schema.get("properties"), dict):
            raise ContractError(f"Schema {schema_path} lacks 'required'/'properties'")

    def parse(self, raw: bytes | str) -> Dict[str, Any]:
        try:
            payload = json.loads(raw, parse_constant=_reject_constant)
        except ValueError as exc:
            raise ContractError(f"Payload is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ContractError("Payload is not a JSON object")
        if self.pin_version is not None:
            payload = self._apply_version_rule(payload)
        try:
            self._validate(payload)
        except fastjsonschema.JsonSchemaValueException as exc:
            # exc.path starts with the root name ("data"); drop it.
            where = "/".join(str(p) for p in exc.path[1:]) or "<root>"
            error_cls = OutOfRangeError if exc.rule in ("minimum", "maximum") else ContractError
            raise error_cls(
                f"Contract violation at {where}: {exc.message} (schema: {self.schema_path})"
            ) from exc
        return payload

    def _apply_version_rule(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """ADR 0003: reject other MAJORs, warn and strip unknown fields on a newer MINOR."""
        received = payload.get("version")
        outcome = check_version(received, str(self.pin_version))
        if outcome == REJECT:
            self.version_rejections += 1
            msg = f"{self.kind} version {received!r} not accepted by pin {self.pin_version}"
            self._log_limited(logging.ERROR, f"reject:{received!r}", msg + " (reason=version)")
            raise VersionMismatchError(msg)
        if outcome == ACCEPT_NEWER_MINOR:
            payload, removed = strip_unknown_fields(payload, self._schema)
            self._log_limited(
                logging.WARNING,
                f"newer:{received}",
                f"{self.kind} version {received} is newer than pin {self.pin_version}; "
                f"stripped unknown fields {removed}",
            )
        return payload

    def _log_limited(self, level: int, key: str, message: str) -> None:
        """First occurrence per key, then at most once a minute."""
        now = time.monotonic()
        if now - self._last_logged.get(key, -LOG_INTERVAL_S) >= LOG_INTERVAL_S:
            self._last_logged[key] = now
            log.log(level, message)


class VitalsContract(SchemaContract):
    kind = "vitals"


class PredictionContract(SchemaContract):
    kind = "prediction"


class PredictionStatusContract(SchemaContract):
    kind = "prediction status"


class AlarmStateContract(SchemaContract):
    kind = "alarm state"


class AlarmAckContract(SchemaContract):
    kind = "alarm acknowledgement"
