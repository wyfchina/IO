"""权威数据字典读写、原子持久化、属性级 Diff 计算、版本递增与安全批量导入引擎。"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Optional

from src.dict_models import (
    VALID_CHANGE_TYPES,
    VALID_CONSUMPTION,
    VALID_OBJECT_KINDS,
    VALID_SCOPES,
    VALID_STATUSES,
    DictConflictError,
    DictNotFoundError,
    DictValidationError,
    NoOpChangeError,
    bump_semver,
    compute_dict_diff,
    diff_impacts_code,
    now_iso_cn,
    validate_field_payload,
    validate_policy_payload,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMA_DIR = REPO_ROOT / "schema"


class DictionaryStore:
    """管理 `schema/dictionary.json` 与只追加 `schema/changelog.jsonl` 的权威存储层。"""

    def __init__(self, schema_dir: str | Path = DEFAULT_SCHEMA_DIR):
        self.schema_dir = Path(schema_dir)
        self.dict_path = self.schema_dir / "dictionary.json"
        self.changelog_path = self.schema_dir / "changelog.jsonl"

    def ensure_initialized(self) -> None:
        if not self.dict_path.exists():
            raise FileNotFoundError(
                f"未找到权威数据字典 {self.dict_path}，请先执行 `python -m src.dict_cli seed` 初始化。"
            )

    def load_dictionary(self) -> dict[str, Any]:
        self.ensure_initialized()
        return json.loads(self.dict_path.read_text(encoding="utf-8"))

    def save_dictionary_atomic(self, data: dict[str, Any]) -> None:
        """同目录写临时文件 -> flush + fsync -> os.replace 原子落盘。"""
        self.schema_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".dict_", suffix=".tmp", dir=str(self.schema_dir))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.dict_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def append_changelog(self, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        self.schema_dir.mkdir(parents=True, exist_ok=True)
        with open(self.changelog_path, "a", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def read_changelog(
        self,
        entity_id: Optional[str] = None,
        actor: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        impacts_code: Optional[bool] = None,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        if not self.changelog_path.exists():
            return []
        events: list[dict[str, Any]] = []
        with open(self.changelog_path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                ev = json.loads(s)
                if entity_id and ev.get("entity_id") != entity_id:
                    continue
                if actor and actor.lower() not in str(ev.get("actor", "")).lower():
                    continue
                ts_date = str(ev.get("timestamp", ""))[:10]
                if since and ts_date < since:
                    continue
                if until and ts_date > until:
                    continue
                if impacts_code is not None and bool(ev.get("impacts_code")) != impacts_code:
                    continue
                events.append(ev)
        events.reverse()  # 按时间倒序返回
        if limit is not None and limit > 0:
            return events[:limit]
        return events

    def _validate_actor_and_reason(self, actor: str, change_reason: str, require_min_len: bool = True) -> tuple[str, str]:
        act = str(actor or "").strip()
        if not act:
            raise DictValidationError("操作人姓名 (actor) 不能为空")
        rsn = str(change_reason or "").strip()
        if require_min_len and len(rsn) < 4:
            raise DictValidationError("变更原因 (change_reason) 必填，且去除空白后不得少于 4 个字符")
        if not require_min_len and not rsn:
            raise DictValidationError("操作原因 (change_reason) 不能为空")
        return act, rsn

    def _new_event_id(self, ts_iso: str) -> str:
        compact = ts_iso[:19].replace("-", "").replace(":", "").replace("T", "_")
        return f"evt_{compact}_{uuid.uuid4().hex[:6]}"

    def _new_batch_id(self, prefix: str, ts_iso: str) -> str:
        compact = ts_iso[:19].replace("-", "").replace(":", "").replace("T", "_")
        return f"batch_{prefix}_{compact}_{uuid.uuid4().hex[:4]}"

    def _summary_stats(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = data.get("fields", [])
        active_fields = [f for f in fields if f.get("status") == "active"]
        calc_roles = {"solver_constraint", "preprocess_derived", "des_param"}
        calc_fields = [f for f in active_fields if f.get("implementation_role") in calc_roles]
        return {
            "objects_count": len(data.get("objects", [])),
            "fields_total": len(fields),
            "fields_active": len(active_fields),
            "fields_in_calc": len(calc_fields),
            "policy_params_count": len(data.get("policy_params", [])),
            "cross_rules_count": len(data.get("cross_rules", [])),
        }

    def get_dictionary_with_summary(self) -> dict[str, Any]:
        data = self.load_dictionary()
        return {"dictionary": data, "summary": self._summary_stats(data)}

    # --- 字段 CRUD ---
    def create_field(
        self,
        payload: dict[str, Any],
        actor: str,
        change_reason: str,
        change_type: str = "minor",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        if change_type not in VALID_CHANGE_TYPES:
            raise DictValidationError(f"非法变更类型: {change_type}")
        data = self.load_dictionary()
        unit_codes = {u["code"] for u in data["units"]}
        enum_ids = {e["id"] for e in data["enums"]}
        object_ids = {o["id"] for o in data["objects"]}

        rec_in = dict(payload)
        if not rec_in.get("id") and rec_in.get("object_id") and rec_in.get("field_name"):
            rec_in["id"] = f"{rec_in['object_id']}.{rec_in['field_name']}"
        ts = now_iso_cn()
        rec_in.setdefault("version", "1.0.0")
        rec_in.setdefault("effective_from", ts[:10])
        rec_in["updated_at"] = ts

        cleaned = validate_field_payload(rec_in, unit_codes, enum_ids, object_ids)
        for existing in data["fields"]:
            if existing["id"] == cleaned["id"]:
                raise DictConflictError(f"字段 id='{cleaned['id']}' 已存在")
            if existing["object_id"] == cleaned["object_id"] and existing["field_name"] == cleaned["field_name"]:
                raise DictConflictError(f"对象 {cleaned['object_id']} 下已存在列名 '{cleaned['field_name']}'")

        data["fields"].append(cleaned)
        data["updated_at"] = ts
        data["dictionary_version"] = bump_semver(data.get("dictionary_version", "1.0.0"), change_type)
        self.save_dictionary_atomic(data)

        event = {
            "event_id": self._new_event_id(ts),
            "batch_id": self._new_batch_id("single", ts),
            "timestamp": ts,
            "actor": act,
            "change_reason": rsn,
            "change_type": change_type,
            "action": "create",
            "entity_type": "field",
            "entity_id": cleaned["id"],
            "entity_label": f"{cleaned['object_id']}.{cleaned['field_name']}（{cleaned['display_name_cn']}）",
            "version_before": None,
            "version_after": cleaned["version"],
            "impacts_code": True,
            "diff": {k: {"before": None, "after": v} for k, v in cleaned.items() if k not in ("updated_at",)},
        }
        self.append_changelog([event])
        return cleaned, event

    def _apply_field_update(
        self,
        field_id: str,
        updates: dict[str, Any],
        actor: str,
        change_reason: str,
        change_type: Optional[str] = None,
        action: str = "update",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        data = self.load_dictionary()
        unit_codes = {u["code"] for u in data["units"]}
        enum_ids = {e["id"] for e in data["enums"]}
        object_ids = {o["id"] for o in data["objects"]}

        target_idx: Optional[int] = None
        for idx, f in enumerate(data["fields"]):
            if f["id"] == field_id:
                target_idx = idx
                break
        if target_idx is None:
            raise DictNotFoundError(f"未找到字段 id='{field_id}'")

        before = dict(data["fields"][target_idx])
        merged = dict(before)
        for k, v in updates.items():
            if k in ("id",):
                if v != field_id:
                    raise DictValidationError("稳定性约束：不允许修改字段主键 id")
                continue
            merged[k] = v

        # P1-1 联动修正：若更新了 required 但未显式传入 nullable，自动对齐可空标记，防止体检漏报
        if "required" in updates and "nullable" not in updates:
            merged["nullable"] = not bool(updates["required"])

        # 若同时从其他表移入或改名，检查重名
        cleaned = validate_field_payload(merged, unit_codes, enum_ids, object_ids)
        for idx, f in enumerate(data["fields"]):
            if idx != target_idx and f["object_id"] == cleaned["object_id"] and f["field_name"] == cleaned["field_name"]:
                raise DictConflictError(f"对象 {cleaned['object_id']} 下已存在同名列 '{cleaned['field_name']}'")

        diff = compute_dict_diff(before, cleaned)
        if not diff:
            raise NoOpChangeError("未检测到实质属性变化，无需保存或记录变更履历")

        # P2-2：调整所属表 object_id 且为常规修改时记为 move
        event_action = "move" if (action == "update" and "object_id" in diff) else action

        impacts = diff_impacts_code(diff)
        if change_type is None:
            c_type = "major" if impacts else "patch"
        else:
            if change_type not in VALID_CHANGE_TYPES:
                raise DictValidationError(f"非法变更类型: {change_type}")
            c_type = change_type

        ts = now_iso_cn()
        ver_before = before.get("version", "1.0.0")
        ver_after = bump_semver(ver_before, c_type)
        cleaned["version"] = ver_after
        cleaned["updated_at"] = ts

        data["fields"][target_idx] = cleaned
        data["updated_at"] = ts
        data["dictionary_version"] = bump_semver(data.get("dictionary_version", "1.0.0"), "minor" if c_type == "major" else "patch")
        self.save_dictionary_atomic(data)

        event = {
            "event_id": self._new_event_id(ts),
            "batch_id": self._new_batch_id("single", ts),
            "timestamp": ts,
            "actor": act,
            "change_reason": rsn,
            "change_type": c_type,
            "action": event_action,
            "entity_type": "field",
            "entity_id": field_id,
            "entity_label": f"{cleaned['object_id']}.{cleaned['field_name']}（{cleaned['display_name_cn']}）",
            "version_before": ver_before,
            "version_after": ver_after,
            "impacts_code": impacts,
            "diff": diff,
        }
        self.append_changelog([event])
        return cleaned, event

    def update_field(
        self,
        field_id: str,
        updates: dict[str, Any],
        actor: str,
        change_reason: str,
        change_type: Optional[str] = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        return self._apply_field_update(
            field_id,
            updates=updates,
            actor=actor,
            change_reason=change_reason,
            change_type=change_type,
            action="update",
        )

    def change_field_status(
        self,
        field_id: str,
        new_status: str,
        actor: str,
        change_reason: str,
        superseded_by: Optional[str] = None,
        change_type: Optional[str] = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if new_status not in VALID_STATUSES:
            raise DictValidationError(f"非法状态 '{new_status}'")
        updates: dict[str, Any] = {"status": new_status}
        if superseded_by is not None:
            updates["superseded_by"] = superseded_by
        if new_status == "superseded" and not (superseded_by and str(superseded_by).strip()):
            raise DictValidationError("标记为 superseded（已替代）时，必须指定替代字段 id (superseded_by)")
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        # P1-4：直接传入 action="status_change" 一次性只追加写入 changelog.jsonl，严禁回读覆盖历史日志
        return self._apply_field_update(
            field_id,
            updates=updates,
            actor=act,
            change_reason=rsn,
            change_type=change_type or "major",
            action="status_change",
        )

    # --- 对象 CRUD ---
    def create_object(self, payload: dict[str, Any], actor: str, change_reason: str) -> tuple[dict[str, Any], dict[str, Any]]:
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        data = self.load_dictionary()
        domain_ids = {d["id"] for d in data["domains"]}

        oid = str(payload.get("id", "")).strip()
        if not oid:
            raise DictValidationError("对象 id 不能为空")
        if any(o["id"] == oid for o in data["objects"]):
            raise DictConflictError(f"对象 id='{oid}' 已存在")
        if payload.get("domain_id") not in domain_ids:
            raise DictValidationError(f"所属业务域 domain_id='{payload.get('domain_id')}' 不存在")
        if payload.get("object_kind") not in VALID_OBJECT_KINDS:
            raise DictValidationError(f"非法对象类型 object_kind='{payload.get('object_kind')}'")
        if payload.get("template_scope") not in VALID_SCOPES:
            raise DictValidationError(f"非法模板范围 template_scope='{payload.get('template_scope')}'")
        cs = str(payload.get("consumption_status", "active"))
        if cs not in VALID_CONSUMPTION:
            raise DictValidationError(f"非法消费状态 consumption_status='{cs}'")

        obj = {
            "id": oid,
            "domain_id": str(payload["domain_id"]),
            "name": str(payload.get("name") or oid),
            "display_name_cn": str(payload.get("display_name_cn") or oid),
            "object_kind": str(payload["object_kind"]),
            "template_scope": str(payload["template_scope"]),
            "relative_path": str(payload.get("relative_path") or ""),
            "owner_dept": str(payload.get("owner_dept") or "待指定"),
            "primary_key": list(payload.get("primary_key") or []),
            "code_binding": payload.get("code_binding"),
            "consumption_status": cs,
            "description": str(payload.get("description") or ""),
        }
        ts = now_iso_cn()
        data["objects"].append(obj)
        data["updated_at"] = ts
        data["dictionary_version"] = bump_semver(data.get("dictionary_version", "1.0.0"), "minor")
        self.save_dictionary_atomic(data)

        event = {
            "event_id": self._new_event_id(ts),
            "batch_id": self._new_batch_id("single", ts),
            "timestamp": ts,
            "actor": act,
            "change_reason": rsn,
            "change_type": "minor",
            "action": "create",
            "entity_type": "object",
            "entity_id": oid,
            "entity_label": f"{obj['name']}（{obj['display_name_cn']}）",
            "version_before": None,
            "version_after": "1.0.0",
            "impacts_code": True,
            "diff": {k: {"before": None, "after": v} for k, v in obj.items()},
        }
        self.append_changelog([event])
        return obj, event

    def update_object(self, object_id: str, updates: dict[str, Any], actor: str, change_reason: str) -> tuple[dict[str, Any], dict[str, Any]]:
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        data = self.load_dictionary()
        target_idx = next((i for i, o in enumerate(data["objects"]) if o["id"] == object_id), None)
        if target_idx is None:
            raise DictNotFoundError(f"未找到对象 id='{object_id}'")
        before = dict(data["objects"][target_idx])
        after = dict(before)
        for k, v in updates.items():
            if k != "id":
                after[k] = v
        diff = compute_dict_diff(before, after, ignore_keys=set())
        if not diff:
            raise NoOpChangeError("对象未发生实质变化")
        ts = now_iso_cn()
        data["objects"][target_idx] = after
        data["updated_at"] = ts
        data["dictionary_version"] = bump_semver(data.get("dictionary_version", "1.0.0"), "patch")
        self.save_dictionary_atomic(data)
        event = {
            "event_id": self._new_event_id(ts),
            "batch_id": self._new_batch_id("single", ts),
            "timestamp": ts,
            "actor": act,
            "change_reason": rsn,
            "change_type": "patch",
            "action": "update",
            "entity_type": "object",
            "entity_id": object_id,
            "entity_label": f"{after['name']}（{after['display_name_cn']}）",
            "version_before": None,
            "version_after": None,
            "impacts_code": bool(set(diff.keys()) & {"name", "primary_key", "consumption_status", "object_kind"}),
            "diff": diff,
        }
        self.append_changelog([event])
        return after, event

    # --- 策略参数更新 ---
    def update_policy_param(
        self,
        param_id: str,
        updates: dict[str, Any],
        actor: str,
        change_reason: str,
        change_type: Optional[str] = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        data = self.load_dictionary()
        unit_codes = {u["code"] for u in data["units"]}
        enum_ids = {e["id"] for e in data["enums"]}
        object_ids = {o["id"] for o in data["objects"]}

        target_idx = next((i for i, p in enumerate(data["policy_params"]) if p["id"] == param_id), None)
        if target_idx is None:
            raise DictNotFoundError(f"未找到策略参数 id='{param_id}'")

        before = dict(data["policy_params"][target_idx])
        merged = dict(before)
        for k, v in updates.items():
            if k != "id":
                merged[k] = v

        cleaned = validate_policy_payload(merged, unit_codes, enum_ids, object_ids)
        diff = compute_dict_diff(before, cleaned)
        if not diff:
            raise NoOpChangeError("策略参数未发生实质修改")

        impacts = diff_impacts_code(diff) or ("default_value" in diff)
        c_type = change_type or ("major" if diff_impacts_code(diff) else "patch")
        ts = now_iso_cn()
        ver_before = before.get("version", "1.0.0")
        ver_after = bump_semver(ver_before, c_type)
        cleaned["version"] = ver_after
        cleaned["updated_at"] = ts

        data["policy_params"][target_idx] = cleaned
        data["updated_at"] = ts
        data["dictionary_version"] = bump_semver(data.get("dictionary_version", "1.0.0"), "patch")
        self.save_dictionary_atomic(data)

        event = {
            "event_id": self._new_event_id(ts),
            "batch_id": self._new_batch_id("single", ts),
            "timestamp": ts,
            "actor": act,
            "change_reason": rsn,
            "change_type": c_type,
            "action": "update",
            "entity_type": "policy_param",
            "entity_id": param_id,
            "entity_label": f"{cleaned['param_key']}（{cleaned['display_name_cn']}）",
            "version_before": ver_before,
            "version_after": ver_after,
            "impacts_code": impacts,
            "diff": diff,
        }
        self.append_changelog([event])
        return cleaned, event

    # --- 安全批量导入预览与提交（严禁跨行借用缺省列）---
    def _parse_import_records(self, content: str, fmt: str) -> tuple[list[dict[str, Any]], bool]:
        fmt_l = fmt.lower().strip()
        if fmt_l == "json":
            try:
                obj = json.loads(content)
            except Exception as exc:
                raise DictValidationError(f"JSON 导入解析失败: {exc}") from exc
            if isinstance(obj, dict) and "fields" in obj:
                recs = obj["fields"]
            elif isinstance(obj, list):
                recs = obj
            else:
                raise DictValidationError("JSON 导入格式必须为字段对象数组，或包含 'fields' 键的对象")
            if not all(isinstance(r, dict) for r in recs):
                raise DictValidationError("JSON 导入数组的每个元素必须是对象")
            return recs, False

        if fmt_l == "csv":
            reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
            if not reader.fieldnames:
                raise DictValidationError("CSV 导入内容为空或缺少表头")
            rows: list[dict[str, Any]] = []
            for r in reader:
                parsed: dict[str, Any] = {}
                for k, v in r.items():
                    if k is None:
                        continue
                    key = k.strip()
                    val = v.strip() if isinstance(v, str) else v
                    parsed[key] = "" if val is None else val
                rows.append(parsed)
            return rows, True

        raise DictValidationError(f"不支持的导入格式: {fmt}")

    def _coerce_csv_import_row(self, raw_rec: dict[str, Any]) -> dict[str, Any]:
        """将 CSV 原始文本行逐字段转为目标类型，任何解析失败均抛出 DictValidationError。"""
        out: dict[str, Any] = {}
        for key, raw_val in raw_rec.items():
            if not isinstance(raw_val, str):
                out[key] = raw_val
                continue
            val = raw_val.strip()
            if key in ("required", "nullable"):
                if val == "":
                    continue
                low = val.lower()
                if low in ("1", "true", "yes", "是"):
                    out[key] = True
                elif low in ("0", "false", "no", "否"):
                    out[key] = False
                else:
                    raise DictValidationError(f"布尔列 {key} 取值 '{val}' 无效，请填写 true/false 或 1/0")
            elif key in ("min_value", "max_value"):
                if val == "":
                    out[key] = None
                else:
                    try:
                        num = float(val)
                    except ValueError as exc:
                        raise DictValidationError(f"数值列 {key} 无法解析为浮点数: '{val}'") from exc
                    if not math.isfinite(num):
                        raise DictValidationError(f"数值列 {key} 不能为 NaN/Inf: '{val}'")
                    out[key] = num
            elif key in ("consumed_by", "upstream_field_ids", "deprecated_aliases"):
                out[key] = [x.strip() for x in val.replace(";", ",").split(",") if x.strip()] if val else []
            elif key == "foreign_key":
                if val == "":
                    out[key] = None
                else:
                    try:
                        fk_obj = json.loads(val)
                    except Exception as exc:
                        raise DictValidationError(f"外键列 foreign_key JSON 解析失败: '{val}' ({exc})") from exc
                    if not isinstance(fk_obj, dict):
                        raise DictValidationError("外键列 foreign_key 必须为 JSON 对象 {object_id, field_name}")
                    out[key] = fk_obj
            else:
                out[key] = val
        return out

    def preview_import(self, content: str, fmt: str = "json") -> dict[str, Any]:
        """只读预览批量导入校验结果与属性级 Diff（不写盘）。"""
        data = self.load_dictionary()
        unit_codes = {u["code"] for u in data["units"]}
        enum_ids = {e["id"] for e in data["enums"]}
        object_ids = {o["id"] for o in data["objects"]}
        existing_by_id = {f["id"]: f for f in data["fields"]}
        existing_by_key = {(f["object_id"], f["field_name"]): f for f in data["fields"]}

        records, from_csv = self._parse_import_records(content, fmt)
        creates: list[dict[str, Any]] = []
        updates: list[dict[str, Any]] = []
        unchanged: list[str] = []
        errors: list[dict[str, Any]] = []
        seen_batch_ids: dict[str, int] = {}
        seen_batch_keys: dict[tuple[str, str], int] = {}

        for row_idx, raw_rec in enumerate(records, start=1):
            hint_id = str(raw_rec.get("id") or "").strip()
            if not hint_id and raw_rec.get("object_id") and raw_rec.get("field_name"):
                hint_id = f"{str(raw_rec.get('object_id')).strip()}.{str(raw_rec.get('field_name')).strip()}"

            try:
                rec = self._coerce_csv_import_row(raw_rec) if from_csv else dict(raw_rec)
                fid = str(rec.get("id") or "").strip()
                oid = str(rec.get("object_id") or "").strip()
                fname = str(rec.get("field_name") or "").strip()
                if not fid and oid and fname:
                    fid = f"{oid}.{fname}"
                    rec["id"] = fid
                hint_id = fid or hint_id

                # P1-5：批内主键与 (object_id, field_name) 去重校验
                if fid and fid in seen_batch_ids:
                    raise DictValidationError(f"同批次导入内部字段 id 重复：'{fid}' 已在第 {seen_batch_ids[fid]} 行出现")
                if oid and fname and (oid, fname) in seen_batch_keys:
                    raise DictValidationError(f"同批次导入内部列名重复：({oid}, {fname}) 已在第 {seen_batch_keys[(oid, fname)]} 行出现")

                existing = existing_by_id.get(fid) or existing_by_key.get((oid, fname))
                if existing is None:
                    # 新增字段：必须独立满足全部必填属性，绝不向首行或同批其他行补齐缺省值
                    rec.setdefault("version", "1.0.0")
                    rec.setdefault("status", "active")
                    rec.setdefault("implementation_role", "report_audit")
                    cleaned = validate_field_payload(rec, unit_codes, enum_ids, object_ids)
                    seen_batch_ids[cleaned["id"]] = row_idx
                    seen_batch_keys[(cleaned["object_id"], cleaned["field_name"])] = row_idx
                    creates.append({"record": cleaned, "diff": {k: {"before": None, "after": v} for k, v in cleaned.items()}, "impacts_code": True})
                else:
                    merged = dict(existing)
                    for k, v in rec.items():
                        if k == "id":
                            continue
                        # 对导入列中显式出现的键（哪怕为空串，将触发 validate 校验）覆盖原值
                        merged[k] = v
                    if "required" in rec and "nullable" not in rec:
                        merged["nullable"] = not bool(rec["required"])
                    cleaned = validate_field_payload(merged, unit_codes, enum_ids, object_ids)
                    seen_batch_ids[cleaned["id"]] = row_idx
                    seen_batch_keys[(cleaned["object_id"], cleaned["field_name"])] = row_idx
                    diff = compute_dict_diff(existing, cleaned)
                    if not diff:
                        unchanged.append(existing["id"])
                    else:
                        updates.append(
                            {
                                "id": existing["id"],
                                "before": existing,
                                "after": cleaned,
                                "diff": diff,
                                "impacts_code": diff_impacts_code(diff),
                            }
                        )
            except DictValidationError as exc:
                errors.append({"row": row_idx, "id": hint_id or f"row_{row_idx}", "error": str(exc)})

        return {
            "can_commit": len(errors) == 0 and (len(creates) > 0 or len(updates) > 0),
            "total_rows": len(records),
            "create_count": len(creates),
            "update_count": len(updates),
            "unchanged_count": len(unchanged),
            "error_count": len(errors),
            "creates": creates,
            "updates": updates,
            "unchanged_ids": unchanged,
            "errors": errors,
        }

    def commit_import(self, content: str, fmt: str, actor: str, change_reason: str) -> dict[str, Any]:
        """校验通过后原子提交批量导入，并以同一 batch_id 写入变更履历。"""
        act, rsn = self._validate_actor_and_reason(actor, change_reason, require_min_len=True)
        prev = self.preview_import(content, fmt=fmt)
        if prev["error_count"] > 0:
            raise DictValidationError(f"导入包含 {prev['error_count']} 条校验错误，已阻止落盘: {prev['errors'][0]['error']}")
        if prev["create_count"] == 0 and prev["update_count"] == 0:
            raise NoOpChangeError("导入文件未包含任何新增或变更字段")

        data = self.load_dictionary()
        ts = now_iso_cn()
        batch_id = self._new_batch_id("import", ts)
        events: list[dict[str, Any]] = []

        field_map = {f["id"]: idx for idx, f in enumerate(data["fields"])}
        for item in prev["creates"]:
            rec = dict(item["record"])
            rec["updated_at"] = ts
            data["fields"].append(rec)
            events.append(
                {
                    "event_id": self._new_event_id(ts),
                    "batch_id": batch_id,
                    "timestamp": ts,
                    "actor": act,
                    "change_reason": rsn,
                    "change_type": "minor",
                    "action": "create",
                    "entity_type": "field",
                    "entity_id": rec["id"],
                    "entity_label": f"{rec['object_id']}.{rec['field_name']}（{rec['display_name_cn']}）",
                    "version_before": None,
                    "version_after": rec["version"],
                    "impacts_code": True,
                    "diff": item["diff"],
                }
            )

        for item in prev["updates"]:
            fid = item["id"]
            idx = field_map[fid]
            before = item["before"]
            after = dict(item["after"])
            impacts = bool(item["impacts_code"])
            c_type = "major" if impacts else "patch"
            ver_before = before.get("version", "1.0.0")
            ver_after = bump_semver(ver_before, c_type)
            after["version"] = ver_after
            after["updated_at"] = ts
            data["fields"][idx] = after
            events.append(
                {
                    "event_id": self._new_event_id(ts),
                    "batch_id": batch_id,
                    "timestamp": ts,
                    "actor": act,
                    "change_reason": rsn,
                    "change_type": c_type,
                    "action": "update",
                    "entity_type": "field",
                    "entity_id": fid,
                    "entity_label": f"{after['object_id']}.{after['field_name']}（{after['display_name_cn']}）",
                    "version_before": ver_before,
                    "version_after": ver_after,
                    "impacts_code": impacts,
                    "diff": item["diff"],
                }
            )

        data["updated_at"] = ts
        data["dictionary_version"] = bump_semver(data.get("dictionary_version", "1.0.0"), "minor")
        self.save_dictionary_atomic(data)
        self.append_changelog(events)
        return {
            "batch_id": batch_id,
            "created": prev["create_count"],
            "updated": prev["update_count"],
            "events": events,
        }
