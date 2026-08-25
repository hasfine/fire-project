import pytest

from conftest import CONTRACTS_DIR
from tools.registry import ContractRegistry


@pytest.fixture(scope="module")
def registry():
    return ContractRegistry.load(CONTRACTS_DIR)


EXPECTED_TOOLS = {
    "alarm.query",
    "device.query_status",
    "water.query",
    "elec.query",
    "inspect.query",
    "camera.lookup",
    "camera.get_stream",
    "unit.query",
}


def test_all_seven_contracts_loaded(registry):
    assert set(registry.names()) == EXPECTED_TOOLS


def test_valid_alarm_args_pass(registry):
    result = registry.validate_input(
        "alarm.query",
        {"time_range": "2026-08-03~2026-08-10", "building": "3号楼", "alarm_type": "火警"},
    )
    assert result.ok, result.errors


def test_missing_required_field_rejected(registry):
    result = registry.validate_input("alarm.query", {"building": "3号楼"})
    assert not result.ok
    assert result.errors[0].code == "MISSING_REQUIRED"
    assert result.errors[0].field == "time_range"


def test_enum_violation_rejected(registry):
    result = registry.validate_input(
        "alarm.query", {"time_range": "上周", "alarm_type": "爆炸"}
    )
    assert not result.ok
    assert any(e.code == "ENUM_VIOLATION" and e.field == "alarm_type" for e in result.errors)


def test_limit_over_max_rejected(registry):
    result = registry.validate_input("alarm.query", {"time_range": "上周", "limit": 9999})
    assert not result.ok
    assert any(e.code == "LIMIT_EXCEEDED" for e in result.errors)


def test_unknown_field_rejected(registry):
    result = registry.validate_input(
        "alarm.query", {"time_range": "上周", "unit_id": "U-999"}
    )
    assert not result.ok
    assert any(e.code == "UNKNOWN_FIELD" for e in result.errors)


def test_unknown_tool_rejected(registry):
    result = registry.validate_input("alarm.delete", {})
    assert not result.ok
    assert result.errors[0].code == "TOOL_NOT_FOUND"


def test_boolean_not_accepted_as_integer(registry):
    result = registry.validate_input("alarm.query", {"time_range": "上周", "limit": True})
    assert not result.ok
    assert any(e.code == "TYPE_ERROR" for e in result.errors)


def test_water_query_requires_metric(registry):
    result = registry.validate_input("water.query", {"building": "3号楼"})
    assert not result.ok
    assert any(e.code == "MISSING_REQUIRED" and e.field == "metric" for e in result.errors)


def test_llm_descriptors_match_contracts(registry):
    descriptors = registry.llm_descriptors()
    assert {d["name"] for d in descriptors} == EXPECTED_TOOLS
    for descriptor in descriptors:
        assert descriptor["description"]
        assert descriptor["parameters"]["type"] == "object"
