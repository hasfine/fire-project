"""工具契约注册表：加载 docs/contracts/*.yaml，编译为 JSON Schema，并提供入参校验。

设计要点（api-and-interface-design 契约先行）：
- 契约文件是唯一事实来源；文件名必须与契约 name 一致，防止契约漂移；
- 校验失败不抛异常，统一返回 ValidationResult（一致的错误语义），由 Agent 主循环回错给 LLM 修正；
- additionalProperties=False：LLM 多传字段直接拒绝，这是防止越权拼接入参的第一道闸。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

# 契约字段类型 → JSON Schema 类型的映射（enum 在 _compile_field 中特判）
_TYPE_MAP = {
    "string": {"type": "string"},
    "integer": {"type": "integer"},
    "number": {"type": "number"},
    "boolean": {"type": "boolean"},
}

_VALIDATOR = jsonschema.Draft7Validator


@dataclass(frozen=True)
class FieldError:
    """单条校验错误：code 供程序分支（主循环据此组织回错话术），field 定位出错入参。"""

    code: str
    field: str
    message: str


@dataclass(frozen=True)
class ValidationResult:
    """校验结果：ok=False 时 errors 必非空。"""

    ok: bool
    errors: tuple[FieldError, ...] = ()


@dataclass(frozen=True)
class Contract:
    """一份冻结的工具契约：input_spec/output_spec 为契约原文，input_schema 为编译产物。"""

    name: str
    description: str
    risk_level: str
    input_spec: dict[str, Any]
    output_spec: dict[str, Any]
    input_schema: dict[str, Any]

    def llm_descriptor(self) -> dict[str, Any]:
        """生成给 LLM 的 tool-calling 描述（主循环把它喂给模型做工具选择）。"""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_schema,
        }


def _compile_field(spec: dict[str, Any]) -> dict[str, Any]:
    field_type = spec.get("type", "string")
    if field_type == "enum":
        schema: dict[str, Any] = {"type": "string", "enum": list(spec["values"])}
    elif field_type in _TYPE_MAP:
        schema = dict(_TYPE_MAP[field_type])
    else:
        raise ValueError(f"unsupported field type: {field_type!r}")
    if "max" in spec:
        schema["maximum"] = spec["max"]
    if "default" in spec:
        schema["default"] = spec["default"]
    return schema


def _compile_input_schema(input_spec: dict[str, Any]) -> dict[str, Any]:
    properties = {name: _compile_field(spec) for name, spec in input_spec.items()}
    required = [name for name, spec in input_spec.items() if spec.get("required")]
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _parse_contract(raw: dict[str, Any], source: Path) -> Contract:
    missing = {"name", "description", "input", "output"} - raw.keys()
    if missing:
        raise ValueError(f"{source.name}: contract missing keys {sorted(missing)}")
    return Contract(
        name=raw["name"],
        description=raw["description"],
        risk_level=raw.get("risk_level", "L0"),
        input_spec=raw["input"],
        output_spec=raw["output"],
        input_schema=_compile_input_schema(raw["input"]),
    )


def _classify(error: jsonschema.ValidationError) -> FieldError:
    """把 jsonschema 的错误翻译成稳定错误码，主循环按码组织给 LLM 的修正提示。"""
    field_path = ".".join(str(p) for p in error.absolute_path)
    if error.validator == "required":
        missing = error.message.split("'")[1]
        return FieldError("MISSING_REQUIRED", missing, error.message)
    if error.validator == "additionalProperties":
        return FieldError("UNKNOWN_FIELD", field_path, error.message)
    if error.validator == "enum":
        return FieldError("ENUM_VIOLATION", field_path, error.message)
    if error.validator == "maximum":
        return FieldError("LIMIT_EXCEEDED", field_path, error.message)
    if error.validator == "type":
        return FieldError("TYPE_ERROR", field_path, error.message)
    return FieldError("VALIDATION_ERROR", field_path, error.message)


class ContractRegistry:
    """契约集合的运行时视图：只读，加载期即完成编译与完整性检查。"""

    def __init__(self, contracts: dict[str, Contract]):
        self._contracts = dict(contracts)

    @classmethod
    def load(cls, contracts_dir: str | Path) -> "ContractRegistry":
        directory = Path(contracts_dir)
        if not directory.is_dir():
            raise FileNotFoundError(f"contracts dir not found: {directory}")
        contracts: dict[str, Contract] = {}
        for file in sorted(directory.glob("*.yaml")):
            raw = yaml.safe_load(file.read_text(encoding="utf-8"))
            contract = _parse_contract(raw, file)
            if contract.name in contracts:
                raise ValueError(f"duplicate contract name: {contract.name}")
            if file.stem != contract.name:
                raise ValueError(
                    f"{file.name}: filename must equal contract name {contract.name!r}"
                )
            contracts[contract.name] = contract
        if not contracts:
            raise ValueError(f"no contracts found in {directory}")
        return cls(contracts)

    def names(self) -> list[str]:
        return sorted(self._contracts)

    def get(self, name: str) -> Contract:
        return self._contracts[name]

    def llm_descriptors(self) -> list[dict[str, Any]]:
        return [self._contracts[name].llm_descriptor() for name in self.names()]

    def validate_input(self, name: str, args: dict[str, Any]) -> ValidationResult:
        """边界校验入口：未知工具/非对象入参/字段违规，统一走 ValidationResult，不抛异常。"""
        contract = self._contracts.get(name)
        if contract is None:
            return ValidationResult(
                ok=False,
                errors=(FieldError("TOOL_NOT_FOUND", "", f"unknown tool: {name}"),),
            )
        if not isinstance(args, dict):
            return ValidationResult(
                ok=False,
                errors=(FieldError("TYPE_ERROR", "", "args must be an object"),),
            )
        errors = tuple(
            _classify(e)
            for e in sorted(
                _VALIDATOR(contract.input_schema).iter_errors(args),
                key=lambda e: list(e.absolute_path),
            )
        )
        return ValidationResult(ok=not errors, errors=errors)
