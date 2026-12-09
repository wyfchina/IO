"""业务数据体检器（红灯阻断 / 黄灯复核）与四方契约一致性核对引擎。"""

from __future__ import annotations

import csv
import dataclasses
import io
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

from src.dict_store import DEFAULT_SCHEMA_DIR, REPO_ROOT, DictionaryStore


@dataclass
class AuditFinding:
    severity: str  # ERROR / WARNING
    rule_id: str
    file_name: str
    row_number: Optional[int]  # 1-based data row (1=首条数据), None 表示表级问题
    field_name: str
    current_value: str
    message: str
    remediation_hint: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DatasetAuditReport:
    data_dir: str
    mode: str
    passed: bool  # error_count == 0
    error_count: int
    warning_count: int
    errors: list[AuditFinding] = field(default_factory=list)
    warnings: list[AuditFinding] = field(default_factory=list)
    checked_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_dir": self.data_dir,
            "mode": self.mode,
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "errors": [e.to_dict() for e in self.errors],
            "warnings": [w.to_dict() for w in self.warnings],
            "checked_files": self.checked_files,
        }

    def to_markdown(self) -> str:
        lines = [
            f"# 业务数据体检报告（{self.mode}）",
            "",
            f"- **数据目录**：`{self.data_dir}`",
            f"- **校验结论**：{'通过（零阻断错误）' if self.passed else '未通过（存在阻断错误）'}",
            f"- **红灯阻断 (ERROR)**：{self.error_count} 项 | **黄灯提醒 (WARNING)**：{self.warning_count} 项",
            "",
        ]
        for title, items in [("红灯阻断项 (ERROR)", self.errors), ("黄灯复核项 (WARNING)", self.warnings)]:
            lines.append(f"## {title}")
            if not items:
                lines.append("_无_")
            else:
                lines.append("| 规则 | 文件 | 行号 | 字段 | 当前值 | 问题描述 | 修改建议 |")
                lines.append("| :--- | :--- | :---: | :--- | :--- | :--- | :--- |")
                for it in items:
                    rn = "-" if it.row_number is None else str(it.row_number)
                    lines.append(
                        f"| `{it.rule_id}` | `{it.file_name}` | {rn} | `{it.field_name}` | `{it.current_value}` | {it.message} | {it.remediation_hint} |"
                    )
            lines.append("")
        return "\n".join(lines)

    def to_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["severity", "rule_id", "file_name", "row_number", "field_name", "current_value", "message", "remediation_hint"])
        for it in self.errors + self.warnings:
            writer.writerow([it.severity, it.rule_id, it.file_name, it.row_number or "", it.field_name, it.current_value, it.message, it.remediation_hint])
        return buf.getvalue()


@dataclass
class ContractCheckItem:
    check_name: str
    passed: bool
    summary: str
    discrepancies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ContractAuditReport:
    passed: bool
    checks: list[ContractCheckItem]
    checked_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checked_at": self.checked_at,
            "checks": [c.to_dict() for c in self.checks],
        }


def _is_blank(val: Any) -> bool:
    if val is None:
        return True
    s = str(val).strip()
    return s == "" or s.lower() == "nan"


def _parse_cell_value(val: str, data_type: str) -> tuple[bool, Any, str]:
    s = val.strip()
    if data_type == "string":
        return True, s, ""
    if data_type == "enum":
        return True, s, ""
    if data_type == "integer":
        try:
            fv = float(s)
            if abs(fv - round(fv)) > 1e-9:
                return False, None, f"期望整数，实际为小数 '{s}'"
            return True, int(round(fv)), ""
        except ValueError:
            return False, None, f"无法解析为整数 '{s}'"
    if data_type == "float":
        try:
            fv = float(s)
            if not np.isfinite(fv):
                return False, None, f"数值非有限实数 '{s}'"
            return True, fv, ""
        except ValueError:
            return False, None, f"无法解析为数值 '{s}'"
    if data_type == "boolean_01":
        if s in ("0", "1", "0.0", "1.0"):
            return True, int(float(s)), ""
        return False, None, f"布尔标识必须填 0 或 1，实际为 '{s}'"
    if data_type == "date":
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            return True, s, ""
        return False, None, f"日期须符合 YYYY-MM-DD 格式，实际为 '{s}'"
    return True, s, ""


def audit_dataset_directory(
    data_dir: str | Path,
    mode: str = "aerospace",
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
) -> DatasetAuditReport:
    """严格依据 schema/dictionary.json 对指定数据目录执行全面业务数据体检。"""
    store = DictionaryStore(schema_dir)
    dictionary = store.load_dictionary()
    base = Path(data_dir)

    enums_map: dict[str, set[str]] = {
        e["id"]: {v["code"] for v in e["values"]} for e in dictionary["enums"]
    }
    objects_by_id = {o["id"]: o for o in dictionary["objects"]}
    target_objects = [
        o for o in dictionary["objects"]
        if o["object_kind"] in ("input_csv", "policy_kv") and o["template_scope"] == mode
    ]
    fields_by_obj: dict[str, list[dict[str, Any]]] = {}
    for f in dictionary["fields"]:
        if f["status"] == "active":
            fields_by_obj.setdefault(f["object_id"], []).append(f)

    policy_by_obj: dict[str, dict[str, dict[str, Any]]] = {}
    for p in dictionary["policy_params"]:
        if p["status"] == "active":
            policy_by_obj.setdefault(p["object_id"], {})[p["param_key"]] = p

    rules_enabled = {r["id"]: r for r in dictionary["cross_rules"] if r.get("enabled", True)}

    findings: list[AuditFinding] = []
    checked_files: list[str] = []
    tables_df: dict[str, pd.DataFrame] = {}

    def add_finding(sev: str, rule_id: str, fname: str, rnum: Optional[int], fld: str, val: Any, msg: str, hint: str) -> None:
        findings.append(AuditFinding(sev, rule_id, fname, rnum, fld, "" if val is None else str(val), msg, hint))

    # 1. 表级存在性、表头一致性与单元格级基础校验
    for obj in target_objects:
        oid = obj["id"]
        file_name = Path(obj["relative_path"]).name
        fpath = base / file_name
        is_ref_only = obj["consumption_status"] == "reference_only"

        if not fpath.exists():
            sev = "WARNING" if is_ref_only else "ERROR"
            add_finding(sev, "FILE_MISSING", file_name, None, "", "", f"缺少数据文件 {file_name}", "请从模板目录补全对应 CSV 文件")
            continue

        checked_files.append(file_name)
        df = pd.read_csv(fpath, dtype=str, keep_default_na=False)
        tables_df[oid] = df

        active_fields = fields_by_obj.get(oid, [])
        expected_cols = [f["field_name"] for f in active_fields]
        actual_cols = list(df.columns)

        for col in expected_cols:
            if col not in actual_cols:
                fmeta = next(f for f in active_fields if f["field_name"] == col)
                sev = "ERROR" if fmeta["required"] and not is_ref_only else "WARNING"
                add_finding(sev, "COLUMN_MISSING", file_name, None, col, "", f"缺少字典定义的列 '{col}'", "请核对是否误删模板表头")
        for col in actual_cols:
            if col not in expected_cols:
                add_finding("WARNING", "EXTRA_COLUMN", file_name, None, col, "", f"存在字典未登记的多余列 '{col}'", "如属新增业务字段请先在字典中登记")

        # 主键重复性校验
        pk_cols = obj.get("primary_key", [])
        if pk_cols and all(c in actual_cols for c in pk_cols) and len(df) > 0:
            seen_pk: dict[tuple[str, ...], int] = {}
            for r_idx, row in df.iterrows():
                pk_val = tuple(str(row[c]).strip() for c in pk_cols)
                if any(v == "" for v in pk_val):
                    continue
                if pk_val in seen_pk:
                    add_finding(
                        "ERROR", "PK_DUPLICATE", file_name, int(r_idx) + 1, ",".join(pk_cols),
                        "|".join(pk_val), f"主键重复（与第 {seen_pk[pk_val]} 行冲突）", "清理重复主键记录"
                    )
                else:
                    seen_pk[pk_val] = int(r_idx) + 1

        # 逐行字段类型、必填、范围与枚举校验
        for fmeta in active_fields:
            col = fmeta["field_name"]
            if col not in actual_cols:
                continue
            dt = fmeta["data_type"]
            er = fmeta.get("enum_ref")
            min_v = fmeta.get("min_value")
            max_v = fmeta.get("max_value")
            req = bool(fmeta.get("required"))
            nullable = bool(fmeta.get("nullable"))

            for r_idx, row in df.iterrows():
                r_num = int(r_idx) + 1
                raw_val = str(row[col]).strip()
                if raw_val == "":
                    if req and not nullable:
                        add_finding(
                            "ERROR", "REQUIRED_EMPTY", file_name, r_num, col, "",
                            f"必填字段 '{fmeta['display_name_cn']}' 为空", f"请联系 {fmeta['owner_dept']} 补填本单元格"
                        )
                    continue

                ok, parsed_val, err_msg = _parse_cell_value(raw_val, dt)
                if not ok:
                    add_finding("ERROR", "TYPE_INVALID", file_name, r_num, col, raw_val, err_msg, f"请按数据类型 {dt} 修正")
                    continue

                if er and er in enums_map:
                    if raw_val not in enums_map[er]:
                        add_finding(
                            "ERROR", "ENUM_INVALID", file_name, r_num, col, raw_val,
                            f"非法枚举值 '{raw_val}'，允许集合为 {sorted(enums_map[er])}", "请对照数据字典或使用 Excel 下拉菜单选择"
                        )
                if isinstance(parsed_val, (int, float)):
                    if min_v is not None and parsed_val < min_v - 1e-9:
                        add_finding("ERROR", "MIN_VALUE_VIOLATION", file_name, r_num, col, raw_val, f"数值 {parsed_val} 小于允许下限 {min_v}", "核实计量单位或录入数值")
                    if max_v is not None and parsed_val > max_v + 1e-9:
                        add_finding("ERROR", "MAX_VALUE_VIOLATION", file_name, r_num, col, raw_val, f"数值 {parsed_val} 大于允许上限 {max_v}", "检查是否误把百分比当成小数填入")

        # 若为表 7 policy_kv，补充策略键明细校验
        if obj["object_kind"] == "policy_kv" and "param_key" in df.columns and "param_value" in df.columns:
            p_defs = policy_by_obj.get(oid, {})
            for r_idx, row in df.iterrows():
                r_num = int(r_idx) + 1
                pk = str(row["param_key"]).strip()
                pv = str(row["param_value"]).strip()
                if pk not in p_defs:
                    add_finding("WARNING", "UNKNOWN_POLICY_KEY", file_name, r_num, "param_key", pk, f"未在字典策略中心登记的键 '{pk}'", "核对拼写或补充登记")
                    continue
                if pv == "":
                    continue
                pm = p_defs[pk]
                ok, p_parsed, err_msg = _parse_cell_value(pv, pm["data_type"])
                if not ok:
                    add_finding("ERROR", "POLICY_TYPE_INVALID", file_name, r_num, "param_value", pv, f"策略 {pk}: {err_msg}", "核对策略参数格式")
                    continue
                if pm.get("enum_ref") and pm["enum_ref"] in enums_map and pv not in enums_map[pm["enum_ref"]]:
                    add_finding("ERROR", "POLICY_ENUM_INVALID", file_name, r_num, "param_value", pv, f"策略 {pk} 非法枚举 '{pv}'", f"允许值: {sorted(enums_map[pm['enum_ref']])}")
                if isinstance(p_parsed, (int, float)):
                    if pm.get("min_value") is not None and p_parsed < pm["min_value"] - 1e-9:
                        add_finding("ERROR", "POLICY_RANGE_INVALID", file_name, r_num, "param_value", pv, f"策略 {pk}={p_parsed} < 下限 {pm['min_value']}", "调整至合法区间")
                    if pm.get("max_value") is not None and p_parsed > pm["max_value"] + 1e-9:
                        add_finding("ERROR", "POLICY_RANGE_INVALID", file_name, r_num, "param_value", pv, f"策略 {pk}={p_parsed} > 上限 {pm['max_value']}", "调整至合法区间")

    # 2. 外键完整性校验
    for obj in target_objects:
        oid = obj["id"]
        if oid not in tables_df:
            continue
        df = tables_df[oid]
        fname = Path(obj["relative_path"]).name
        for fmeta in fields_by_obj.get(oid, []):
            fk = fmeta.get("foreign_key")
            col = fmeta["field_name"]
            if not fk or col not in df.columns:
                continue
            ref_oid, ref_col = fk["object_id"], fk["field_name"]
            if ref_oid not in tables_df or ref_col not in tables_df[ref_oid].columns:
                continue
            ref_vals = {str(v).strip() for v in tables_df[ref_oid][ref_col].tolist() if str(v).strip() != ""}
            for r_idx, row in df.iterrows():
                val = str(row[col]).strip()
                if val != "" and val not in ref_vals:
                    add_finding(
                        "ERROR", "FOREIGN_KEY_MISSING", fname, int(r_idx) + 1, col, val,
                        f"外键引用失败：'{val}' 不存在于 {Path(objects_by_id[ref_oid]['relative_path']).name}.{ref_col}",
                        "补充主表记录或修正拼写"
                    )

    # 3. 10 条内置跨字段/跨表业务规则执行
    prefix = "aero" if mode == "aerospace" else "gen"
    items_oid = f"{prefix}.01_items_master"
    bom_oid = f"{prefix}.02_bom_edges"
    fg_oid = f"{prefix}.03a_fg_plan_and_economics" if mode == "aerospace" else f"{prefix}.03a_fg_demand_summary"
    lt_oid = f"{prefix}.04a_leadtime_bimodal_params" if mode == "aerospace" else f"{prefix}.04b_leadtime_params"

    items_df = tables_df.get(items_oid)
    bom_df = tables_df.get(bom_oid)
    fg_df = tables_df.get(fg_oid)
    lt_df = tables_df.get(lt_oid)

    # Rule 1: RULE_LT_P90_GE_P50
    if "RULE_LT_P90_GE_P50" in rules_enabled and lt_df is not None:
        r_meta = rules_enabled["RULE_LT_P90_GE_P50"]
        lt_fn = Path(objects_by_id[lt_oid]["relative_path"]).name
        if mode == "aerospace" and {"mfg_or_sup_lt_p50", "mfg_or_sup_lt_p90"}.issubset(lt_df.columns):
            for idx, row in lt_df.iterrows():
                try:
                    p50, p90 = float(row["mfg_or_sup_lt_p50"]), float(row["mfg_or_sup_lt_p90"])
                    if p90 < p50:
                        add_finding(r_meta["severity"], r_meta["id"], lt_fn, int(idx) + 1, "mfg_or_sup_lt_p90", f"P50={p50}, P90={p90}", "提前期 P90 小于 P50", r_meta["remediation_hint"])
                except ValueError:
                    pass
        elif mode == "generic" and {"lt_min_days", "lt_p50_days", "lt_p90_days", "lt_max_days"}.issubset(lt_df.columns):
            for idx, row in lt_df.iterrows():
                try:
                    lmin, p50, p90, lmax = float(row["lt_min_days"]), float(row["lt_p50_days"]), float(row["lt_p90_days"]), float(row["lt_max_days"])
                    if not (lmin <= p50 <= p90 <= lmax):
                        add_finding(r_meta["severity"], r_meta["id"], lt_fn, int(idx) + 1, "lt_p90_days", f"[{lmin},{p50},{p90},{lmax}]", "通用提前期须满足 min <= P50 <= P90 <= max", r_meta["remediation_hint"])
                except ValueError:
                    pass

    # Rule 2: RULE_JUMP_MAX_GE_MIN
    if "RULE_JUMP_MAX_GE_MIN" in rules_enabled and mode == "aerospace" and lt_df is not None:
        r_meta = rules_enabled["RULE_JUMP_MAX_GE_MIN"]
        lt_fn = Path(objects_by_id[lt_oid]["relative_path"]).name
        if {"jump_extra_lt_min_days", "jump_extra_lt_max_days"}.issubset(lt_df.columns):
            for idx, row in lt_df.iterrows():
                try:
                    jmin, jmax = float(row["jump_extra_lt_min_days"]), float(row["jump_extra_lt_max_days"])
                    if jmax < jmin:
                        add_finding(r_meta["severity"], r_meta["id"], lt_fn, int(idx) + 1, "jump_extra_lt_max_days", f"[{jmin}, {jmax}]", "双峰跳跃延误上限小于下限", r_meta["remediation_hint"])
                except ValueError:
                    pass

    # Rule 3: RULE_BOM_DAG_ACYCLIC
    if "RULE_BOM_DAG_ACYCLIC" in rules_enabled and bom_df is not None and items_df is not None:
        r_meta = rules_enabled["RULE_BOM_DAG_ACYCLIC"]
        bom_fn = Path(objects_by_id[bom_oid]["relative_path"]).name
        if {"parent_item_id", "child_item_id"}.issubset(bom_df.columns) and "item_id" in items_df.columns:
            nodes = {str(v).strip() for v in items_df["item_id"] if str(v).strip()}
            indeg = {n: 0 for n in nodes}
            adj: dict[str, list[str]] = {n: [] for n in nodes}
            for idx, row in bom_df.iterrows():
                p, c = str(row["parent_item_id"]).strip(), str(row["child_item_id"]).strip()
                if p == c and p:
                    add_finding(r_meta["severity"], r_meta["id"], bom_fn, int(idx) + 1, "parent_item_id", p, f"物料 {p} 存在自环引用", r_meta["remediation_hint"])
                elif p in nodes and c in nodes:
                    adj[c].append(p)
                    indeg[p] += 1
            q = [n for n, d in indeg.items() if d == 0]
            vis = 0
            while q:
                u = q.pop(0)
                vis += 1
                for nxt in adj[u]:
                    indeg[nxt] -= 1
                    if indeg[nxt] == 0:
                        q.append(nxt)
            if vis != len(nodes):
                cyc = sorted([n for n, d in indeg.items() if d > 0])
                add_finding(r_meta["severity"], r_meta["id"], bom_fn, None, "parent_item_id,child_item_id", ",".join(cyc[:8]), f"BOM 存在循环依赖（涉及 {len(cyc)} 个料号）", r_meta["remediation_hint"])

    # Rule 4: RULE_FG_ALL_PLANNED
    if "RULE_FG_ALL_PLANNED" in rules_enabled and items_df is not None and fg_df is not None:
        r_meta = rules_enabled["RULE_FG_ALL_PLANNED"]
        fg_fn = Path(objects_by_id[fg_oid]["relative_path"]).name
        if {"item_id", "item_type"}.issubset(items_df.columns) and "item_id" in fg_df.columns:
            fg_master = {str(r["item_id"]).strip() for _, r in items_df.iterrows() if str(r["item_type"]).strip() == "FG"}
            fg_planned = {str(v).strip() for v in fg_df["item_id"] if str(v).strip()}
            missing_fg = sorted(fg_master - fg_planned)
            extra_fg = sorted(fg_planned - fg_master)
            if missing_fg:
                add_finding(r_meta["severity"], r_meta["id"], fg_fn, None, "item_id", ",".join(missing_fg[:8]), f"主数据中有 {len(missing_fg)} 个 FG 成品缺少计划行", r_meta["remediation_hint"])
            if extra_fg:
                add_finding(r_meta["severity"], r_meta["id"], fg_fn, None, "item_id", ",".join(extra_fg[:8]), f"表 3A 中包含非 FG 料号: {extra_fg[:8]}", r_meta["remediation_hint"])

    # Rule 5: RULE_ALL_ITEMS_HAVE_LT
    if "RULE_ALL_ITEMS_HAVE_LT" in rules_enabled and items_df is not None and lt_df is not None:
        r_meta = rules_enabled["RULE_ALL_ITEMS_HAVE_LT"]
        lt_fn = Path(objects_by_id[lt_oid]["relative_path"]).name
        if "item_id" in items_df.columns and "item_id" in lt_df.columns:
            all_it = {str(v).strip() for v in items_df["item_id"] if str(v).strip()}
            lt_it = {str(v).strip() for v in lt_df["item_id"] if str(v).strip()}
            miss_lt = sorted(all_it - lt_it)
            if miss_lt:
                add_finding(r_meta["severity"], r_meta["id"], lt_fn, None, "item_id", ",".join(miss_lt[:8]), f"共有 {len(miss_lt)} 个物料缺少提前期参数行", r_meta["remediation_hint"])

    # Rule 6: RULE_SCRAP_SHELF_LIFE_VALID
    if "RULE_SCRAP_SHELF_LIFE_VALID" in rules_enabled and items_df is not None:
        r_meta = rules_enabled["RULE_SCRAP_SHELF_LIFE_VALID"]
        it_fn = Path(objects_by_id[items_oid]["relative_path"]).name
        if {"shelf_life_days", "min_remaining_shelf_life_days"}.issubset(items_df.columns):
            for idx, row in items_df.iterrows():
                act = str(row.get("expiry_action", "")).strip()
                try:
                    sl = float(row["shelf_life_days"])
                    msl = float(row["min_remaining_shelf_life_days"])
                    is_scrap = (act == "SCRAP") if mode == "aerospace" else (sl < 9000)
                    if is_scrap and not (sl < 9000 and sl > msl):
                        add_finding(r_meta["severity"], r_meta["id"], it_fn, int(idx) + 1, "shelf_life_days", f"SL={sl}, min={msl}", "硬报废物料须满足 shelf_life_days < 9000 且严格大于最低剩余效期", r_meta["remediation_hint"])
                except ValueError:
                    pass

    # Rule 7: RULE_UNIT_YUAN_VS_WAN_SANITY (航天模式：万元 vs 元 量纲自检)
    if "RULE_UNIT_YUAN_VS_WAN_SANITY" in rules_enabled and mode == "aerospace" and items_df is not None and bom_df is not None and fg_df is not None:
        r_meta = rules_enabled["RULE_UNIT_YUAN_VS_WAN_SANITY"]
        fg_fn = Path(objects_by_id[fg_oid]["relative_path"]).name
        # 按拓扑序估算直接材料成本（元）；容错下沉至边与逐行循环，防止单行坏值静默跳过其余行
        it_map = {str(r["item_id"]).strip(): r for _, r in items_df.iterrows()}
        ch_edges: dict[str, list[tuple[str, float]]] = {iid: [] for iid in it_map}

        def _safe_float(v: Any, default: float = 0.0) -> float:
            try:
                f = float(v)
                return default if np.isnan(f) else f
            except (TypeError, ValueError):
                return default

        for _, r in bom_df.iterrows():
            p, c = str(r["parent_item_id"]).strip(), str(r["child_item_id"]).strip()
            if p in ch_edges and c in it_map:
                qty_p = _safe_float(r["qty_per_parent"], 0.0)
                scrap_r = _safe_float(r.get("scrap_rate"), 0.0)
                yield_r = _safe_float(r.get("screening_yield"), 1.0) or 1.0
                ch_edges[p].append((c, qty_p * (1.0 + scrap_r) / yield_r))
        dm_memo: dict[str, float] = {}

        def calc_dm(nid: str, seen: set[str]) -> float:
            if nid in dm_memo:
                return dm_memo[nid]
            if nid in seen:
                return 0.0
            seen.add(nid)
            row_i = it_map[nid]
            if not ch_edges[nid]:
                val = _safe_float(row_i.get("purchase_price"), 0.0) + _safe_float(row_i.get("unit_screening_var_cost"), 0.0)
            else:
                val = _safe_float(row_i.get("external_var_cost"), 0.0) + sum(r_e * calc_dm(c_id, seen) for c_id, r_e in ch_edges[nid])
            dm_memo[nid] = val
            return val

        for idx, row in fg_df.iterrows():
            fid = str(row["item_id"]).strip()
            if fid not in it_map:
                continue
            try:
                est_dm_yuan = calc_dm(fid, set())
                price_wan = float(row["unit_selling_price"])
                gm_wan = float(row["unit_gross_margin"])
                if np.isnan(price_wan):
                    continue
            except (TypeError, ValueError):
                continue
            if price_wan * 10000.0 < est_dm_yuan * 0.99:
                add_finding(
                    r_meta["severity"], r_meta["id"], fg_fn, int(idx) + 1, "unit_selling_price",
                    f"{price_wan} 万元 ({price_wan*10000:,.0f} 元) < BOM直接成本 {est_dm_yuan:,.0f} 元",
                    "单套售价（万元）折算成元后低于估算直接材料成本，疑似【元】与【万元】量纲混填！",
                    r_meta["remediation_hint"],
                )
            if not np.isnan(gm_wan) and gm_wan > price_wan + 1e-6:
                add_finding(
                    r_meta["severity"], r_meta["id"], fg_fn, int(idx) + 1, "unit_gross_margin",
                    f"毛利={gm_wan}, 售价={price_wan}", "单套毛利大于单套售价，疑似量纲错填", r_meta["remediation_hint"]
                )

    # Rule 8: RULE_HORIZON_VS_LT_WAVE
    if "RULE_HORIZON_VS_LT_WAVE" in rules_enabled and mode == "aerospace" and items_df is not None and fg_df is not None:
        r_meta = rules_enabled["RULE_HORIZON_VS_LT_WAVE"]
        fg_fn = Path(objects_by_id[fg_oid]["relative_path"]).name
        nlt_map = {}
        for _, r in items_df.iterrows():
            try:
                nlt_map[str(r["item_id"]).strip()] = float(r["nominal_lt_days"])
            except Exception:
                pass
        for idx, row in fg_df.iterrows():
            fid = str(row["item_id"]).strip()
            try:
                hor = float(row["horizon_days"])
                wc = float(row["wave_cycle_days"])
                nlt = nlt_map.get(fid, 0.0)
                if hor < max(wc, nlt):
                    add_finding(r_meta["severity"], r_meta["id"], fg_fn, int(idx) + 1, "horizon_days", str(hor), f"前瞻视界 ({hor}天) 短于主波次周期 ({wc}天) 或提前期 ({nlt}天)", r_meta["remediation_hint"])
            except ValueError:
                pass

    # Rule 9: RULE_CORR_MATRIX_PSD
    if "RULE_CORR_MATRIX_PSD" in rules_enabled and mode == "aerospace":
        corr_oid = "aero.03c_demand_correlation"
        if corr_oid in tables_df and fg_df is not None and "demand_corr_group" in fg_df.columns:
            r_meta = rules_enabled["RULE_CORR_MATRIX_PSD"]
            corr_fn = Path(objects_by_id[corr_oid]["relative_path"]).name
            cdf = tables_df[corr_oid]
            grps = sorted({str(v).strip() for v in fg_df["demand_corr_group"] if str(v).strip()})
            if grps:
                gidx = {g: i for i, g in enumerate(grps)}
                mat = np.eye(len(grps), dtype=float)
                for _, row in cdf.iterrows():
                    ga, gb = str(row["corr_group_a"]).strip(), str(row["corr_group_b"]).strip()
                    if ga in gidx and gb in gidx:
                        try:
                            rho = float(row["correlation_rho"])
                            mat[gidx[ga], gidx[gb]] = rho
                            mat[gidx[gb], gidx[ga]] = rho
                        except ValueError:
                            pass
                np.fill_diagonal(mat, 1.0)
                eigvals, eigvecs = np.linalg.eigh(0.5 * (mat + mat.T))
                min_eig = float(np.min(eigvals))
                if min_eig < -1e-9:
                    proj = (eigvecs * np.maximum(eigvals, 1e-6)) @ eigvecs.T
                    d = np.sqrt(np.maximum(np.diag(proj), 1e-12))
                    proj = proj / np.outer(d, d)
                    max_diff = float(np.max(np.abs(mat - proj)))
                    add_finding(r_meta["severity"], r_meta["id"], corr_fn, None, "correlation_rho", f"min_eig={min_eig:.4f}", f"相关矩阵存在负特征值（非半正定），系统已自动投影修正（最大偏差 {max_diff:.4f}）", r_meta["remediation_hint"])

    # Rule 10: RULE_UNUSED_FIELD_POPULATED
    if "RULE_UNUSED_FIELD_POPULATED" in rules_enabled:
        r_meta = rules_enabled["RULE_UNUSED_FIELD_POPULATED"]
        benign_defaults = {"", "0", "0.0", "ANY", "NONE", "PEAK_OH"}
        for obj in target_objects:
            oid = obj["id"]
            if oid not in tables_df:
                continue
            df = tables_df[oid]
            fname = Path(obj["relative_path"]).name
            if obj["consumption_status"] == "reference_only":
                if len(df) > 0:
                    add_finding(r_meta["severity"], r_meta["id"], fname, None, "*", f"{len(df)} 行", f"参考留存表 {fname} 含 {len(df)} 行数据，当前优化代码未自动读取该表", r_meta["remediation_hint"])
                continue
            for fmeta in fields_by_obj.get(oid, []):
                if fmeta["implementation_role"] != "reserved_unused":
                    continue
                col = fmeta["field_name"]
                if col not in df.columns:
                    continue
                dflt = str(fmeta.get("default_value") or "").strip()
                non_dflt = [(int(i) + 1, str(v).strip()) for i, v in enumerate(df[col]) if str(v).strip() not in benign_defaults and str(v).strip() != dflt]
                if non_dflt:
                    first_row, first_val = non_dflt[0]
                    add_finding(r_meta["severity"], r_meta["id"], fname, first_row, col, first_val, f"字段 '{col}' 被填入非默认值（共 {len(non_dflt)} 行），但当前模型标记为预留未消费", r_meta["remediation_hint"])

    errs = [f for f in findings if f.severity == "ERROR"]
    warns = [f for f in findings if f.severity == "WARNING"]
    return DatasetAuditReport(
        data_dir=str(base),
        mode=mode,
        passed=(len(errs) == 0),
        error_count=len(errs),
        warning_count=len(warns),
        errors=errs,
        warnings=warns,
        checked_files=checked_files,
    )


def audit_contract_consistency(schema_dir: str | Path = DEFAULT_SCHEMA_DIR) -> ContractAuditReport:
    """四方契约一致性核对：字典 vs CSV 模板 vs src/schema.py dataclass vs 输出 CSV vs 代码引用。"""
    from src import schema as engine_schema
    from src.dict_models import now_iso_cn

    dictionary = DictionaryStore(schema_dir).load_dictionary()
    fields_by_obj: dict[str, list[dict[str, Any]]] = {}
    for f in dictionary["fields"]:
        fields_by_obj.setdefault(f["object_id"], []).append(f)

    checks: list[ContractCheckItem] = []

    # 1. 字典输入表 & 策略键 vs 实际 CSV 模板表头
    c1_diffs: list[str] = []
    for obj in dictionary["objects"]:
        if obj["object_kind"] not in ("input_csv", "policy_kv"):
            continue
        p = REPO_ROOT / obj["relative_path"]
        if not p.exists():
            c1_diffs.append(f"缺少模板文件: {obj['relative_path']}")
            continue
        df = pd.read_csv(p, nrows=100, dtype=str, keep_default_na=False)
        csv_cols = list(df.columns)
        dict_cols = [f["field_name"] for f in fields_by_obj.get(obj["id"], []) if f["status"] == "active"]
        miss_in_dict = [c for c in csv_cols if c not in dict_cols]
        extra_in_dict = [c for c in dict_cols if c not in csv_cols]
        if miss_in_dict:
            c1_diffs.append(f"{obj['id']}: CSV多出未登记列 {miss_in_dict}")
        if extra_in_dict:
            c1_diffs.append(f"{obj['id']}: 字典多出列 {extra_in_dict}")
        if obj["object_kind"] == "policy_kv" and "param_key" in df.columns:
            csv_keys = [str(k).strip() for k in df["param_key"].tolist() if str(k).strip()]
            dict_keys = [pp["param_key"] for pp in dictionary["policy_params"] if pp["object_id"] == obj["id"] and pp["status"] == "active"]
            m_k = [k for k in csv_keys if k not in dict_keys]
            e_k = [k for k in dict_keys if k not in csv_keys]
            if m_k:
                c1_diffs.append(f"{obj['id']}: CSV策略表多出未登记 param_key {m_k}")
            if e_k:
                c1_diffs.append(f"{obj['id']}: 字典多出策略 param_key {e_k}")
    checks.append(ContractCheckItem(
        check_name="1. 字典输入表列与策略键 vs 实际 CSV 模板",
        passed=len(c1_diffs) == 0,
        summary="全部输入 CSV 表头及策略键与字典完全一致" if not c1_diffs else f"发现 {len(c1_diffs)} 处差异",
        discrepancies=c1_diffs,
    ))

    # 2. 字典绑定字段 vs src/schema.py dataclass 字段
    c2_diffs: list[str] = []
    dc_map = {
        "src.schema.ItemSpec": {f.name for f in dataclasses.fields(engine_schema.ItemSpec)},
        "src.schema.BomEdge": {f.name for f in dataclasses.fields(engine_schema.BomEdge)},
        "src.schema.FgPlanSpec": {f.name for f in dataclasses.fields(engine_schema.FgPlanSpec)},
        "src.schema.MissionSpec": {f.name for f in dataclasses.fields(engine_schema.MissionSpec)},
        "src.schema.LeadTimeParams": {f.name for f in dataclasses.fields(engine_schema.LeadTimeParams)},
        "src.schema.WarehouseZoneSpec": {f.name for f in dataclasses.fields(engine_schema.WarehouseZoneSpec)},
        "src.schema.DrumResourceSpec": {f.name for f in dataclasses.fields(engine_schema.DrumResourceSpec)},
    }
    # 通用表加载器列名 -> 统一 dataclass 属性映射表
    gen_adapter_map = {
        "setup_mgmt_cost": "setup_mgmt_cost_yr",
        "avg_daily_demand": "planned_horizon_qty",
        "std_daily_demand": "wave_error_std_qty",
        "lt_p50_days": "mfg_or_sup_lt_p50",
        "lt_p90_days": "mfg_or_sup_lt_p90",
        "overflow_cost_per_unit": "overflow_annual_cost_per_unit",
    }
    for obj in dictionary["objects"]:
        cb = obj.get("code_binding")
        if not cb or cb not in dc_map:
            continue
        dc_fields = dc_map[cb]
        for fm in fields_by_obj.get(obj["id"], []):
            if fm["status"] != "active":
                continue
            fn = fm["field_name"]
            mapped = gen_adapter_map.get(fn, fn)
            if obj["template_scope"] == "aerospace":
                if mapped not in dc_fields:
                    c2_diffs.append(f"{obj['id']}.{fn} 未在绑定结构体 {cb} 中找到对应属性")
            else:
                if fm["implementation_role"] != "reserved_unused" and mapped not in dc_fields:
                    c2_diffs.append(f"{obj['id']}.{fn} 未在 {cb} 或已知适配器映射中找到对应属性")
    checks.append(ContractCheckItem(
        check_name="2. 字典绑定字段 vs src/schema.py 数据结构定义",
        passed=len(c2_diffs) == 0,
        summary="字典绑定字段与 src/schema.py Dataclass 属性 100% 对齐" if not c2_diffs else f"发现 {len(c2_diffs)} 处差异",
        discrepancies=c2_diffs,
    ))

    # 3. 字典输出表列 vs output/aerospace_eval/*.csv
    c3_diffs: list[str] = []
    for obj in dictionary["objects"]:
        if obj["object_kind"] != "output_csv":
            continue
        p = REPO_ROOT / obj["relative_path"]
        if not p.exists():
            c3_diffs.append(f"缺少输出账单文件: {obj['relative_path']}（请先运行 demo_aerospace）")
            continue
        csv_cols = list(pd.read_csv(p, nrows=1, dtype=str).columns)
        dict_cols = [f["field_name"] for f in fields_by_obj.get(obj["id"], []) if f["status"] == "active"]
        m_c = [c for c in csv_cols if c not in dict_cols]
        e_c = [c for c in dict_cols if c not in csv_cols]
        if m_c:
            c3_diffs.append(f"{obj['id']}: 输出CSV多出未登记列 {m_c}")
        if e_c:
            c3_diffs.append(f"{obj['id']}: 字典多出输出列 {e_c}")
    checks.append(ContractCheckItem(
        check_name="3. 字典输出表列 vs output/aerospace_eval/*.csv",
        passed=len(c3_diffs) == 0,
        summary="全部 8 张输出账单列名与字典 100% 对齐" if not c3_diffs else f"发现 {len(c3_diffs)} 处差异",
        discrepancies=c3_diffs,
    ))

    # 4. 字典标注“参与计算”与代码实际引用真实性核对
    c4_diffs: list[str] = []
    src_texts = {f"src/{p.name}": p.read_text(encoding="utf-8") for p in (REPO_ROOT / "src").glob("*.py")}
    calc_files = ["src/preprocess.py", "src/queue_scenarios.py", "src/milp_solver.py", "src/validator_des.py"]
    calc_roles = {"solver_constraint", "preprocess_derived", "des_param"}

    # 检查 reference_only 表（如 04b_leadtime_history_log）不得虚标为参与计算，且计算模块未直接加载该文件
    ref_only_oids = set()
    for obj in dictionary["objects"]:
        if obj["consumption_status"] == "reference_only":
            ref_only_oids.add(obj["id"])
            csv_fname = Path(obj["relative_path"]).name
            for cf in calc_files:
                if csv_fname in src_texts[cf]:
                    c4_diffs.append(f"{obj['id']}: 标注为 reference_only 却在 {cf} 中被加载")
            for fm in fields_by_obj.get(obj["id"], []):
                if fm["implementation_role"] in calc_roles:
                    c4_diffs.append(f"{fm['id']}: 所属表为 reference_only 却标为 {fm['implementation_role']}")

    for fm in dictionary["fields"]:
        if fm["status"] != "active":
            continue
        oid = fm["object_id"]
        if oid.startswith("out.") or oid.startswith("derived."):
            continue
        fn = fm["field_name"]
        mapped = gen_adapter_map.get(fn, fn)
        role = fm["implementation_role"]
        cby = fm.get("consumed_by", [])

        if role in calc_roles and not cby:
            c4_diffs.append(f"{fm['id']}: 标注为 {role} 但 consumed_by 为空")
        for mod in cby:
            if mod not in src_texts:
                c4_diffs.append(f"{fm['id']}: consumed_by 引用了不存在的模块 {mod}")
            else:
                if fn not in src_texts[mod] and mapped not in src_texts[mod] and not oid.endswith("07_global_policy_and_stress") and not oid.endswith("07_global_policy_params"):
                    c4_diffs.append(f"{fm['id']}: 声明被 {mod} 消费，但源码中未检测到 '{mapped}' 引用")
        if role == "reserved_unused" and oid not in ref_only_oids:
            for cf in calc_files:
                if re.search(rf"\b{re.escape(mapped)}\b", src_texts[cf]):
                    c4_diffs.append(f"{fm['id']}: 标注为 reserved_unused 却在 {cf} 中被引用")

    for pp in dictionary["policy_params"]:
        if pp["status"] != "active":
            continue
        pk = pp["param_key"]
        role = pp["implementation_role"]
        cby = pp.get("consumed_by", [])
        if role in calc_roles and not cby:
            c4_diffs.append(f"{pp['id']}: 策略参数标注为 {role} 但 consumed_by 为空")
        for mod in cby:
            if mod not in src_texts:
                c4_diffs.append(f"{pp['id']}: consumed_by 引用了不存在模块 {mod}")
            elif pk not in src_texts[mod] and mod != "src/schema.py":
                # 兼容旧键映射：default_lambda_cost / confidence_level_alpha -> schema.py 中映射
                if pk not in ("default_lambda_cost", "confidence_level_alpha"):
                    c4_diffs.append(f"{pp['id']}: 声明被 {mod} 消费，但源码未出现 '{pk}'")
        if role == "reserved_unused":
            for cf in calc_files:
                if re.search(rf"\b{re.escape(pk)}\b", src_texts[cf]):
                    c4_diffs.append(f"{pp['id']}: 策略参数标注为 reserved_unused 却在 {cf} 中被引用")

    checks.append(ContractCheckItem(
        check_name="4. 字典消费角色标注与源码实际引用真实性",
        passed=len(c4_diffs) == 0,
        summary="全部字段与策略参数消费角色与源码实测一致，无虚标" if not c4_diffs else f"发现 {len(c4_diffs)} 处消费不一致",
        discrepancies=c4_diffs,
    ))

    return ContractAuditReport(
        passed=all(c.passed for c in checks),
        checks=checks,
        checked_at=now_iso_cn(),
    )
