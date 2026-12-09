"""DDMRP 数据字典管理平台自动化测试套件（覆盖 Spec 8.2 全部 12 条强制验收标准）。"""

from __future__ import annotations

import csv
import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.dict_audit import audit_contract_consistency, audit_dataset_directory
from src.dict_export import export_change_report, export_excel_template, export_offline_html
from src.dict_seed import seed_dictionary
from src.dict_server import create_server, create_server_with_fallback
from src.dict_store import REPO_ROOT, DictionaryStore
from src.schema import load_aerospace_dataset, load_generic_dataset


def _http_json(
    port: int,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    ctype = resp.getheader("Content-Type", "")
    if "application/json" in ctype:
        return resp.status, json.loads(raw.decode("utf-8"))
    return resp.status, raw


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "src.dict_cli", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _setup_temp_schema(tmp_dir: Path) -> Path:
    sdir = tmp_dir / "schema"
    seed_dictionary(schema_dir=sdir, force=True)
    return sdir


def test_1_contract_consistency_and_reference_only_truth():
    # 验收标准 1：四方契约核对退出码 0；04b_leadtime_history_log 诚实标记为 reference_only & reserved_unused
    proc = _run_cli(["audit-contract"])
    assert proc.returncode == 0, f"audit-contract failed:\n{proc.stdout}\n{proc.stderr}"

    rep = audit_contract_consistency()
    assert rep.passed, f"Contract audit failed: {rep.checks}"
    assert all(c.passed for c in rep.checks)

    store = DictionaryStore()
    d = store.load_dictionary()
    obj_04b = next(o for o in d["objects"] if o["id"] == "aero.04b_leadtime_history_log")
    assert obj_04b["consumption_status"] == "reference_only"
    fields_04b = [f for f in d["fields"] if f["object_id"] == "aero.04b_leadtime_history_log"]
    assert len(fields_04b) > 0
    assert all(f["implementation_role"] == "reserved_unused" for f in fields_04b)

    obj_03b = next(o for o in d["objects"] if o["id"] == "aero.03b_mission_launch_schedule")
    assert obj_03b["consumption_status"] == "reference_only"
    print("[PASS] test_1_contract_consistency_and_reference_only_truth")


def test_2_server_persistence_without_localstorage():
    # 验收标准 2：Web/API 修改持久化到磁盘并在服务重启后保留；前端绝不使用 localStorage 存字典主数据
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        docs_dir = tmp / "docs"
        docs_dir.mkdir()

        srv1 = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=docs_dir)
        t1 = threading.Thread(target=srv1.serve_forever, daemon=True)
        t1.start()
        try:
            fid = quote("aero.01_items_master.purchase_price", safe="")
            st, res = _http_json(
                srv1.server_port,
                "PUT",
                f"/api/fields/{fid}",
                {
                    "actor": "测试工程师",
                    "change_reason": "核对并明确含税/未税采购口径",
                    "updates": {
                        "display_name_cn": "采购单价(不含税)",
                        "detailed_explanation": "测试服务端真实写盘持久化说明。",
                    },
                },
            )
            assert st == 200, f"PUT failed: {st} {res}"

            # 校验静态前端代码：允许 UI 偏好，绝不把字典主数据写入 localStorage
            st_html, html_bytes = _http_json(srv1.server_port, "GET", "/")
            assert st_html == 200 and b"DDMRP" in html_bytes
            st_js, js_bytes = _http_json(srv1.server_port, "GET", "/static/app.js")
            assert st_js == 200
            js_txt = js_bytes.decode("utf-8")
            assert "dictionary.json" not in js_txt
            assert "localStorage.setItem('dictionary" not in js_txt
        finally:
            srv1.shutdown()
            srv1.server_close()

        # 重启新服务实例（独立于首次内存态）验证真落盘
        srv2 = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=docs_dir)
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            st, d_res = _http_json(srv2.server_port, "GET", "/api/dictionary")
            assert st == 200
            fld = next(f for f in d_res["dictionary"]["fields"] if f["id"] == "aero.01_items_master.purchase_price")
            assert fld["display_name_cn"] == "采购单价(不含税)"
            assert fld["detailed_explanation"] == "测试服务端真实写盘持久化说明。"
        finally:
            srv2.shutdown()
            srv2.server_close()

    print("[PASS] test_2_server_persistence_without_localstorage")


def test_3_change_reason_and_noop_validation():
    # 验收标准 3：空变更说明 / <4字被 HTTP 400 拒绝，且不写盘；无实质 diff 被 HTTP 400 拒绝
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        log_file = sdir / "changelog.jsonl"
        before_lines = len(log_file.read_text(encoding="utf-8").splitlines())
        before_json = (sdir / "dictionary.json").read_text(encoding="utf-8")

        srv = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=tmp)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            fid = quote("aero.01_items_master.purchase_price", safe="")
            for bad_reason in ("", "太短", "   abc   "):
                st, _ = _http_json(
                    srv.server_port,
                    "PUT",
                    f"/api/fields/{fid}",
                    {
                        "actor": "测试员",
                        "change_reason": bad_reason,
                        "updates": {"display_name_cn": "不应生效的标题"},
                    },
                )
                assert st == 400, f"Expected 400 for reason={bad_reason!r}, got {st}"

            # 无实际变化的空保存也必须拒绝
            st_noop, _ = _http_json(
                srv.server_port,
                "PUT",
                f"/api/fields/{fid}",
                {
                    "actor": "测试员",
                    "change_reason": "测试空保存拒绝逻辑",
                    "updates": {},
                },
            )
            assert st_noop == 400
        finally:
            srv.shutdown()
            srv.server_close()

        after_lines = len(log_file.read_text(encoding="utf-8").splitlines())
        after_json = (sdir / "dictionary.json").read_text(encoding="utf-8")
        assert after_lines == before_lines
        assert after_json == before_json

    print("[PASS] test_3_change_reason_and_noop_validation")


def test_4_major_code_impact_and_unit_diff():
    # 验收标准 4：修改 unit_code（CNY_YUAN -> CNY_WAN）产生 before/after diff、impacts_code=true 与主版本升级
    with tempfile.TemporaryDirectory() as td:
        sdir = _setup_temp_schema(Path(td))
        store = DictionaryStore(sdir)
        fld, ev = store.update_field(
            "aero.01_items_master.purchase_price",
            updates={"unit_code": "CNY_WAN"},
            actor="成本会计",
            change_reason="模拟单位调整，触发下游代码影响告警",
        )
        assert fld["version"] == "2.0.0"
        assert ev["version_before"] == "1.0.0"
        assert ev["version_after"] == "2.0.0"
        assert ev["impacts_code"] is True
        assert ev["diff"]["unit_code"] == {"before": "CNY_YUAN", "after": "CNY_WAN"}

        events = store.read_changelog(entity_id="aero.01_items_master.purchase_price")
        assert events[0]["event_id"] == ev["event_id"]

    print("[PASS] test_4_major_code_impact_and_unit_diff")


def test_5_soft_status_deprecation():
    # 验收标准 5：停用字段保留在主数据与同 id 下，日志记录 status_change
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        srv = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=tmp)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            fid = "aero.01_items_master.notes"
            st, res = _http_json(
                srv.server_port,
                "POST",
                f"/api/fields/{quote(fid, safe='')}/status",
                {
                    "status": "deprecated",
                    "actor": "数据治理专员",
                    "change_reason": "测试软停用保留历史主键不物理删除",
                },
            )
            assert st == 200, f"Status update failed: {st} {res}"
            assert res["event"]["action"] == "status_change"
            assert res["field"]["id"] == fid
            assert res["field"]["status"] == "deprecated"

            st2, d_res = _http_json(srv.server_port, "GET", "/api/dictionary")
            assert st2 == 200
            matched = [f for f in d_res["dictionary"]["fields"] if f["id"] == fid]
            assert len(matched) == 1 and matched[0]["status"] == "deprecated"
        finally:
            srv.shutdown()
            srv.server_close()

    print("[PASS] test_5_soft_status_deprecation")


def test_6_clean_templates_pass_audit_and_schema_hook():
    # 验收标准 6：两套样板数据通过字典体检（ERROR=0），且 schema.py 可选钩子兼容
    rep_aero = audit_dataset_directory(REPO_ROOT / "assets/aerospace_templates", mode="aerospace")
    assert rep_aero.passed and rep_aero.error_count == 0, f"Aero errors: {rep_aero.errors}"

    rep_gen = audit_dataset_directory(REPO_ROOT / "assets/data_templates", mode="generic")
    assert rep_gen.passed and rep_gen.error_count == 0, f"Gen errors: {rep_gen.errors}"

    p1 = _run_cli(["audit-data", "--dir", "assets/aerospace_templates", "--mode", "aerospace"])
    assert p1.returncode == 0, p1.stdout
    p2 = _run_cli(["audit-data", "--dir", "assets/data_templates", "--mode", "generic"])
    assert p2.returncode == 0, p2.stdout

    # 校验 src/schema.py 可选 run_dict_audit=True 不破坏现有加载接口
    ds_a = load_aerospace_dataset(REPO_ROOT / "assets/aerospace_templates", run_dict_audit=True)
    ds_g = load_generic_dataset(REPO_ROOT / "assets/data_templates", run_dict_audit=True)
    assert len(ds_a.items) > 0 and len(ds_g.items) > 0

    print("[PASS] test_6_clean_templates_pass_audit_and_schema_hook")


def test_7_fault_injection_errors_and_unit_warning():
    # 验收标准 7：在临时副本注入 4 类故障 -> 精确检出 3 条 ERROR 与【元/万元】WARNING，且 CLI 返回非零
    with tempfile.TemporaryDirectory() as td:
        tmp_data = Path(td) / "aero_bad"
        shutil.copytree(REPO_ROOT / "assets/aerospace_templates", tmp_data)

        # Fault 1: 清空 01_items_master.csv 第 1 条记录的必填字段 item_name
        p_items = tmp_data / "01_items_master.csv"
        rows = list(csv.DictReader(p_items.open("r", encoding="utf-8-sig")))
        rows[0]["item_name"] = ""
        with p_items.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

        # Fault 2 & 3: 04a_leadtime_bimodal_params.csv 第 1 行 p90 < p50；第 2 行 dist_type 非法枚举
        p_lt = tmp_data / "04a_leadtime_bimodal_params.csv"
        lt_rows = list(csv.DictReader(p_lt.open("r", encoding="utf-8-sig")))
        lt_rows[0]["mfg_or_sup_lt_p90"] = "8"  # p50=12 -> 8 < 12
        lt_rows[1]["dist_type"] = "INVALID_DIST"
        with p_lt.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(lt_rows[0].keys()))
            w.writeheader()
            w.writerows(lt_rows)

        # Fault 4: 03a_fg_plan_and_economics.csv 第 1 行把单套售价按【元】或低估填成 0.5 万元 (< BOM DM 成本)
        p_fg = tmp_data / "03a_fg_plan_and_economics.csv"
        fg_rows = list(csv.DictReader(p_fg.open("r", encoding="utf-8-sig")))
        fg_rows[0]["unit_selling_price"] = "0.5"
        fg_rows[0]["unit_gross_margin"] = "0.1"
        with p_fg.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(fg_rows[0].keys()))
            w.writeheader()
            w.writerows(fg_rows)

        rep = audit_dataset_directory(tmp_data, mode="aerospace")
        assert not rep.passed
        assert rep.error_count == 3, f"Expected 3 ERRORs, got {rep.error_count}: {rep.errors}"

        err_keys = {(e.rule_id, e.file_name, e.row_number, e.field_name) for e in rep.errors}
        assert ("REQUIRED_EMPTY", "01_items_master.csv", 1, "item_name") in err_keys
        assert ("RULE_LT_P90_GE_P50", "04a_leadtime_bimodal_params.csv", 1, "mfg_or_sup_lt_p90") in err_keys
        assert ("ENUM_INVALID", "04a_leadtime_bimodal_params.csv", 2, "dist_type") in err_keys

        warn_keys = {(w.rule_id, w.file_name, w.row_number, w.field_name) for w in rep.warnings}
        assert ("RULE_UNIT_YUAN_VS_WAN_SANITY", "03a_fg_plan_and_economics.csv", 1, "unit_selling_price") in warn_keys

        # CLI 校验退出码非零且能输出体检报告
        md_out = Path(td) / "audit_rep.md"
        proc = _run_cli(["audit-data", "--dir", str(tmp_data), "--mode", "aerospace", "--out", str(md_out)])
        assert proc.returncode == 1
        assert md_out.exists() and "RULE_LT_P90_GE_P50" in md_out.read_text(encoding="utf-8")

    print("[PASS] test_7_fault_injection_errors_and_unit_warning")


def test_8_and_9_excel_and_offline_html_exports():
    # 验收标准 8 & 9：两套 .xlsx 防呆结构与下拉校验完整；离线 HTML 零外部 http(s) 依赖
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for mode, expected_min_sheets in (("aerospace", 12), ("generic", 11)):
            xlsx_p = tmp / f"client_{mode}.xlsx"
            proc = _run_cli(["export-xlsx", "--mode", mode, "--out", str(xlsx_p)])
            assert proc.returncode == 0, proc.stderr
            assert xlsx_p.exists() and xlsx_p.stat().st_size > 5000

            with zipfile.ZipFile(xlsx_p, "r") as zf:
                names = set(zf.namelist())
                assert "xl/workbook.xml" in names and "xl/styles.xml" in names
                wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
                assert "00_填表分工与填写说明" in wb_xml
                assert "_enums" in wb_xml
                sheet_files = [n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
                assert len(sheet_files) == expected_min_sheets
                dv_total = sum(zf.read(n).decode("utf-8").count('<dataValidation type="list"') for n in sheet_files)
                assert dv_total > 0, f"No dropdown validations found in {mode} xlsx"

        # 验证空白模板导出（API + 函数）
        blank_bytes = export_excel_template(mode="aerospace", include_sample=False)
        assert len(blank_bytes) > 5000

        # 验证离线 HTML 零外部协议
        html_p = tmp / "offline.html"
        proc_h = _run_cli(["export-html", "--out", str(html_p)])
        assert proc_h.returncode == 0
        htxt = html_p.read_text(encoding="utf-8")
        assert "http://" not in htxt and "https://" not in htxt
        assert "const DICT = BOOT.dictionary" in htxt and "const LOGS = BOOT.changelog" in htxt
        assert "aero.01_items_master.purchase_price" in htxt

    print("[PASS] test_8_and_9_excel_and_offline_html_exports")


def test_10_batch_import_no_default_borrowing_and_batch_id():
    # 验收标准 10：批量导入逐行独立校验（绝不从首行借默认值）；全对提交写同批 batch_id
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        srv = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=tmp)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            bad_csv = (
                "object_id,field_name,display_name_cn,business_meaning,data_type,unit_code,owner_dept,required,nullable,detailed_explanation\n"
                "aero.01_items_master,custom_attr_a,自定义属性A,测试首行一句话含义,float,CALENDAR_DAYS,计划与PMC部门,false,true,首行完整字段定义\n"
                "aero.01_items_master,custom_attr_b,自定义属性B,测试第二行缺单位与部门,float,,,false,true,第二行故意缺失单位与牵头部门\n"
            )
            st_prev, prev = _http_json(
                srv.server_port,
                "POST",
                "/api/import/preview",
                {"content": bad_csv, "format": "csv"},
            )
            assert st_prev == 200
            assert prev["can_commit"] is False
            assert prev["error_count"] == 1, f"Unexpected preview errors: {prev}"
            assert prev["errors"][0]["row"] == 2
            assert prev["create_count"] == 1

            # 提交含错 CSV 应被服务端拦截并返回 400
            st_bad_commit, _ = _http_json(
                srv.server_port,
                "POST",
                "/api/import/commit",
                {"content": bad_csv, "format": "csv", "actor": "导入员", "change_reason": "测试含错拦截"},
            )
            assert st_bad_commit == 400

            # 修复第 2 行后提交，两条新建字段必须共用同一个 batch_id
            good_csv = (
                "object_id,field_name,display_name_cn,business_meaning,data_type,unit_code,owner_dept,required,nullable,detailed_explanation\n"
                "aero.01_items_master,custom_attr_a,自定义属性A,测试首行一句话含义,float,CALENDAR_DAYS,计划与PMC部门,false,true,首行完整字段定义\n"
                "aero.01_items_master,custom_attr_b,自定义属性B,测试第二行一句话含义,float,SETS,计划与PMC部门,false,true,第二行完整字段定义\n"
            )
            st_ok, commit_res = _http_json(
                srv.server_port,
                "POST",
                "/api/import/commit",
                {"content": good_csv, "format": "csv", "actor": "导入员", "change_reason": "测试全对批量原子提交"},
            )
            assert st_ok == 200, commit_res
            evs = commit_res["events"]
            assert len(evs) == 2
            assert evs[0]["batch_id"] == evs[1]["batch_id"]
            assert evs[0]["action"] == "create" and evs[1]["action"] == "create"
        finally:
            srv.shutdown()
            srv.server_close()

    print("[PASS] test_10_batch_import_no_default_borrowing_and_batch_id")


def test_11_change_report_md_and_csv_plus_policy_and_object_crud():
    # 验收标准 11：变更审查报告导出（md/csv）准确反映新增、停用、改名/改单位前后对照；覆盖策略与对象编辑
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        store = DictionaryStore(sdir)

        # 1) 新增对象
        store.create_object(
            {
                "id": "aero.99_ext_note",
                "domain_id": "output_reports",
                "name": "99_ext_note.csv",
                "display_name_cn": "扩展备忘表",
                "object_kind": "output_csv",
                "template_scope": "aerospace",
                "relative_path": "output/aerospace_eval/99_ext_note.csv",
                "owner_dept": "系统研发与运维",
                "consumption_status": "reference_only",
            },
            actor="架构师",
            change_reason="新增扩展输出对象用于测试",
        )
        # 2) 新增字段
        store.create_field(
            {
                "object_id": "aero.99_ext_note",
                "field_name": "note_score",
                "display_name_cn": "评分",
                "business_meaning": "扩展评估分值",
                "data_type": "float",
                "unit_code": "DIMENSIONLESS",
                "owner_dept": "系统研发与运维",
                "implementation_role": "report_audit",
                "detailed_explanation": "测试扩展字段。",
            },
            actor="架构师",
            change_reason="新增扩展指标字段",
        )
        # 3) 修改单位（触发 impacts_code）
        store.update_field(
            "aero.01_items_master.purchase_price",
            {"unit_code": "CNY_WAN", "display_name_cn": "采购单价(测试万元)"},
            actor="财务部",
            change_reason="测试变更报告前后对照",
        )
        # 4) 软停用字段
        store.change_field_status(
            "aero.01_items_master.notes",
            new_status="deprecated",
            actor="数据管理员",
            change_reason="测试停用字段进入变更审查清单",
        )
        # 5) 修改策略参数
        store.update_policy_param(
            "aero.07_global_policy_and_stress.ltf_mode",
            {"default_value": "SOS2_PIECEWISE"},
            actor="算法工程师",
            change_reason="测试策略默认LTF计算模式切换记录",
        )

        md_txt = export_change_report(fmt="md", schema_dir=sdir)
        csv_txt = export_change_report(fmt="csv", schema_dir=sdir)
        assert "aero.99_ext_note.note_score" in md_txt
        assert "aero.01_items_master.notes" in md_txt
        assert "CNY_YUAN" in md_txt and "CNY_WAN" in md_txt
        assert "ltf_mode（LTF 计算模式）" in md_txt
        assert "SOS2_PIECEWISE" in md_txt
        assert "测试变更报告前后对照" in csv_txt

        # CLI export-changes 校验
        out_md = tmp / "rep.md"
        out_csv = tmp / "rep.csv"
        p_m = _run_cli(["--schema-dir", str(sdir), "export-changes", "--format", "md", "--out", str(out_md)])
        p_c = _run_cli(["--schema-dir", str(sdir), "export-changes", "--format", "csv", "--out", str(out_csv)])
        assert p_m.returncode == 0 and out_md.exists()
        assert p_c.returncode == 0 and out_csv.exists()

    print("[PASS] test_11_change_report_md_and_csv_plus_policy_and_object_crud")


def test_12_p1_and_p2_review_regressions():
    # 覆盖审核报告 P1-1..P1-5 与 P2-1..P2-4 全部缺陷回归测试
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        docs_dir = tmp / "docs"
        docs_dir.mkdir()
        store = DictionaryStore(sdir)

        # P1-1: 把选填字段改为 required=True 且未显式传 nullable 时自动收敛 nullable=False，体检必须检出空值
        upd_ss, _ = store.update_field(
            "aero.01_items_master.is_single_source",
            {"required": True},
            actor="治理审核员",
            change_reason="验证必填修改自动收敛可空属性",
        )
        assert upd_ss["required"] is True and upd_ss["nullable"] is False

        tmp_aero = tmp / "aero_p1"
        shutil.copytree(REPO_ROOT / "assets/aerospace_templates", tmp_aero)
        p_it = tmp_aero / "01_items_master.csv"
        it_rows = list(csv.DictReader(p_it.open("r", encoding="utf-8-sig")))
        it_rows[0]["is_single_source"] = ""
        with p_it.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(it_rows[0].keys()))
            w.writeheader()
            w.writerows(it_rows)
        rep_req = audit_dataset_directory(tmp_aero, mode="aerospace", schema_dir=sdir)
        assert not rep_req.passed
        assert ("REQUIRED_EMPTY", "01_items_master.csv", 1, "is_single_source") in {
            (e.rule_id, e.file_name, e.row_number, e.field_name) for e in rep_req.errors
        }

        # P2-1: 表 3A 第 1 行售价空值/坏值时，后续第 2 行的元/万元自检绝不被静默跳过
        tmp_fg = tmp / "aero_p2"
        shutil.copytree(REPO_ROOT / "assets/aerospace_templates", tmp_fg)
        p_fg = tmp_fg / "03a_fg_plan_and_economics.csv"
        fg_rows = list(csv.DictReader(p_fg.open("r", encoding="utf-8-sig")))
        fg_rows[0]["unit_selling_price"] = ""  # 第 1 行故意坏/空值
        fg_rows[1]["unit_selling_price"] = "0.5"  # 第 2 行明显低于直接成本
        fg_rows[1]["unit_gross_margin"] = "0.1"
        with p_fg.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(fg_rows[0].keys()))
            w.writeheader()
            w.writerows(fg_rows)
        rep_fg = audit_dataset_directory(tmp_fg, mode="aerospace")
        assert ("RULE_UNIT_YUAN_VS_WAN_SANITY", "03a_fg_plan_and_economics.csv", 2, "unit_selling_price") in {
            (wn.rule_id, wn.file_name, wn.row_number, wn.field_name) for wn in rep_fg.warnings
        }

        # P1-4: change_field_status 严格只追加写入单行，不回读重写历史行
        log_path = sdir / "changelog.jsonl"
        prefix_bytes = log_path.read_bytes()
        before_cnt = len(prefix_bytes.decode("utf-8").splitlines())
        _, st_ev = store.change_field_status(
            "aero.01_items_master.notes",
            new_status="deprecated",
            actor="治理审核员",
            change_reason="验证状态变更仅追加写入履历日志",
        )
        after_bytes = log_path.read_bytes()
        assert after_bytes.startswith(prefix_bytes), "Historical changelog bytes were rewritten!"
        after_lines = after_bytes.decode("utf-8").splitlines()
        assert len(after_lines) == before_cnt + 1
        assert json.loads(after_lines[-1])["action"] == "status_change"
        assert st_ev["impacts_code"] is True

        # P2-2: 非 deprecated/superseded 状态切换不标为 impacts_code=True；改 object_id 记为 action="move"
        fld_new, _ = store.create_field(
            {
                "object_id": "aero.01_items_master",
                "field_name": "review_flow_col",
                "display_name_cn": "审核流测试列",
                "business_meaning": "测试状态与迁移行为",
                "detailed_explanation": "仅用于测试 draft 到 active 流转及迁表日志。",
                "data_type": "string",
                "unit_code": "NONE",
                "owner_dept": "计划部",
                "implementation_role": "report_audit",
                "status": "draft",
            },
            actor="治理审核员",
            change_reason="创建草稿测试字段",
        )
        _, ev_rev = store.change_field_status(
            fld_new["id"],
            new_status="in-review",
            actor="治理审核员",
            change_reason="流转至审核中状态",
        )
        assert ev_rev["impacts_code"] is False
        _, ev_act = store.change_field_status(
            fld_new["id"],
            new_status="active",
            actor="治理审核员",
            change_reason="审核通过正式启用",
        )
        assert ev_act["impacts_code"] is False

        _, ev_move = store.update_field(
            fld_new["id"],
            updates={"object_id": "aero.02_bom_edges"},
            actor="治理审核员",
            change_reason="验证调整所属对象时记录 move 动作",
        )
        assert ev_move["action"] == "move"

        # P1-2: 编辑策略参数不覆写 detailed_explanation
        pol_orig = next(p for p in store.load_dictionary()["policy_params"] if p["id"] == "aero.07_global_policy_and_stress.wacc_annual_rate")
        orig_detail = pol_orig["detailed_explanation"]
        pol_upd, _ = store.update_policy_param(
            "aero.07_global_policy_and_stress.wacc_annual_rate",
            updates={"business_meaning": "更新短标题说明测试"},
            actor="财务审核员",
            change_reason="验证只改短含义不破坏详细口径",
        )
        assert pol_upd["detailed_explanation"] == orig_detail

        # P1-3: 离线 HTML 必须完整渲染表 7 policy_params 与 cross_rules，且零外部链接
        html_txt = export_offline_html(out_path=tmp / "offline_p13.html", schema_dir=sdir)
        assert "http://" not in html_txt and "https://" not in html_txt
        assert "polBody" in html_txt and "view-rules" in html_txt and "renderRulesView" in html_txt
        assert "selectPolicy" in html_txt and "wacc_annual_rate" in html_txt and "RULE_LT_P90_GE_P50" in html_txt

        # HTTP 服务与前端源码、P1-5 导入、P2-3 导出、P2-4 安全路径和端口顺延
        srv = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=docs_dir)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # P1-5a: 同批次重复新字段名必须在预览拦截
            dup_csv = (
                "object_id,field_name,display_name_cn,business_meaning,data_type,unit_code,owner_dept,detailed_explanation\n"
                "aero.01_items_master,dup_col,重复列A,含义A,float,DAY_X,计划部,详细口径A\n"
                "aero.01_items_master,dup_col,重复列B,含义B,float,CALENDAR_DAYS,计划部,详细口径B\n"
            ).replace("DAY_X", "CALENDAR_DAYS")
            st_dup, res_dup = _http_json(srv.server_port, "POST", "/api/import/preview", {"content": dup_csv, "format": "csv"})
            assert st_dup == 200 and res_dup["can_commit"] is False and res_dup["error_count"] == 1
            assert "重复" in res_dup["errors"][0]["error"]

            # P1-5b: 坏浮点数 / 坏外键 JSON 不触发 HTTP 500，降级为行级错误
            bad_val_csv = (
                "object_id,field_name,display_name_cn,business_meaning,data_type,unit_code,owner_dept,min_value,foreign_key,detailed_explanation\n"
                'aero.01_items_master,bad_num_col,坏数值列,含义1,float,CALENDAR_DAYS,计划部,not_a_num,"",测试坏数值降级行错\n'
                'aero.01_items_master,bad_fk_col,坏外键列,含义2,string,NONE,计划部,0,{bad_json,测试坏外键降级行错\n'
            )
            st_bv, res_bv = _http_json(srv.server_port, "POST", "/api/import/preview", {"content": bad_val_csv, "format": "csv"})
            assert st_bv == 200 and res_bv["can_commit"] is False and res_bv["error_count"] == 2

            # P2-3: Web / API 标准 JSON 与 CSV 快照导出 + UI 控件检查
            st_jsn, raw_jsn = _http_json(srv.server_port, "GET", "/api/export/json")
            assert st_jsn == 200 and len(raw_jsn["fields"]) >= 310
            st_csv, raw_csv = _http_json(srv.server_port, "POST", "/api/export/csv", {})
            assert st_csv == 200 and b"field_name" in raw_csv

            st_idx, raw_idx = _http_json(srv.server_port, "GET", "/")
            idx_txt = raw_idx.decode("utf-8")
            assert st_idx == 200 and "fmNullable" in idx_txt and "fmExample" in idx_txt and "pmDetail" in idx_txt
            assert "exportStandardJson" in idx_txt and "exportFieldsCsv" in idx_txt

            st_app, raw_app = _http_json(srv.server_port, "GET", "/static/app.js")
            app_txt = raw_app.decode("utf-8")
            assert st_app == 200 and "onRequiredToggle" in app_txt and "jumpToField" in app_txt and "pmDetail" in app_txt

            # P2-4: 静态路径越界检查拦截
            st_trav, _ = _http_json(srv.server_port, "GET", "/static/../dict_store.py")
            assert st_trav == 404

            # P2-4: 端口被占用时自动顺延绑定空闲端口
            srv_alt = create_server_with_fallback(host="127.0.0.1", port=srv.server_port, schema_dir=sdir, docs_dir=docs_dir)
            try:
                assert srv_alt.server_port > srv.server_port
            finally:
                srv_alt.server_close()
        finally:
            srv.shutdown()
            srv.server_close()

        # P2-3: CLI export-json / export-csv 验证
        out_j = tmp / "snap.json"
        out_c = tmp / "flds.csv"
        p_j = _run_cli(["--schema-dir", str(sdir), "export-json", "--out", str(out_j)])
        p_c2 = _run_cli(["--schema-dir", str(sdir), "export-csv", "--out", str(out_c)])
        assert p_j.returncode == 0 and out_j.exists()
        assert p_c2.returncode == 0 and out_c.exists()

    print("[PASS] test_12_p1_and_p2_review_regressions")


def _check_js_syntax_balanced(code: str, label: str) -> None:
    """纯 Python 词法与括号平衡检查器（支持单双引号、反引号模板、${}、正则与注释）。"""
    n = len(code)
    i = 0
    stack: list[tuple[str, int]] = []
    tpl_brace_stack: list[int] = []  # 记录进入 ${ 时的 stack 深度
    prev_non_ws = ""
    prev_word = ""
    cur_word = ""
    regex_prev_keywords = {"return", "case", "throw", "typeof", "void", "delete", "yield", "await", "in", "of", "else"}

    def _finish_word() -> None:
        nonlocal prev_word, cur_word
        if cur_word:
            prev_word = cur_word
            cur_word = ""

    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""

        if ch.isalnum() or ch in ("_", "$"):
            cur_word += ch
            prev_non_ws = ch
            i += 1
            continue
        _finish_word()

        if ch.isspace():
            i += 1
            continue

        # 单行注释 / 块注释 / 正则字面量 / 除号
        if ch == "/" and nxt == "/":
            nl = code.find("\n", i + 2)
            i = n if nl < 0 else nl + 1
            continue
        if ch == "/" and nxt == "*":
            end_c = code.find("*/", i + 2)
            assert end_c >= 0, f"{label}: 未闭合块注释 /* ... */ at {i}"
            i = end_c + 2
            continue
        if ch == "/":
            is_regex = (prev_non_ws == "") or (prev_non_ws in "([{:;,=!&|?~+-*%^<>") or (prev_word in regex_prev_keywords)
            if is_regex:
                j = i + 1
                in_cls = False
                closed = False
                while j < n:
                    rc = code[j]
                    if rc == "\\":
                        j += 2
                        continue
                    if rc == "[":
                        in_cls = True
                    elif rc == "]" and in_cls:
                        in_cls = False
                    elif rc == "/" and not in_cls:
                        closed = True
                        j += 1
                        while j < n and code[j].isalpha():
                            j += 1
                        break
                    elif rc == "\n":
                        break
                    j += 1
                if closed:
                    prev_non_ws = "/"
                    prev_word = ""
                    i = j
                    continue

        # 单/双引号字符串
        if ch in ("'", '"'):
            q = ch
            i += 1
            closed = False
            while i < n:
                sc = code[i]
                if sc == "\\":
                    i += 2
                    continue
                if sc == q:
                    closed = True
                    i += 1
                    break
                assert sc != "\n", f"{label}: 未闭合字符串字面量 at {i}"
                i += 1
            assert closed, f"{label}: EOF 前字符串未闭合"
            prev_non_ws = q
            prev_word = ""
            continue

        # 模板字面量 `...` 及其内嵌 ${...}
        if ch == "`":
            i += 1
            closed_tpl = False
            while i < n:
                tc = code[i]
                if tc == "\\":
                    i += 2
                    continue
                if tc == "`":
                    closed_tpl = True
                    i += 1
                    break
                if tc == "$" and i + 1 < n and code[i + 1] == "{":
                    tpl_brace_stack.append(len(stack))
                    stack.append(("{", i))
                    i += 2
                    prev_non_ws = "{"
                    closed_tpl = True  # 内层表达式循环交由外层处理，直到 } 弹出后恢复模板
                    break
                i += 1
            assert closed_tpl, f"{label}: 未闭合反引号模板字符串"
            if not tpl_brace_stack or code[i - 2:i] != "${":
                prev_non_ws = "`"
            prev_word = ""
            continue

        if ch in "([{":
            stack.append((ch, i))
        elif ch in ")]}":
            assert stack, f"{label}: 多余右括号 {ch!r} at {i}"
            open_ch, open_pos = stack.pop()
            pairs = {"(": ")", "[": "]", "{": "}"}
            assert pairs[open_ch] == ch, f"{label}: 括号不匹配 {open_ch!r}@{open_pos} vs {ch!r}@{i}"
            # 若刚好退出模板字符串的 ${...}，继续扫描剩余模板文本直到下一个 ${ 或 `
            if ch == "}" and tpl_brace_stack and len(stack) == tpl_brace_stack[-1]:
                tpl_brace_stack.pop()
                i += 1
                resumed_ok = False
                while i < n:
                    tc = code[i]
                    if tc == "\\":
                        i += 2
                        continue
                    if tc == "`":
                        resumed_ok = True
                        i += 1
                        prev_non_ws = "`"
                        break
                    if tc == "$" and i + 1 < n and code[i + 1] == "{":
                        tpl_brace_stack.append(len(stack))
                        stack.append(("{", i))
                        i += 2
                        prev_non_ws = "{"
                        resumed_ok = True
                        break
                    i += 1
                assert resumed_ok, f"{label}: 模板字面量在 ${{...}} 后未正确闭合"
                continue

        prev_non_ws = ch
        prev_word = ""
        i += 1

    assert not stack, f"{label}: 存在未闭合括号 {stack[:5]}"
    assert not tpl_brace_stack, f"{label}: 存在未闭合模板插值 {tpl_brace_stack}"


def test_13_local_svg_graphs_and_offline_parity():
    # 覆盖 docs/data_dictionary_graph_spec.md 第 6 节全部 6 项强制验收标准
    import re

    graph_js_path = REPO_ROOT / "src/dict_web/graph.js"
    assert graph_js_path.exists(), "缺少共享模块 src/dict_web/graph.js"
    graph_js_txt = graph_js_path.read_text(encoding="utf-8")

    # 验收项 1：共享模块无外链 + HTTP /static/graph.js 200
    assert "http://" not in graph_js_txt and "https://" not in graph_js_txt
    for fn_name in (
        "buildTableErGraphData",
        "buildFieldImpactGraphData",
        "renderTableErGraph",
        "renderFieldImpactGraph",
        "mountLineageGraphs",
    ):
        assert fn_name in graph_js_txt, f"graph.js 缺少导出函数 {fn_name}"

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sdir = _setup_temp_schema(tmp)
        docs_dir = tmp / "docs"
        docs_dir.mkdir()

        # 验收项 2：export-html 同步包含表级图与双向影响图渲染函数且零外链
        html_out = tmp / "graph_offline.html"
        proc_h = _run_cli(["export-html", "--out", str(html_out)])
        assert proc_h.returncode == 0, proc_h.stderr
        htxt = html_out.read_text(encoding="utf-8")
        assert "http://" not in htxt and "https://" not in htxt
        assert "renderTableErGraph" in htxt and "renderFieldImpactGraph" in htxt
        assert "offLineageGraphHost" in htxt and "offBtnGraphMode" in htxt and "offOpenImpact" in htxt
        # 提取离线 HTML 所有 <script> 检查 JS 语法/括号平衡（SKIP 纯 JSON 数据前仅针对可执行脚本块校验）
        scripts = re.findall(r"<script>([\s\S]*?)</script>", htxt)
        assert len(scripts) >= 2
        for idx_s, sc in enumerate(scripts):
            _check_js_syntax_balanced(sc, f"offline_html_script_{idx_s}")

        # 验收项 6：实测服务静态资源均 200 + JS 静态校验无误
        srv = create_server(host="127.0.0.1", port=0, schema_dir=sdir, docs_dir=docs_dir)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            for route, must_mime in (
                ("/", "text/html"),
                ("/static/graph.js", "javascript"),
                ("/static/app.js", "javascript"),
                ("/static/styles.css", "text/css"),
            ):
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
                conn.request("GET", route)
                resp = conn.getresponse()
                body = resp.read().decode("utf-8")
                ctype = resp.getheader("Content-Type", "")
                conn.close()
                assert resp.status == 200, f"{route} returned {resp.status}"
                assert must_mime in ctype, f"{route} unexpected Content-Type: {ctype}"
                if route == "/static/graph.js":
                    assert body == graph_js_txt
                    _check_js_syntax_balanced(body, "/static/graph.js")
                elif route == "/static/app.js":
                    _check_js_syntax_balanced(body, "/static/app.js")
                    assert "openInImpactGraph" in body and "switchLineageMode" in body
                elif route == "/":
                    assert "/static/graph.js" in body and "lineageGraphHost" in body and "btnLineageGraphMode" in body
        finally:
            srv.shutdown()
            srv.server_close()

    # 若本地安装 Node.js，额外运行 node --check（无则跳过）
    if shutil.which("node"):
        for jsf in (graph_js_path, REPO_ROOT / "src/dict_web/app.js"):
            chk = subprocess.run(["node", "--check", str(jsf)], capture_output=True, text=True)
            assert chk.returncode == 0, f"node --check failed on {jsf}: {chk.stderr}"

    # 验收项 4：表级图拓扑数据正确性（航天 10 节点 + BOM 双外键合并；通用 9 节点）
    d = DictionaryStore().load_dictionary()
    for scope_expected, expected_cnt, bom_id, items_id in (
        ("aerospace", 10, "aero.02_bom_edges", "aero.01_items_master"),
        ("generic", 9, "gen.02_bom_edges", "gen.01_items_master"),
    ):
        scope_objs = [
            o for o in d["objects"]
            if o["template_scope"] == scope_expected and o["object_kind"] in ("input_csv", "policy_kv")
        ]
        assert len(scope_objs) == expected_cnt, f"{scope_expected} expected {expected_cnt} tables, got {len(scope_objs)}"
        scope_ids = {o["id"] for o in scope_objs}
        fk_merged: dict[tuple[str, str], list[str]] = {}
        for f in d["fields"]:
            fk = f.get("foreign_key")
            if fk and f["object_id"] in scope_ids and fk["object_id"] in scope_ids:
                fk_merged.setdefault((f["object_id"], fk["object_id"]), [])
                if f["field_name"] not in fk_merged[(f["object_id"], fk["object_id"])]:
                    fk_merged[(f["object_id"], fk["object_id"])].append(f["field_name"])
        assert fk_merged[(bom_id, items_id)] == ["parent_item_id", "child_item_id"]

    # 验收项 5：双向血缘遍历正确性（正向到达衍生+输出；反向溯源；人工环路防死循环）
    fmap = {f["id"]: f for f in d["fields"]}
    omap = {o["id"]: o for o in d["objects"]}
    up_adj: dict[str, list[str]] = {f["id"]: [u for u in f.get("upstream_field_ids", []) if u in fmap] for f in d["fields"]}
    down_adj: dict[str, list[str]] = {}
    for f in d["fields"]:
        for u in up_adj[f["id"]]:
            down_adj.setdefault(u, []).append(f["id"])

    def bfs_traverse(start_id: str, adj: dict[str, list[str]], max_hops: int) -> set[str]:
        visited = {start_id}
        q = [(start_id, 0)]
        while q:
            cur, depth = q.pop(0)
            if depth >= max_hops:
                continue
            for nxt in adj.get(cur, []):
                if nxt not in visited:
                    visited.add(nxt)
                    q.append((nxt, depth + 1))
        return visited

    fwd_purchase = bfs_traverse("aero.01_items_master.purchase_price", down_adj, 3) - {"aero.01_items_master.purchase_price"}
    assert any(omap[fmap[nid]["object_id"]]["object_kind"] == "derived_metric_group" for nid in fwd_purchase)
    assert any(omap[fmap[nid]["object_id"]]["object_kind"] == "output_csv" for nid in fwd_purchase)

    bwd_cost = bfs_traverse("out.table1_financial_efficiency.全口径年化供应链成本_万元", up_adj, 3) - {"out.table1_financial_efficiency.全口径年化供应链成本_万元"}
    assert any(omap[fmap[nid]["object_id"]]["object_kind"] == "derived_metric_group" for nid in bwd_cost)
    assert any(omap[fmap[nid]["object_id"]]["object_kind"] == "input_csv" for nid in bwd_cost)

    # 构造人工环路验证有限步终止不死循环
    cyc_adj = {"node_a": ["node_b"], "node_b": ["node_a", "node_c"], "node_c": ["node_a"]}
    cyc_vis = bfs_traverse("node_a", cyc_adj, 5)
    assert cyc_vis == {"node_a", "node_b", "node_c"}

    # 排版精修回归：顶部全局策略区不与标题重叠；output_csv 按最长上游距离自动分列消除同列堆叠
    assert 'y: 46' in graph_js_txt and 'height: 112' in graph_js_txt
    assert 'outputDist' in graph_js_txt and '综合汇总账单' in graph_js_txt and 'rightPad' in graph_js_txt

    def check_zero_same_col_output(center_id: str, direction: str) -> None:
        inc = {center_id}
        if direction in ("backward", "both"):
            inc |= bfs_traverse(center_id, up_adj, 3)
        if direction in ("forward", "both"):
            inc |= bfs_traverse(center_id, down_adj, 3)
        inc_edges = [(u, fid) for fid in inc for u in up_adj[fid] if u in inc and u != fid]
        dd = {fid: 1 for fid in inc if omap[fmap[fid]["object_id"]]["object_kind"] == "derived_metric_group"}
        for _ in range(len(dd)):
            for s_id, t_id in inc_edges:
                if s_id in dd and t_id in dd:
                    dd[t_id] = max(dd[t_id], min(len(dd), dd[s_id] + 1))
        od = {fid: 1 for fid in inc if omap[fmap[fid]["object_id"]]["object_kind"] == "output_csv"}
        for _ in range(len(od)):
            for s_id, t_id in inc_edges:
                if s_id in od and t_id in od:
                    od[t_id] = max(od[t_id], min(len(od), od[s_id] + 1))
        assert len(set(od.values())) >= 2, f"Expected output splitting >= 2 cols for {center_id}, got {od}"
        max_d = max(dd.values()) if dd else 0
        cols = {fid: (dd[fid] if fid in dd else (max_d + od[fid] if fid in od else 0)) for fid in inc}
        same_col = [(s_id, t_id) for s_id, t_id in inc_edges if cols[s_id] == cols[t_id]]
        assert not same_col, f"Found unexpected same-column edges for {center_id}: {same_col}"

    check_zero_same_col_output("out.table1_financial_efficiency.全口径年化供应链成本_万元", "both")
    check_zero_same_col_output("aero.01_items_master.purchase_price", "forward")

    print("[PASS] test_13_local_svg_graphs_and_offline_parity")


if __name__ == "__main__":
    test_1_contract_consistency_and_reference_only_truth()
    test_2_server_persistence_without_localstorage()
    test_3_change_reason_and_noop_validation()
    test_4_major_code_impact_and_unit_diff()
    test_5_soft_status_deprecation()
    test_6_clean_templates_pass_audit_and_schema_hook()
    test_7_fault_injection_errors_and_unit_warning()
    test_8_and_9_excel_and_offline_html_exports()
    test_10_batch_import_no_default_borrowing_and_batch_id()
    test_11_change_report_md_and_csv_plus_policy_and_object_crud()
    test_12_p1_and_p2_review_regressions()
    test_13_local_svg_graphs_and_offline_parity()
    print("\nALL DICTIONARY PLATFORM TESTS PASSED!")
