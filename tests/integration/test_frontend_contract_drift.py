"""Bi-directional PDCT check: verify frontend mock fixtures against OpenAPI schemas."""

from __future__ import annotations

import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from tests._helpers import REPO_ROOT, load_openapi_spec

FIXTURES_PATH = (
    REPO_ROOT / "apps" / "frontend" / "tests" / "fixtures" / "api-contract-fixtures.json"
)
REQUIRED_CONSUMER_SCHEMAS = frozenset(
    {
        "LotOccupancySummary",
        "LotSlotsResponse",
        "CameraListResponse",
        "ZoneListResponse",
        "ViolationListResponse",
        "SystemHealthResponse",
        "SystemSettingsResponse",
        "ErrorResponse",
    }
)


def _load_fixtures() -> dict[str, Any]:
    raw = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), "api-contract-fixtures.json must contain a JSON object"
    return raw


def _build_validator(openapi_spec: dict[str, Any], schema_name: str) -> Draft202012Validator:
    schema = {
        "$ref": f"#/components/schemas/{schema_name}",
        "components": openapi_spec["components"],
    }
    return Draft202012Validator(schema, format_checker=FormatChecker())


def test_frontend_fixtures_cover_all_required_schemas_and_exist_in_openapi() -> None:
    openapi_spec = load_openapi_spec()
    openapi_schemas = openapi_spec.get("components", {}).get("schemas", {})
    fixtures = _load_fixtures()

    missing_required = REQUIRED_CONSUMER_SCHEMAS - set(fixtures.keys())
    assert not missing_required, f"Missing canonical frontend fixtures: {sorted(missing_required)}"

    unknown_schemas = set(fixtures.keys()) - set(openapi_schemas.keys())
    assert not unknown_schemas, (
        f"Frontend fixture schema keys not found in openapi.yaml: {sorted(unknown_schemas)}"
    )


def test_all_frontend_contract_fixtures_strictly_conform_to_openapi() -> None:
    openapi_spec = load_openapi_spec()
    fixtures = _load_fixtures()

    for schema_name, payload in fixtures.items():
        validator = _build_validator(openapi_spec, schema_name)
        errors = sorted(validator.iter_errors(payload), key=lambda err: list(err.absolute_path))
        assert not errors, (
            f"Contract drift detected for fixture '{schema_name}': "
            + "; ".join(f"{list(e.absolute_path)}: {e.message}" for e in errors)
        )


def test_contract_drift_validator_catches_missing_required_extra_field_and_bad_enum() -> None:
    openapi_spec = load_openapi_spec()
    fixtures = _load_fixtures()

    settings_validator = _build_validator(openapi_spec, "SystemSettingsResponse")
    missing_field = dict(fixtures["SystemSettingsResponse"])
    missing_field.pop("worker_max_fps")
    with pytest.raises(ValidationError):
        settings_validator.validate(missing_field)

    extra_field = dict(fixtures["SystemSettingsResponse"])
    extra_field["stale_uncontracted_field"] = True
    with pytest.raises(ValidationError):
        settings_validator.validate(extra_field)

    health_validator = _build_validator(openapi_spec, "SystemHealthResponse")
    bad_enum = dict(fixtures["SystemHealthResponse"])
    bad_enum["worker_status"] = "RUNNING"
    with pytest.raises(ValidationError):
        health_validator.validate(bad_enum)
