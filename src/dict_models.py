"""数据字典平台核心数据模型、枚举常量与版本/校验工具。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

TZ_CN = timezone(timedelta(hours=8))

VALID_DATA_TYPES = {"string", "integer", "float", "boolean_01", "date", "enum"}
VALID_STATUSES = {"draft", "in-review", "active", "deprecated", "superseded"}
VALID_ROLES = {
    "solver_constraint",
    "preprocess_derived",
    "des_param",
    "report_audit",
    "reserved_unused",
}
VALID_OBJECT_KINDS = {"input_csv", "policy_kv", "derived_metric_group", "output_csv"}
VALID_SCOPES = {"aerospace", "generic", "both"}
VALID_CONSUMPTION = {"active", "partial", "reference_only"}
VALID_CHANGE_TYPES = {"patch", "minor", "major"}

# 只要 diff 中包含以下任一属性键，自动判定为影响计算或校验代码逻辑 (impacts_code = True)
CODE_IMPACT_KEYS = {
    "field_name",
    "data_type",
    "unit_code",
    "required",
    "enum_ref",
    "min_value",
    "max_value",
    "implementation_role",
    "calculation_formula",
    "status",
    "param_key",
}


class DictValidationError(ValueError):
    """字典字段、状态或校验规则违规错误（映射到 HTTP 400）。"""


class DictNotFoundError(KeyError):
    """字典实体不存在错误（映射到 HTTP 404）。"""


class DictConflictError(ValueError):
    """字典唯一键冲突错误（映射到 HTTP 409）。"""


class NoOpChangeError(ValueError):
    """保存时未产生实质属性变更。"""


def now_iso_cn() -> str:
    return datetime.now(TZ_CN).isoformat(timespec="seconds")


def bump_semver(version: str, change_type: str) -> str:
    """按语义化版本规则递增版本号。"""
    if change_type not in VALID_CHANGE_TYPES:
        raise DictValidationError(f"非法变更类型: {change_type}")
    parts = str(version or "1.0.0").strip().split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        major, minor, patch = 1, 0, 0
    else:
        major, minor, patch = int(parts[0]), int(parts[1]), int(parts[2])
    if change_type == "major":
        return f"{major + 1}.0.0"
    if change_type == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def compute_dict_diff(before: dict[str, Any], after: dict[str, Any], ignore_keys: Optional[set[str]] = None) -> dict[str, dict[str, Any]]:
    """计算两个字典记录间的属性级 Diff（排除自动维护的时间戳与版本号）。"""
    skip = ignore_keys or {"version", "updated_at", "effective_from"}
    diff: dict[str, dict[str, Any]] = {}
    all_keys = sorted((set(before.keys()) | set(after.keys())) - skip)
    for k in all_keys:
        vb = before.get(k)
        va = after.get(k)
        if vb != va:
            diff[k] = {"before": vb, "after": va}
    return diff


def diff_impacts_code(diff: dict[str, dict[str, Any]]) -> bool:
    """判断属性级变更是否影响程序读取、校验或数学求解。"""
    for k, pair in diff.items():
        if k == "status":
            if pair.get("after") in ("deprecated", "superseded") or pair.get("before") in ("deprecated", "superseded"):
                return True
            continue
        if k in CODE_IMPACT_KEYS:
            return True
    return False


@dataclass
class UnitSpec:
    code: str
    label_cn: str
    dimension: str
    to_base_multiplier: float
    warning_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EnumValueSpec:
    code: str
    label_cn: str
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EnumSpec:
    id: str
    name_cn: str
    values: list[EnumValueSpec]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name_cn": self.name_cn, "values": [v.to_dict() for v in self.values]}


@dataclass
class DomainSpec:
    id: str
    name: str
    order: int
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ObjectSpec:
    id: str
    domain_id: str
    name: str
    display_name_cn: str
    object_kind: str
    template_scope: str
    relative_path: str
    owner_dept: str
    primary_key: list[str]
    code_binding: Optional[str]
    consumption_status: str
    description: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FieldSpec:
    id: str
    object_id: str
    field_name: str
    display_name_cn: str
    business_meaning: str
    detailed_explanation: str
    data_type: str
    unit_code: str
    required: bool
    nullable: bool
    default_value: str = ""
    example_value: str = ""
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    enum_ref: Optional[str] = None
    foreign_key: Optional[dict[str, str]] = None
    owner_dept: str = ""
    erp_plm_source: str = ""
    math_symbol: str = ""
    implementation_role: str = "report_audit"
    calculation_formula: str = ""
    consumed_by: list[str] = field(default_factory=list)
    upstream_field_ids: list[str] = field(default_factory=list)
    deprecated_aliases: list[str] = field(default_factory=list)
    status: str = "active"
    superseded_by: Optional[str] = None
    version: str = "1.0.0"
    effective_from: str = "2026-12-07"
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PolicyParamSpec:
    id: str
    object_id: str
    param_key: str
    display_name_cn: str
    business_meaning: str
    detailed_explanation: str
    data_type: str
    unit_code: str
    enum_ref: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    default_value: str = ""
    template_scope: str = "aerospace"
    implementation_role: str = "preprocess_derived"
    consumed_by: list[str] = field(default_factory=list)
    deprecated_aliases: list[str] = field(default_factory=list)
    status: str = "active"
    version: str = "1.0.0"
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CrossRuleSpec:
    id: str
    name_cn: str
    template_scope: str
    severity: str  # ERROR / WARNING
    rule_type: str
    target_objects: list[str]
    target_fields: list[str]
    expression_desc: str
    remediation_hint: str
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_field_payload(
    rec: dict[str, Any],
    unit_codes: set[str],
    enum_ids: set[str],
    object_ids: set[str],
) -> dict[str, Any]:
    """校验并规范化字段记录，违规时抛出 DictValidationError。"""
    cleaned = dict(rec)
    for req_str in ("id", "object_id", "field_name", "display_name_cn", "business_meaning", "detailed_explanation", "owner_dept"):
        val = str(cleaned.get(req_str, "")).strip()
        if not val:
            raise DictValidationError(f"字段必填属性 {req_str} 不能为空")
        cleaned[req_str] = val

    if cleaned["object_id"] not in object_ids:
        raise DictValidationError(f"所属对象 object_id='{cleaned['object_id']}' 不存在")

    dt = str(cleaned.get("data_type", "")).strip()
    if dt not in VALID_DATA_TYPES:
        raise DictValidationError(f"非法数据类型 data_type='{dt}'，可选值: {sorted(VALID_DATA_TYPES)}")
    cleaned["data_type"] = dt

    uc = str(cleaned.get("unit_code", "")).strip()
    if uc not in unit_codes:
        raise DictValidationError(f"未知单位编码 unit_code='{uc}'，必须引用受控单位字典")
    cleaned["unit_code"] = uc

    er = cleaned.get("enum_ref")
    er = str(er).strip() if er is not None and str(er).strip() else None
    if dt == "enum":
        if not er or er not in enum_ids:
            raise DictValidationError(f"数据类型为 enum 时，enum_ref 必填且必须存在于枚举中心（当前为 '{er}'）")
    elif er is not None and er not in enum_ids:
        raise DictValidationError(f"引用了不存在的枚举 enum_ref='{er}'")
    cleaned["enum_ref"] = er

    role = str(cleaned.get("implementation_role", "")).strip()
    if role not in VALID_ROLES:
        raise DictValidationError(f"非法模型作用角色 implementation_role='{role}'")
    cleaned["implementation_role"] = role

    st = str(cleaned.get("status", "active")).strip()
    if st not in VALID_STATUSES:
        raise DictValidationError(f"非法状态 status='{st}'")
    cleaned["status"] = st

    min_v = cleaned.get("min_value")
    max_v = cleaned.get("max_value")
    min_v = float(min_v) if min_v is not None and str(min_v).strip() != "" else None
    max_v = float(max_v) if max_v is not None and str(max_v).strip() != "" else None
    if min_v is not None and max_v is not None and min_v > max_v:
        raise DictValidationError(f"数值下限 min_value ({min_v}) 不得大于上限 max_value ({max_v})")
    cleaned["min_value"] = min_v
    cleaned["max_value"] = max_v

    cleaned["required"] = bool(cleaned.get("required", False))
    raw_null = cleaned.get("nullable")
    if raw_null is None or raw_null == "":
        cleaned["nullable"] = not cleaned["required"]
    else:
        cleaned["nullable"] = bool(raw_null)
    cleaned["default_value"] = "" if cleaned.get("default_value") is None else str(cleaned.get("default_value"))
    cleaned["example_value"] = "" if cleaned.get("example_value") is None else str(cleaned.get("example_value"))
    cleaned["erp_plm_source"] = "" if cleaned.get("erp_plm_source") is None else str(cleaned.get("erp_plm_source"))
    cleaned["math_symbol"] = "" if cleaned.get("math_symbol") is None else str(cleaned.get("math_symbol"))
    cleaned["calculation_formula"] = "" if cleaned.get("calculation_formula") is None else str(cleaned.get("calculation_formula"))

    for list_k in ("consumed_by", "upstream_field_ids", "deprecated_aliases"):
        raw_l = cleaned.get(list_k)
        if raw_l is None or raw_l == "":
            cleaned[list_k] = []
        elif isinstance(raw_l, str):
            cleaned[list_k] = [x.strip() for x in raw_l.split(",") if x.strip()]
        else:
            cleaned[list_k] = [str(x).strip() for x in raw_l if str(x).strip()]

    fk = cleaned.get("foreign_key")
    if fk == "" or fk is None:
        cleaned["foreign_key"] = None
    elif isinstance(fk, dict):
        obj_fk = str(fk.get("object_id", "")).strip()
        fld_fk = str(fk.get("field_name", "")).strip()
        if not obj_fk or not fld_fk:
            cleaned["foreign_key"] = None
        else:
            cleaned["foreign_key"] = {"object_id": obj_fk, "field_name": fld_fk}
    else:
        raise DictValidationError("foreign_key 格式必须为 {object_id, field_name} 或 null")

    sup = cleaned.get("superseded_by")
    cleaned["superseded_by"] = str(sup).strip() if sup is not None and str(sup).strip() else None
    cleaned["version"] = str(cleaned.get("version") or "1.0.0")
    cleaned["effective_from"] = str(cleaned.get("effective_from") or now_iso_cn()[:10])
    cleaned["updated_at"] = str(cleaned.get("updated_at") or now_iso_cn())
    return cleaned


def validate_policy_payload(
    rec: dict[str, Any],
    unit_codes: set[str],
    enum_ids: set[str],
    object_ids: set[str],
) -> dict[str, Any]:
    """校验并规范化表 7 全局策略参数记录。"""
    cleaned = dict(rec)
    for req_str in ("id", "object_id", "param_key", "display_name_cn", "business_meaning", "detailed_explanation"):
        val = str(cleaned.get(req_str, "")).strip()
        if not val:
            raise DictValidationError(f"策略参数必填属性 {req_str} 不能为空")
        cleaned[req_str] = val

    if cleaned["object_id"] not in object_ids:
        raise DictValidationError(f"策略所属对象 object_id='{cleaned['object_id']}' 不存在")

    dt = str(cleaned.get("data_type", "string")).strip()
    if dt not in VALID_DATA_TYPES:
        raise DictValidationError(f"非法数据类型 data_type='{dt}'")
    cleaned["data_type"] = dt

    uc = str(cleaned.get("unit_code", "NONE")).strip()
    if uc not in unit_codes:
        raise DictValidationError(f"未知单位编码 unit_code='{uc}'")
    cleaned["unit_code"] = uc

    er = cleaned.get("enum_ref")
    er = str(er).strip() if er is not None and str(er).strip() else None
    if dt == "enum" and (not er or er not in enum_ids):
        raise DictValidationError(f"枚举策略参数缺少有效 enum_ref: '{er}'")
    cleaned["enum_ref"] = er

    min_v = cleaned.get("min_value")
    max_v = cleaned.get("max_value")
    min_v = float(min_v) if min_v is not None and str(min_v).strip() != "" else None
    max_v = float(max_v) if max_v is not None and str(max_v).strip() != "" else None
    if min_v is not None and max_v is not None and min_v > max_v:
        raise DictValidationError(f"策略参数 min_value ({min_v}) > max_value ({max_v})")
    cleaned["min_value"] = min_v
    cleaned["max_value"] = max_v

    role = str(cleaned.get("implementation_role", "preprocess_derived")).strip()
    if role not in VALID_ROLES:
        raise DictValidationError(f"非法模型作用角色 implementation_role='{role}'")
    cleaned["implementation_role"] = role

    st = str(cleaned.get("status", "active")).strip()
    if st not in VALID_STATUSES:
        raise DictValidationError(f"非法状态 status='{st}'")
    cleaned["status"] = st
    cleaned["default_value"] = "" if cleaned.get("default_value") is None else str(cleaned.get("default_value"))
    cleaned["template_scope"] = str(cleaned.get("template_scope", "aerospace")).strip()

    for list_k in ("consumed_by", "deprecated_aliases"):
        raw_l = cleaned.get(list_k)
        if raw_l is None or raw_l == "":
            cleaned[list_k] = []
        elif isinstance(raw_l, str):
            cleaned[list_k] = [x.strip() for x in raw_l.split(",") if x.strip()]
        else:
            cleaned[list_k] = [str(x).strip() for x in raw_l if str(x).strip()]

    cleaned["version"] = str(cleaned.get("version") or "1.0.0")
    cleaned["updated_at"] = str(cleaned.get("updated_at") or now_iso_cn())
    return cleaned
