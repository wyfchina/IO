"""多格式导出引擎：单文件离线 HTML、纯标准库 OOXML 防呆 Excel (.xlsx)、累计变更审查报告 (.md/.csv) 与标准 JSON/CSV。"""

from __future__ import annotations

import csv
import html
import io
import json
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional
from xml.sax.saxutils import escape as xml_escape

import pandas as pd

from src.dict_store import DEFAULT_SCHEMA_DIR, REPO_ROOT, DictionaryStore


def _excel_col_letter(col_idx_1based: int) -> str:
    res = ""
    n = col_idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _clean_xml_text(s: str) -> str:
    # 移除 XML 1.0 非法控制字符（保留 \t \n \r）
    return "".join(ch for ch in s if ch in ("\t", "\n", "\r") or ord(ch) >= 32)


def _semver_tuple(ver: Optional[str]) -> tuple[int, int, int]:
    if not ver:
        return (0, 0, 0)
    parts = str(ver).strip().split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return (0, 0, 0)
    return (int(parts[0]), int(parts[1]), int(parts[2]))


# ---------------------------------------------------------------------------
# 1. 累计变更审查报告导出 (.md / .csv)
# ---------------------------------------------------------------------------
def export_change_report(
    since: Optional[str] = None,
    until: Optional[str] = None,
    min_version: Optional[str] = None,
    fmt: str = "md",
    out_path: Optional[str | Path] = None,
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
) -> str:
    """导出面向业务专家与管理层的《累计变更审查说明》。"""
    store = DictionaryStore(schema_dir)
    data = store.load_dictionary()
    events = store.read_changelog(since=since, until=until)
    # 按正序梳理累计变化更符合审查习惯
    events_chrono = list(reversed(events))
    if min_version:
        mv_tup = _semver_tuple(min_version)
        events_chrono = [
            ev for ev in events_chrono
            if ev.get("version_after") and _semver_tuple(ev["version_after"]) >= mv_tup
        ]

    if fmt.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "时间", "操作人", "动作", "变更类型", "是否影响代码", "实体类型", "实体标识",
            "版本号前", "版本号后", "修改属性", "改前", "改后", "变更原因", "批次号",
        ])
        for ev in events_chrono:
            diff = ev.get("diff") or {}
            if not diff:
                writer.writerow([
                    ev.get("timestamp", ""), ev.get("actor", ""), ev.get("action", ""), ev.get("change_type", ""),
                    "是" if ev.get("impacts_code") else "否", ev.get("entity_type", ""), ev.get("entity_label") or ev.get("entity_id", ""),
                    ev.get("version_before") or "", ev.get("version_after") or "", "", "", "", ev.get("change_reason", ""), ev.get("batch_id", ""),
                ])
            else:
                for attr, pair in diff.items():
                    writer.writerow([
                        ev.get("timestamp", ""), ev.get("actor", ""), ev.get("action", ""), ev.get("change_type", ""),
                        "是" if ev.get("impacts_code") else "否", ev.get("entity_type", ""), ev.get("entity_label") or ev.get("entity_id", ""),
                        ev.get("version_before") or "", ev.get("version_after") or "", attr,
                        json.dumps(pair.get("before"), ensure_ascii=False) if isinstance(pair.get("before"), (dict, list)) else pair.get("before", ""),
                        json.dumps(pair.get("after"), ensure_ascii=False) if isinstance(pair.get("after"), (dict, list)) else pair.get("after", ""),
                        ev.get("change_reason", ""), ev.get("batch_id", ""),
                    ])
        text = buf.getvalue()
        if out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        return text

    # Markdown 审查报告
    created_cnt = sum(1 for e in events_chrono if e.get("action") == "create")
    updated_cnt = sum(1 for e in events_chrono if e.get("action") == "update")
    status_cnt = sum(1 for e in events_chrono if e.get("action") == "status_change")
    impact_cnt = sum(1 for e in events_chrono if e.get("impacts_code"))

    lines = [
        "# DDMRP 数据字典累计变更审查说明",
        "",
        f"- **当前字典版本**：`v{data.get('dictionary_version', '1.0.0')}` | **生成时间**：`{data.get('updated_at', '')}`",
        f"- **统计范围**：{since or '起始'} 至 {until or '当前'}" + (f"（版本 >= {min_version}）" if min_version else ""),
        f"- **变更总览**：共 {len(events_chrono)} 条记录（新增 {created_cnt}、属性调整 {updated_cnt}、状态变更 {status_cnt}，其中 **影响计算程序 {impact_cnt} 条**）",
        "",
        "## 逐项属性级变更对照表",
    ]
    if not events_chrono:
        lines.append("_选定范围内无变更记录。_")
    else:
        lines.append("| 时间 | 操作人 | 对象/字段 | 动作/版本 | 影响程序 | 修改属性 | 改前 | 改后 | 变更原因 |")
        lines.append("| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- |")
        for ev in events_chrono:
            ts = str(ev.get("timestamp", ""))[:19].replace("T", " ")
            act = ev.get("actor", "")
            lbl = ev.get("entity_label") or ev.get("entity_id", "")
            ver_s = f"{ev.get('action','')} ({ev.get('version_before') or '-'} → {ev.get('version_after') or '-'})"
            imp = "⚠️ 是" if ev.get("impacts_code") else "否"
            rsn = str(ev.get("change_reason", "")).replace("|", "\\|")
            diff = ev.get("diff") or {}
            if not diff:
                lines.append(f"| {ts} | {act} | {lbl} | {ver_s} | {imp} | - | - | - | {rsn} |")
            else:
                for attr, pair in diff.items():
                    b_str = json.dumps(pair.get("before"), ensure_ascii=False) if isinstance(pair.get("before"), (dict, list)) else str(pair.get("before", ""))
                    a_str = json.dumps(pair.get("after"), ensure_ascii=False) if isinstance(pair.get("after"), (dict, list)) else str(pair.get("after", ""))
                    b_str = b_str.replace("|", "\\|")[:120]
                    a_str = a_str.replace("|", "\\|")[:120]
                    lines.append(f"| {ts} | {act} | {lbl} | {ver_s} | {imp} | `{attr}` | `{b_str}` | `{a_str}` | {rsn} |")
    text = "\n".join(lines) + "\n"
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(text, encoding="utf-8")
    return text


# ---------------------------------------------------------------------------
# 2. 纯 Python 标准库 OOXML 防呆 Excel (.xlsx) 生成器（含 openpyxl 兼容分支）
# ---------------------------------------------------------------------------
class _StdlibXlsxBuilder:
    """零外部依赖生成完全符合 Excel 2016+ / WPS 标准的带样式、冻结窗格与下拉验证 .xlsx 包。"""

    def __init__(self) -> None:
        self._strings: OrderedDict[str, int] = OrderedDict()
        self._sheets: list[dict[str, Any]] = []

    def _intern(self, text: str) -> int:
        clean = _clean_xml_text(str(text))
        if clean not in self._strings:
            self._strings[clean] = len(self._strings)
        return self._strings[clean]

    def add_sheet(
        self,
        name: str,
        rows: list[list[Any]],
        col_widths: Optional[list[float]] = None,
        style_overrides: Optional[dict[tuple[int, int], int]] = None,
        freeze_rows: int = 0,
        hidden: bool = False,
        data_validations: Optional[list[dict[str, str]]] = None,
    ) -> None:
        safe_name = name[:31]
        self._sheets.append({
            "name": safe_name,
            "rows": rows,
            "col_widths": col_widths or [],
            "style_overrides": style_overrides or {},
            "freeze_rows": freeze_rows,
            "hidden": hidden,
            "data_validations": data_validations or [],
        })

    def _styles_xml(self) -> str:
        # 样式索引：
        # 0: 默认正文字体
        # 1: 大标题（加粗12号蓝底白字）
        # 2: 第1行英文系统列名（浅灰底加粗等宽）
        # 3: 第2行中文表头[单位]（深蓝底白字加粗）
        # 4: 第2行万元警告表头（醒目红底白字加粗）
        # 5: 第3行填写说明（浅黄底斜体自动换行）
        # 6: 数据区普通单元格（带细边框）
        return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="6">
    <font><sz val="10"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
    <font><b/><sz val="10"/><color rgb="FF1E293B"/><name val="Consolas"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>
    <font><i/><sz val="9"/><color rgb="FF475569"/><name val="Microsoft YaHei"/></font>
    <font><sz val="10"/><color rgb="FF0F172A"/><name val="Microsoft YaHei"/></font>
  </fonts>
  <fills count="7">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1D4ED8"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFE2E8F0"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1E3A8A"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFDC2626"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEF9C3"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFCBD5E1"/></left>
      <right style="thin"><color rgb="FFCBD5E1"/></right>
      <top style="thin"><color rgb="FFCBD5E1"/></top>
      <bottom style="thin"><color rgb="FFCBD5E1"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="7">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0" fontId="3" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="3" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="4" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="5" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment vertical="center"/></xf>
  </cellXfs>
</styleSheet>"""

    def _sheet_xml(self, sdef: dict[str, Any]) -> str:
        rows: list[list[Any]] = sdef["rows"]
        max_c = max((len(r) for r in rows), default=1)
        max_r = max(len(rows), 1)
        dim_ref = f"A1:{_excel_col_letter(max_c)}{max_r}"

        # sheetViews (冻结窗格)
        fr = int(sdef["freeze_rows"])
        if fr > 0:
            top_cell = f"A{fr + 1}"
            sv_xml = (
                f'<sheetViews><sheetView workbookViewId="0">'
                f'<pane ySplit="{fr}" topLeftCell="{top_cell}" activePane="bottomLeft" state="frozen"/>'
                f'</sheetView></sheetViews>'
            )
        else:
            sv_xml = '<sheetViews><sheetView workbookViewId="0"/></sheetViews>'

        # cols widths
        cols_xml = ""
        if sdef["col_widths"]:
            c_parts = []
            for idx, w in enumerate(sdef["col_widths"], start=1):
                c_parts.append(f'<col min="{idx}" max="{idx}" width="{w:.1f}" customWidth="1"/>')
            cols_xml = "<cols>" + "".join(c_parts) + "</cols>"

        # sheetData
        ov_map: dict[tuple[int, int], int] = sdef["style_overrides"]
        row_xmls: list[str] = []
        for r_idx, row_vals in enumerate(rows, start=1):
            cell_xmls: list[str] = []
            ht = ""
            if sdef["freeze_rows"] == 3:
                if r_idx == 2:
                    ht = ' ht="28" customHeight="1"'
                elif r_idx == 3:
                    ht = ' ht="38" customHeight="1"'
            for c_idx, val in enumerate(row_vals, start=1):
                ref = f"{_excel_col_letter(c_idx)}{r_idx}"
                st_id = ov_map.get((r_idx, c_idx), 6 if r_idx > 3 else 0)
                if val is None or val == "":
                    if st_id != 0:
                        cell_xmls.append(f'<c r="{ref}" s="{st_id}"/>')
                    continue
                if isinstance(val, bool):
                    cell_xmls.append(f'<c r="{ref}" s="{st_id}" t="n"><v>{1 if val else 0}</v></c>')
                elif isinstance(val, (int, float)) and not isinstance(val, bool):
                    cell_xmls.append(f'<c r="{ref}" s="{st_id}" t="n"><v>{val}</v></c>')
                else:
                    s_idx = self._intern(str(val))
                    cell_xmls.append(f'<c r="{ref}" s="{st_id}" t="s"><v>{s_idx}</v></c>')
            row_xmls.append(f'<row r="{r_idx}"{ht}>' + "".join(cell_xmls) + "</row>")

        # dataValidations
        dvs = sdef["data_validations"]
        dv_xml = ""
        if dvs:
            dv_items = []
            for dv in dvs:
                sq = xml_escape(dv["sqref"])
                f1 = xml_escape(dv["formula1"])
                dv_items.append(
                    f'<dataValidation type="list" allowBlank="1" showInputMessage="1" showErrorMessage="1" '
                    f'errorTitle="枚举值校验" error="请从下拉菜单选择有效编码" sqref="{sq}">'
                    f'<formula1>{f1}</formula1></dataValidation>'
                )
            dv_xml = f'<dataValidations count="{len(dv_items)}">' + "".join(dv_items) + "</dataValidations>"

        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<dimension ref="{dim_ref}"/>{sv_xml}{cols_xml}'
            f'<sheetData>{"".join(row_xmls)}</sheetData>{dv_xml}</worksheet>'
        )

    def build_bytes(self) -> bytes:
        # 必须先渲染全部 worksheet 以填满 _strings 共享字符串表
        sheet_xmls = [self._sheet_xml(s) for s in self._sheets]

        ss_items = [f"<si><t xml:space=\"preserve\">{xml_escape(s)}</t></si>" for s in self._strings.keys()]
        shared_strings_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(ss_items)}" uniqueCount="{len(ss_items)}">'
            + "".join(ss_items)
            + "</sst>"
        )

        wb_sheets = []
        wb_rels = []
        ct_overrides = [
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
        ]
        for idx, s in enumerate(self._sheets, start=1):
            rid = f"rId{idx}"
            state_attr = ' state="hidden"' if s["hidden"] else ""
            wb_sheets.append(f'<sheet name="{xml_escape(s["name"])}" sheetId="{idx}"{state_attr} r:id="{rid}"/>')
            wb_rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>')
            ct_overrides.append(f'<Override PartName="/xl/worksheets/sheet{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')

        rid_styles = f"rId{len(self._sheets) + 1}"
        rid_ss = f"rId{len(self._sheets) + 2}"
        wb_rels.append(f'<Relationship Id="{rid_styles}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
        wb_rels.append(f'<Relationship Id="{rid_ss}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>')

        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheets)}</sheets></workbook>'
        )
        workbook_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(wb_rels)
            + "</Relationships>"
        )
        root_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        )
        content_types_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(ct_overrides)
            + "</Types>"
        )

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types_xml.encode("utf-8"))
            zf.writestr("_rels/.rels", root_rels_xml.encode("utf-8"))
            zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
            zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml.encode("utf-8"))
            zf.writestr("xl/styles.xml", self._styles_xml().encode("utf-8"))
            zf.writestr("xl/sharedStrings.xml", shared_strings_xml.encode("utf-8"))
            for idx, sxml in enumerate(sheet_xmls, start=1):
                zf.writestr(f"xl/worksheets/sheet{idx}.xml", sxml.encode("utf-8"))
        return out.getvalue()


def export_excel_template(
    mode: str = "aerospace",
    include_sample: bool = True,
    out_path: Optional[str | Path] = None,
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
) -> bytes:
    """导出带中文冻结双表头、万元醒目红标、填写示例与枚举下拉校验的 .xlsx 客户填报包。"""
    store = DictionaryStore(schema_dir)
    dictionary = store.load_dictionary()
    units_by_code = {u["code"]: u for u in dictionary["units"]}
    enums_by_id = {e["id"]: e for e in dictionary["enums"]}
    input_objs = [
        o for o in dictionary["objects"]
        if o["object_kind"] in ("input_csv", "policy_kv") and o["template_scope"] == mode
    ]
    fields_by_obj: dict[str, list[dict[str, Any]]] = {}
    for f in dictionary["fields"]:
        if f["status"] == "active":
            fields_by_obj.setdefault(f["object_id"], []).append(f)

    builder = _StdlibXlsxBuilder()

    # Sheet 1: 00_填表分工与填写说明
    cover_rows: list[list[Any]] = [
        ["DDMRP 供应链评估数据采集工作簿 — 跨部门填报分工与防坑红线", "", "", "", ""],
        ["表英文名", "中文表名", "牵头部门", "模型消费状态", "核心填写说明"],
    ]
    cover_styles: dict[tuple[int, int], int] = {(1, c): 1 for c in range(1, 6)}
    for c in range(1, 6):
        cover_styles[(2, c)] = 3
    for obj in input_objs:
        st_lbl = {"active": "直接参与计算", "partial": "核心列参与计算", "reference_only": "仅档案参考（暂不读入求解）"}[obj["consumption_status"]]
        cover_rows.append([obj["name"], obj["display_name_cn"], obj["owner_dept"], st_lbl, obj["description"]])
    cover_rows.append([])
    cover_rows.append(["受控单位防错指引（切勿混填【元】与【万元】！）", "", "", "", ""])
    r_u_hdr = len(cover_rows) + 1
    cover_rows.append(["单位代码", "中文单位", "维度", "换算基数", "填报防错提示"])
    for c in range(1, 6):
        cover_styles[(r_u_hdr, c)] = 3
    for u in dictionary["units"]:
        r_cur = len(cover_rows) + 1
        cover_rows.append([u["code"], u["label_cn"], u["dimension"], u["to_base_multiplier"], u["warning_hint"]])
        if u["code"] == "CNY_WAN":
            for c in range(1, 6):
                cover_styles[(r_cur, c)] = 4
    cover_rows.append([])
    cover_rows.append(["全局跨字段校验红线（交回后数据体检将自动核查）", "", "", "", ""])
    r_r_hdr = len(cover_rows) + 1
    cover_rows.append(["规则编码", "规则名称", "严重等级", "判定表达式", "修正建议"])
    for c in range(1, 6):
        cover_styles[(r_r_hdr, c)] = 3
    for cr in dictionary["cross_rules"]:
        if cr["template_scope"] in ("both", mode) and cr.get("enabled", True):
            cover_rows.append([cr["id"], cr["name_cn"], cr["severity"], cr["expression_desc"], cr["remediation_hint"]])

    builder.add_sheet("00_填表分工与填写说明", cover_rows, col_widths=[28, 30, 26, 20, 56], style_overrides=cover_styles)

    # 准备隐藏枚举页 _enums 的列位置映射
    enum_ids_sorted = sorted(enums_by_id.keys())
    enum_col_ranges: dict[str, str] = {}
    max_enum_len = max((len(enums_by_id[eid]["values"]) for eid in enum_ids_sorted), default=1)
    enum_rows: list[list[Any]] = [[eid for eid in enum_ids_sorted]]
    for row_i in range(max_enum_len):
        row_vals = []
        for c_i, eid in enumerate(enum_ids_sorted, start=1):
            vals = enums_by_id[eid]["values"]
            row_vals.append(vals[row_i]["code"] if row_i < len(vals) else "")
        enum_rows.append(row_vals)
    for c_i, eid in enumerate(enum_ids_sorted, start=1):
        col_let = _excel_col_letter(c_i)
        n_vals = len(enums_by_id[eid]["values"])
        enum_col_ranges[eid] = f"'_enums'!${col_let}$2:${col_let}${1 + max(1, n_vals)}"

    # 生成各个业务输入表 Sheet
    for obj in input_objs:
        oid = obj["id"]
        f_list = fields_by_obj.get(oid, [])
        row1 = [f["field_name"] for f in f_list]
        row2 = []
        row3 = []
        widths = []
        styles: dict[tuple[int, int], int] = {}
        dvs: list[dict[str, str]] = []

        for c_idx, fm in enumerate(f_list, start=1):
            uc = fm["unit_code"]
            u_lbl = units_by_code[uc]["label_cn"] if uc in units_by_code else uc
            req_tag = "必填" if fm["required"] else "选填"
            unit_tag = f"[{u_lbl}]" if uc != "NONE" else ""
            row2.append(f"{fm['display_name_cn']} {unit_tag} ({req_tag})".strip())

            hint = fm["business_meaning"]
            if fm.get("example_value"):
                hint += f" | 示例: {fm['example_value']}"
            row3.append(hint)
            widths.append(max(16.0, min(38.0, len(fm["field_name"]) + 6.0)))

            styles[(1, c_idx)] = 2
            styles[(2, c_idx)] = 4 if uc == "CNY_WAN" else 3
            styles[(3, c_idx)] = 5

            er = fm.get("enum_ref")
            if er and er in enum_col_ranges:
                col_let = _excel_col_letter(c_idx)
                dvs.append({"sqref": f"{col_let}4:{col_let}500", "formula1": enum_col_ranges[er]})

        sheet_rows: list[list[Any]] = [row1, row2, row3]
        src_csv = REPO_ROOT / obj["relative_path"]
        if include_sample and src_csv.exists():
            df = pd.read_csv(src_csv, dtype=str, keep_default_na=False)
            for _, dr in df.iterrows():
                r_vals: list[Any] = []
                for fm in f_list:
                    raw_s = str(dr.get(fm["field_name"], "")).strip()
                    if raw_s != "" and fm["data_type"] in ("integer", "float", "boolean_01"):
                        try:
                            fv = float(raw_s)
                            r_vals.append(int(round(fv)) if fm["data_type"] in ("integer", "boolean_01") else fv)
                            continue
                        except ValueError:
                            pass
                    r_vals.append(raw_s)
                sheet_rows.append(r_vals)
        else:
            # 空白模板模式下：若是 policy_kv 表仍预填参数键以便用户填参数值
            if obj["object_kind"] == "policy_kv" and src_csv.exists():
                df = pd.read_csv(src_csv, dtype=str, keep_default_na=False)
                for _, dr in df.iterrows():
                    sheet_rows.append([dr.get("param_key", ""), "", dr.get("unit_or_enum", ""), dr.get("description", "")])

        builder.add_sheet(
            obj["name"],
            sheet_rows,
            col_widths=widths,
            style_overrides=styles,
            freeze_rows=3,
            hidden=False,
            data_validations=dvs,
        )

    # 隐藏页 _enums 放最后
    builder.add_sheet("_enums", enum_rows, col_widths=[24.0] * len(enum_ids_sorted), hidden=True)

    xlsx_bytes = builder.build_bytes()
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(xlsx_bytes)
    return xlsx_bytes


# ---------------------------------------------------------------------------
# 3. 单文件离线自包含 HTML 导出 (docs/data_dictionary.html)
# ---------------------------------------------------------------------------
def export_offline_html(
    out_path: Optional[str | Path] = None,
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
) -> str:
    """生成零外部资源链接、内嵌全部字典与变更履历的单页交互 HTML（只读阅览版）。"""
    store = DictionaryStore(schema_dir)
    dictionary = store.load_dictionary()
    changelog = store.read_changelog()

    payload_json = json.dumps({"dictionary": dictionary, "changelog": changelog}, ensure_ascii=False).replace("</", "<\\/")
    graph_js_path = Path(__file__).resolve().parent / "dict_web/graph.js"
    graph_js = graph_js_path.read_text(encoding="utf-8").replace("</", "<\\/")
    title = html.escape(dictionary.get("project_name", "DDMRP 数据字典"))

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{title} — 离线数据字典</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --border:#e2e8f0; --text:#0f172a; --muted:#64748b; --primary:#1d4ed8; --wan-bg:#fef2f2; --wan-fg:#b91c1c; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:"Microsoft YaHei","PingFang SC",sans-serif; background:var(--bg); color:var(--text); font-size:14px; }}
  header {{ background:#0f172a; color:#fff; padding:14px 24px; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; }}
  header h1 {{ margin:0; font-size:18px; }}
  .stats {{ display:flex; gap:14px; font-size:13px; color:#cbd5e1; }}
  .stats span b {{ color:#fff; font-size:15px; }}
  .tabs {{ display:flex; gap:8px; padding:10px 24px; background:#fff; border-bottom:1px solid var(--border); }}
  .tab {{ padding:7px 14px; border:1px solid var(--border); border-radius:6px; cursor:pointer; background:#fff; font-weight:600; }}
  .tab.active {{ background:var(--primary); color:#fff; border-color:var(--primary); }}
  .wrap {{ padding:16px 24px; }}
  .grid3 {{ display:grid; grid-template-columns:260px 1fr 400px; gap:14px; align-items:start; }}
  .panel {{ background:var(--card); border:1px solid var(--border); border-radius:8px; padding:14px; max-height:calc(100vh - 170px); overflow:auto; }}
  .obj-item {{ padding:7px 10px; border-radius:6px; cursor:pointer; margin-bottom:4px; display:flex; justify-content:space-between; }}
  .obj-item:hover {{ background:#eff6ff; }}
  .obj-item.active {{ background:#dbeafe; font-weight:600; color:var(--primary); }}
  .filters {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:10px; }}
  input, select {{ padding:6px 10px; border:1px solid var(--border); border-radius:6px; font-size:13px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ background:#f1f5f9; position:sticky; top:0; }}
  tr.row-click {{ cursor:pointer; }}
  tr.row-click:hover {{ background:#f8fafc; }}
  tr.row-click.active {{ background:#eff6ff; }}
  .badge {{ display:inline-block; padding:2px 7px; border-radius:999px; font-size:11px; font-weight:600; }}
  .badge-solver {{ background:#dcfce7; color:#166534; }}
  .badge-prep {{ background:#dbeafe; color:#1e40af; }}
  .badge-des {{ background:#ede9fe; color:#5b21b6; }}
  .badge-audit {{ background:#f1f5f9; color:#334155; }}
  .badge-unused {{ background:#fef3c7; color:#92400e; }}
  .badge-wan {{ background:var(--wan-bg); color:var(--wan-fg); border:1px solid #fecaca; }}
  .badge-warn {{ background:#fef3c7; color:#92400e; }}
  .badge-err {{ background:#fee2e2; color:#991b1b; }}
  .sec-title {{ font-weight:700; margin:14px 0 6px; padding-bottom:4px; border-bottom:1px solid var(--border); color:#1e3a8a; }}
  .kv {{ display:grid; grid-template-columns:110px 1fr; gap:6px 10px; font-size:13px; }}
  .kv .k {{ color:var(--muted); }}
  .link-chip {{ display:inline-block; margin:2px 4px 2px 0; padding:2px 8px; background:#eff6ff; color:#1d4ed8; border-radius:4px; cursor:pointer; font-size:12px; }}
  .rule-card {{ border:1px solid var(--border); border-radius:8px; padding:10px 12px; margin-bottom:8px; background:#fff; }}
  .hidden {{ display:none !important; }}
  .panel-head {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; margin-bottom:10px; }}
  .panel-head h3 {{ margin:0; font-size:15px; }}
  .btn {{ padding:6px 12px; border-radius:6px; border:1px solid var(--border); cursor:pointer; font-size:13px; font-weight:600; }}
  .btn-sm {{ padding:4px 9px; font-size:12px; }}
  .btn-primary {{ background:var(--primary); color:#fff; border-color:var(--primary); }}
  .btn-light {{ background:#fff; color:var(--text); }}
  .filter-bar {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:10px; align-items:center; }}
  .lineage-mode-bar {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px; }}
  .graph-stack {{ display:flex; flex-direction:column; gap:14px; }}
  .graph-panel {{ max-height:none; overflow:visible; padding:14px 16px; }}
  .graph-sub {{ font-size:12px; color:var(--muted); display:block; margin-top:2px; }}
  .graph-toolbar {{ display:flex; gap:6px; flex-wrap:wrap; }}
  .graph-examples {{ display:flex; flex-wrap:wrap; gap:6px; align-items:center; margin-bottom:8px; }}
  .ex-label {{ font-size:12px; color:var(--muted); font-weight:600; }}
  .graph-legend {{ display:flex; flex-wrap:wrap; gap:14px; align-items:center; font-size:12px; color:#475569; margin-bottom:8px; }}
  .graph-legend span {{ display:inline-flex; align-items:center; gap:5px; }}
  .lg-line {{ display:inline-block; width:22px; height:0; border-top:2px solid #64748b; }}
  .lg-dash {{ border-top:2px dashed #7c3aed; }}
  .lg-box {{ display:inline-block; width:16px; height:11px; border-radius:3px; }}
  .lg-ref {{ background:#fffbeb; border:1.5px dashed #d97706; }}
  .lg-dot {{ display:inline-block; width:10px; height:10px; border-radius:3px; }}
  .svg-scroll-wrap {{ border:1px solid var(--border); border-radius:8px; background:#fcfdff; overflow:auto; max-height:540px; padding:6px; }}
  .ddmrp-svg-canvas {{ display:block; min-width:100%; }}
  .graph-info-card {{ margin-top:10px; border:1px solid var(--border); border-radius:8px; padding:10px 12px; background:#f8fafc; }}
  .graph-info-head {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:8px; margin-bottom:5px; }}
  .graph-info-meta {{ font-size:12.2px; color:#475569; margin-bottom:4px; }}
  .graph-info-desc {{ font-size:12.8px; color:#0f172a; margin-bottom:4px; }}
  .graph-info-links {{ font-size:12px; color:#334155; }}
  .impact-btn-pair {{ display:flex; gap:6px; flex-wrap:wrap; }}
  .muted-code {{ font-size:11.5px; color:#64748b; }}
  .b-solver {{ background:#dcfce7; color:#166534; }}
  .b-prep {{ background:#dbeafe; color:#1e40af; }}
  .b-des {{ background:#ede9fe; color:#5b21b6; }}
  .b-audit {{ background:#f1f5f9; color:#334155; }}
  .b-unused {{ background:#fef3c7; color:#92400e; }}
  .b-wan {{ background:var(--wan-bg); color:var(--wan-fg); border:1px solid #fecaca; }}
  .b-ok {{ background:#dcfce7; color:#15803d; }}
  .b-warn {{ background:#fef3c7; color:#92400e; }}
  @media (max-width:1100px) {{ .grid3 {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<header>
  <div>
    <h1>{title} — 离线数据字典</h1>
    <div style="font-size:12px;color:#94a3b8">只读离线版 · 版本 v<span id="hdrVer"></span> · 更新时间 <span id="hdrTs"></span></div>
  </div>
  <div class="stats">
    <span>对象表：<b id="stObj">0</b></span>
    <span>有效字段：<b id="stFld">0</b></span>
    <span>参与计算：<b id="stCalc">0</b></span>
    <span>变更记录：<b id="stLog">0</b></span>
  </div>
</header>
<div class="tabs">
  <button class="tab active" onclick="switchTab('catalog', this)">字段目录与表7策略</button>
  <button class="tab" onclick="switchTab('lineage', this)">关系与血缘</button>
  <button class="tab" onclick="switchTab('rules', this)">全部策略参数与跨表规则</button>
  <button class="tab" onclick="switchTab('history', this)">变更履历</button>
</div>
<div class="wrap">
  <div id="view-catalog" class="grid3">
    <div class="panel">
      <div style="margin-bottom:8px;">
        <select id="scopeSel" style="width:100%" onchange="onOfflineScopeChange()">
          <option value="all">全部模板范围</option>
          <option value="aerospace">商业航天双战略模板</option>
          <option value="generic">通用制造基线模板</option>
          <option value="both">跨模板通用与衍生</option>
        </select>
      </div>
      <div id="treeBox"></div>
    </div>
    <div class="panel">
      <div class="filters">
        <input id="qInput" placeholder="搜索列名/中文名/含义/公式/部门..." style="flex:1;min-width:180px" oninput="renderFieldTable()"/>
        <select id="roleSel" onchange="renderFieldTable()">
          <option value="all">全部模型作用</option>
          <option value="solver_constraint">直接参与求解</option>
          <option value="preprocess_derived">参与前置换算</option>
          <option value="des_param">参与排队仿真</option>
          <option value="report_audit">仅报表与审计</option>
          <option value="reserved_unused">预留暂未消费</option>
        </select>
        <select id="unitSel" onchange="renderFieldTable()">
          <option value="all">全部单位</option>
        </select>
      </div>
      <table>
        <thead><tr><th>字段名</th><th>中文名与含义</th><th>单位</th><th>模型作用</th><th>负责部门</th><th>状态/版本</th></tr></thead>
        <tbody id="fldBody"></tbody>
      </table>
      <div id="policyBox" class="hidden" style="margin-top:16px">
        <div class="sec-title">本表内置全局策略参数（点击行查看详细口径与消费模块）</div>
        <table>
          <thead><tr><th>策略键名</th><th>中文名与含义</th><th>默认值</th><th>单位</th><th>模型作用</th></tr></thead>
          <tbody id="polBody"></tbody>
        </table>
      </div>
    </div>
    <div class="panel" id="detailBox"><div style="color:var(--muted)">点击左侧任意字段或策略参数查看详细定义、关联校验规则、公式血缘与历史变更。</div></div>
  </div>
  <div id="view-lineage" class="panel hidden" style="max-height:none"></div>
  <div id="view-rules" class="panel hidden" style="max-height:none"></div>
  <div id="view-history" class="panel hidden" style="max-height:none"></div>
</div>
<script>
{graph_js}
</script>
<script>
const BOOT = {payload_json};
const DICT = BOOT.dictionary;
const LOGS = BOOT.changelog || [];
const UNITS = Object.fromEntries(DICT.units.map(u => [u.code, u]));
const ENUMS = Object.fromEntries(DICT.enums.map(e => [e.id, e]));
const OBJS = Object.fromEntries(DICT.objects.map(o => [o.id, o]));
const FLDS = Object.fromEntries(DICT.fields.map(f => [f.id, f]));
const POLS = Object.fromEntries((DICT.policy_params || []).map(p => [p.id, p]));
let curObjId = null, curFieldId = null, curPolicyId = null;

const ROLE_LBL = {{
  solver_constraint: ['直接参与求解', 'badge-solver'],
  preprocess_derived: ['参与前置换算', 'badge-prep'],
  des_param: ['排队仿真参数', 'badge-des'],
  report_audit: ['仅报表与审计', 'badge-audit'],
  reserved_unused: ['预留暂未消费', 'badge-unused'],
}};

function esc(s) {{ return String(s ?? '').replace(/[&<>"']/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[m])); }}

function init() {{
  document.getElementById('hdrVer').textContent = DICT.dictionary_version;
  document.getElementById('hdrTs').textContent = DICT.updated_at;
  const activeF = DICT.fields.filter(f => f.status === 'active');
  const calcSet = new Set(['solver_constraint','preprocess_derived','des_param']);
  document.getElementById('stObj').textContent = DICT.objects.length;
  document.getElementById('stFld').textContent = activeF.length;
  document.getElementById('stCalc').textContent = activeF.filter(f => calcSet.has(f.implementation_role)).length;
  document.getElementById('stLog').textContent = LOGS.length;
  const uSel = document.getElementById('unitSel');
  uSel.innerHTML = '<option value="all">全部单位</option>' + DICT.units.map(u => `<option value="${{esc(u.code)}}">${{u.code==='CNY_WAN'?'⚠️ ':''}}${{esc(u.label_cn)}} (${{esc(u.code)}})</option>`).join('');
  renderTree();
  renderFieldTable();
  renderLineage();
  renderRulesView();
  renderHistory();
}}

function onOfflineScopeChange() {{
  renderTree();
  renderFieldTable();
  renderRulesView();
}}

function switchTab(id, btn) {{
  document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
  if (btn) btn.classList.add('active');
  else document.querySelectorAll('.tab').forEach(b => {{ if ((b.getAttribute('onclick')||'').includes("'"+id+"'")) b.classList.add('active'); }});
  ['catalog','lineage','rules','history'].forEach(v => document.getElementById('view-'+v).classList.toggle('hidden', v !== id));
}}

function renderTree() {{
  const sc = document.getElementById('scopeSel').value;
  const box = document.getElementById('treeBox');
  const cntByObj = {{}};
  DICT.fields.forEach(f => {{ cntByObj[f.object_id] = (cntByObj[f.object_id] || 0) + 1; }});
  let htmlStr = `<div class="obj-item ${{curObjId===null?'active':''}}" onclick="selectObj(null)"><span>全部表对象</span><span>${{DICT.fields.length}}</span></div>`;
  DICT.domains.slice().sort((a,b)=>a.order-b.order).forEach(dom => {{
    const objs = DICT.objects.filter(o => o.domain_id===dom.id && (sc==='all' || o.template_scope===sc || o.template_scope==='both'));
    if (!objs.length) return;
    htmlStr += `<div class="sec-title">${{esc(dom.name)}}</div>`;
    objs.forEach(o => {{
      htmlStr += `<div class="obj-item ${{curObjId===o.id?'active':''}}" onclick="selectObj('${{o.id}}')"><span>${{esc(o.display_name_cn)}}</span><span>${{cntByObj[o.id]||0}}</span></div>`;
    }});
  }});
  box.innerHTML = htmlStr;
}}

function selectObj(oid) {{ curObjId = oid; renderTree(); renderFieldTable(); }}

function renderFieldTable() {{
  const q = document.getElementById('qInput').value.trim().toLowerCase();
  const r = document.getElementById('roleSel').value;
  const u = document.getElementById('unitSel').value;
  const sc = document.getElementById('scopeSel').value;
  const rows = DICT.fields.filter(f => {{
    const o = OBJS[f.object_id];
    if (sc !== 'all' && o && o.template_scope !== sc && o.template_scope !== 'both') return false;
    if (curObjId && f.object_id !== curObjId) return false;
    if (r !== 'all' && f.implementation_role !== r) return false;
    if (u !== 'all' && f.unit_code !== u) return false;
    if (q) {{
      const hay = [f.field_name, f.display_name_cn, f.business_meaning, f.detailed_explanation, f.owner_dept, f.math_symbol].join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});
  document.getElementById('fldBody').innerHTML = rows.map(f => {{
    const rl = ROLE_LBL[f.implementation_role] || [f.implementation_role, 'badge-audit'];
    const uObj = UNITS[f.unit_code];
    const uLbl = uObj ? uObj.label_cn : f.unit_code;
    const uCls = f.unit_code === 'CNY_WAN' ? 'badge badge-wan' : '';
    const reqDot = f.required ? '<span style="color:#dc2626">*</span>' : '';
    return `<tr class="row-click ${{curFieldId===f.id?'active':''}}" onclick="selectField('${{f.id}}')">
      <td><b>${{esc(f.field_name)}}</b>${{reqDot}}<div style="font-size:11px;color:#64748b">${{esc((OBJS[f.object_id]||{{}}).name)}}</div></td>
      <td><b>${{esc(f.display_name_cn)}}</b><div style="font-size:12px;color:#475569">${{esc(f.business_meaning)}}</div></td>
      <td><span class="${{uCls}}">${{esc(uLbl)}}</span></td>
      <td><span class="badge ${{rl[1]}}">${{rl[0]}}</span></td>
      <td>${{esc(f.owner_dept)}}</td>
      <td>${{esc(f.status)}}<div style="font-size:11px;color:#64748b">v${{esc(f.version)}}</div></td>
    </tr>`;
  }}).join('') || '<tr><td colspan="6" style="color:#64748b">无匹配字段</td></tr>';

  // 若选中表 7 (policy_kv) 或搜索命中策略参数，渲染策略配置明细表
  const pBox = document.getElementById('policyBox');
  const pBody = document.getElementById('polBody');
  const curIsPolicy = curObjId && OBJS[curObjId] && OBJS[curObjId].object_kind === 'policy_kv';
  const polRows = (DICT.policy_params || []).filter(p => {{
    if (curObjId && p.object_id !== curObjId) return false;
    if (sc !== 'all' && p.template_scope !== sc && p.template_scope !== 'both') return false;
    if (r !== 'all' && p.implementation_role !== r) return false;
    if (u !== 'all' && p.unit_code !== u) return false;
    if (q) {{
      const s = [p.param_key, p.display_name_cn, p.business_meaning, p.detailed_explanation, p.default_value].join(' ').toLowerCase();
      if (!s.includes(q)) return false;
    }}
    return curIsPolicy || Boolean(q);
  }});
  if (curIsPolicy || (q && polRows.length)) {{
    pBox.classList.remove('hidden');
    pBody.innerHTML = polRows.map(p => {{
      const rl = ROLE_LBL[p.implementation_role] || [p.implementation_role, 'badge-audit'];
      const uLbl = (UNITS[p.unit_code] || {{}}).label_cn || p.unit_code;
      return `<tr class="row-click ${{curPolicyId===p.id?'active':''}}" onclick="selectPolicy('${{p.id}}')">
        <td><code>${{esc(p.param_key)}}</code></td>
        <td><b>${{esc(p.display_name_cn)}}</b><div style="font-size:12px;color:#475569">${{esc(p.business_meaning)}}</div></td>
        <td><code>${{esc(p.default_value || '(留空)')}}</code></td>
        <td>${{esc(uLbl)}}</td>
        <td><span class="badge ${{rl[1]}}">${{rl[0]}}</span></td>
      </tr>`;
    }}).join('') || '<tr><td colspan="5" style="color:#64748b">当前筛选条件下无匹配策略参数</td></tr>';
  }} else {{
    pBox.classList.add('hidden');
  }}
}}

function selectPolicy(pid) {{
  curPolicyId = pid;
  curFieldId = null;
  renderFieldTable();
  const p = POLS[pid];
  if (!p) return;
  const uObj = UNITS[p.unit_code] || {{}};
  const rl = ROLE_LBL[p.implementation_role] || [p.implementation_role, 'badge-audit'];
  const enumHtml = (p.enum_ref && ENUMS[p.enum_ref])
    ? ENUMS[p.enum_ref].values.map(v => `<div><code>${{esc(v.code)}}</code>：${{esc(v.label_cn)}}（${{esc(v.description)}}）</div>`).join('')
    : '无';
  const myLogs = LOGS.filter(l => l.entity_id === pid);
  const logHtml = myLogs.length ? myLogs.map(l => `<div style="margin-bottom:6px;padding:6px;background:#f8fafc;border-radius:4px"><div><b>${{esc(l.actor)}}</b> · ${{esc(l.timestamp)}} · ${{esc(l.change_reason)}}</div></div>`).join('') : '<div style="color:#64748b">暂无单条参数修改记录</div>';
  document.getElementById('detailBox').innerHTML = `
    <h3 style="margin:0 0 6px">${{esc(p.display_name_cn)}} <small style="color:#64748b"><code>${{esc(p.param_key)}}</code></small></h3>
    <div class="sec-title">1. 策略业务含义与填报口径</div>
    <div class="kv">
      <div class="k">所属配置表</div><div>${{esc((OBJS[p.object_id]||{{}}).display_name_cn)}}</div>
      <div class="k">一句话含义</div><div>${{esc(p.business_meaning)}}</div>
      <div class="k">详细说明</div><div>${{esc(p.detailed_explanation)}}</div>
      <div class="k">适用范围</div><div>${{esc(p.template_scope)}}</div>
    </div>
    <div class="sec-title">2. 类型、单位与默认值</div>
    <div class="kv">
      <div class="k">类型 / 默认值</div><div>${{esc(p.data_type)}} / <code>${{esc(p.default_value || '(留空)')}}</code></div>
      <div class="k">受控单位</div><div>${{esc(uObj.label_cn||p.unit_code)}} (${{esc(p.unit_code)}})</div>
      <div class="k">数值边界</div><div>min=${{p.min_value??'-'}}, max=${{p.max_value??'-'}}</div>
      <div class="k">可选枚举</div><div>${{enumHtml}}</div>
    </div>
    <div class="sec-title">3. 模型消费与代码作用</div>
    <div class="kv">
      <div class="k">模型角色</div><div><span class="badge ${{rl[1]}}">${{rl[0]}}</span></div>
      <div class="k">消费模块</div><div>${{esc((p.consumed_by||[]).join(', ') || '当前代码未消费')}}</div>
      <div class="k">状态 / 版本</div><div>${{esc(p.status)}} / v${{esc(p.version)}}</div>
    </div>
    <div class="sec-title">4. 本参数变更记录</div>
    ${{logHtml}}
  `;
}}

function selectField(fid) {{
  curFieldId = fid;
  curPolicyId = null;
  renderFieldTable();
  const f = FLDS[fid];
  if (!f) return;
  const uObj = UNITS[f.unit_code] || {{}};
  const rl = ROLE_LBL[f.implementation_role] || [f.implementation_role, 'badge-audit'];
  const enumHtml = (f.enum_ref && ENUMS[f.enum_ref])
    ? ENUMS[f.enum_ref].values.map(v => `<div><code>${{esc(v.code)}}</code>：${{esc(v.label_cn)}}（${{esc(v.description)}}）</div>`).join('')
    : '无';
  const relRules = (DICT.cross_rules || []).filter(cr => (cr.target_fields||[]).includes(f.field_name) || (cr.target_objects||[]).includes(f.object_id));
  const rulesHtml = relRules.length
    ? relRules.map(cr => `<div style="margin-bottom:4px"><span class="badge ${{cr.severity==='ERROR'?'badge-err':'badge-warn'}}">${{esc(cr.severity)}}</span> <b>${{esc(cr.name_cn)}}</b>（<code>${{esc(cr.id)}}</code>）：${{esc(cr.expression_desc)}}</div>`).join('')
    : '无特定跨表红线';
  const ups = (f.upstream_field_ids||[]).map(uid => `<span class="link-chip" onclick="jumpField('${{uid}}')">${{esc((FLDS[uid]||{{}}).field_name||uid)}}</span>`).join('') || '原始输入';
  const myLogs = LOGS.filter(l => l.entity_id === fid);
  const logHtml = myLogs.length ? myLogs.map(l => `<div style="margin-bottom:6px;padding:6px;background:#f8fafc;border-radius:4px"><div><b>${{esc(l.actor)}}</b> · ${{esc(l.timestamp)}} · ${{esc(l.change_reason)}}</div></div>`).join('') : '<div style="color:#64748b">暂无单字段修改记录</div>';
  document.getElementById('detailBox').innerHTML = `
    <h3 style="margin:0 0 6px">${{esc(f.display_name_cn)}} <small style="color:#64748b">${{esc(f.field_name)}}</small></h3>
    ${{f.unit_code==='CNY_WAN' ? '<div class="badge badge-wan" style="margin-bottom:8px">⚠️ 单位为【万元】，非元！</div>':''}}
    <div class="sec-title">1. 业务含义与填报避坑</div>
    <div class="kv">
      <div class="k">所属表</div><div>${{esc((OBJS[f.object_id]||{{}}).display_name_cn)}}</div>
      <div class="k">一句话含义</div><div>${{esc(f.business_meaning)}}</div>
      <div class="k">详细口径</div><div>${{esc(f.detailed_explanation)}}</div>
      <div class="k">负责部门</div><div>${{esc(f.owner_dept)}}</div>
      <div class="k">ERP/PLM来源</div><div>${{esc(f.erp_plm_source||'待补充')}}</div>
    </div>
    <div class="sec-title">2. 类型、单位与规则</div>
    <div class="kv">
      <div class="k">类型 / 必填</div><div>${{esc(f.data_type)}} / ${{f.required?'必填':'选填'}} (${{f.nullable?'可留空':'不可空'}})</div>
      <div class="k">受控单位</div><div>${{esc(uObj.label_cn||f.unit_code)}} (${{esc(f.unit_code)}})</div>
      <div class="k">取值范围</div><div>min=${{f.min_value??'-'}}, max=${{f.max_value??'-'}}, 默认=${{esc(f.default_value||'-')}}</div>
      <div class="k">典型示例</div><div><code>${{esc(f.example_value||'-')}}</code></div>
      <div class="k">枚举值解释</div><div>${{enumHtml}}</div>
      <div class="k">关联跨表规则</div><div>${{rulesHtml}}</div>
    </div>
    <div class="sec-title" style="display:flex;justify-content:space-between;align-items:center">
      <span>3. 模型作用与血缘</span>
      <button class="btn btn-sm btn-light" onclick="offOpenImpact('${{f.id}}')">在影响图中查看</button>
    </div>
    <div class="kv">
      <div class="k">模型角色</div><div><span class="badge ${{rl[1]}}">${{rl[0]}}</span></div>
      <div class="k">消费模块</div><div>${{esc((f.consumed_by||[]).join(', ') || '当前代码未消费')}}</div>
      <div class="k">数学符号</div><div><code>${{esc(f.math_symbol||'-')}}</code></div>
      <div class="k">计算公式</div><div><code>${{esc(f.calculation_formula||'-')}}</code></div>
      <div class="k">上游依赖</div><div>${{ups}}</div>
    </div>
    <div class="sec-title">4. 本字段变更记录</div>
    ${{logHtml}}
  `;
}}

function jumpField(fid) {{
  const f = FLDS[fid];
  if (!f) return;
  switchTab('catalog');
  document.getElementById('scopeSel').value = 'all';
  document.getElementById('qInput').value = '';
  document.getElementById('roleSel').value = 'all';
  document.getElementById('unitSel').value = 'all';
  curObjId = f.object_id;
  renderTree();
  selectField(fid);
}}

function renderRulesView() {{
  const sc = document.getElementById('scopeSel').value;
  const pols = (DICT.policy_params || []).filter(p => sc === 'all' || p.template_scope === sc || p.template_scope === 'both');
  const rules = (DICT.cross_rules || []).filter(r => sc === 'all' || r.template_scope === sc || r.template_scope === 'both');
  const polHtml = pols.map(p => {{
    const rl = ROLE_LBL[p.implementation_role] || [p.implementation_role, 'badge-audit'];
    const uLbl = (UNITS[p.unit_code] || {{}}).label_cn || p.unit_code;
    return `<tr class="row-click" onclick="switchTab('catalog');curObjId='${{p.object_id}}';renderTree();selectPolicy('${{p.id}}');">
      <td><code>${{esc(p.param_key)}}</code><div style="font-size:11px;color:#64748b">${{esc((OBJS[p.object_id]||{{}}).display_name_cn)}}</div></td>
      <td><b>${{esc(p.display_name_cn)}}</b><div style="font-size:12px;color:#475569">${{esc(p.business_meaning)}}</div><div style="font-size:11.5px;color:#64748b">${{esc(p.detailed_explanation)}}</div></td>
      <td><code>${{esc(p.default_value||'(留空)')}}</code></td>
      <td>${{esc(uLbl)}}</td>
      <td><span class="badge ${{rl[1]}}">${{rl[0]}}</span></td>
      <td><code>${{esc((p.consumed_by||[]).join(', ')||'未消费')}}</code></td>
    </tr>`;
  }}).join('');
  const ruleHtml = rules.map(r => `<div class="rule-card">
    <div><span class="badge ${{r.severity==='ERROR'?'badge-err':'badge-warn'}}">${{esc(r.severity)}}</span> <b>${{esc(r.name_cn)}}</b> (<code>${{esc(r.id)}}</code> · 适用: ${{esc(r.template_scope)}})</div>
    <div style="margin-top:4px">${{esc(r.expression_desc)}}</div>
    <div style="margin-top:4px;font-size:12px;color:#475569">涉及表：<code>${{esc((r.target_objects||[]).join(', '))}}</code> · 涉及列：<code>${{esc((r.target_fields||[]).join(', '))}}</code></div>
    <div style="margin-top:4px;font-size:12px;color:#1e40af">排查建议：${{esc(r.remediation_hint)}}</div>
  </div>`).join('');
  document.getElementById('view-rules').innerHTML = `<h3>全局策略参数总览（共 ${{pols.length}} 项）</h3><table><thead><tr><th>策略键名</th><th>中文名与详细说明</th><th>默认值</th><th>单位</th><th>模型作用</th><th>消费模块</th></tr></thead><tbody>${{polHtml}}</tbody></table><h3 style="margin-top:20px">跨表 / 跨字段校验红线（共 ${{rules.length}} 条）</h3>${{ruleHtml}}`;
}}

let offLineageMode = 'graph';
let offGraphCtrl = null;

function offJumpObj(oid) {{
  if (!OBJS[oid]) return;
  switchTab('catalog');
  document.getElementById('scopeSel').value = 'all';
  document.getElementById('qInput').value = '';
  document.getElementById('roleSel').value = 'all';
  document.getElementById('unitSel').value = 'all';
  curObjId = oid;
  curFieldId = null;
  curPolicyId = null;
  renderTree();
  renderFieldTable();
}}

function offSwitchLineageMode(mode) {{
  offLineageMode = mode === 'list' ? 'list' : 'graph';
  const gHost = document.getElementById('offLineageGraphHost');
  const lBox = document.getElementById('offLineageListBox');
  const bG = document.getElementById('offBtnGraphMode');
  const bL = document.getElementById('offBtnListMode');
  if (gHost) gHost.classList.toggle('hidden', offLineageMode !== 'graph');
  if (lBox) lBox.classList.toggle('hidden', offLineageMode !== 'list');
  if (bG) {{
    bG.classList.toggle('btn-primary', offLineageMode === 'graph');
    bG.classList.toggle('btn-light', offLineageMode !== 'graph');
  }}
  if (bL) {{
    bL.classList.toggle('btn-primary', offLineageMode === 'list');
    bL.classList.toggle('btn-light', offLineageMode !== 'list');
  }}
}}

function offOpenImpact(fid) {{
  if (!FLDS[fid]) return;
  switchTab('lineage');
  offSwitchLineageMode('graph');
  if (offGraphCtrl && offGraphCtrl.setImpactCenter) {{
    offGraphCtrl.setImpactCenter(fid, 'both');
  }}
}}

function renderLineage() {{
  const fks = DICT.fields.filter(f => f.foreign_key).map(f => `<li><b>${{esc((OBJS[f.object_id]||{{}}).name)}}.${{esc(f.field_name)}}</b> → <b>${{esc((OBJS[f.foreign_key.object_id]||{{}}).name)}}.${{esc(f.foreign_key.field_name)}}</b>（${{esc(f.display_name_cn)}}）</li>`).join('');
  const outs = DICT.fields.filter(f => f.object_id.startsWith('out.') && (f.upstream_field_ids||[]).length).map(f => {{
    const ups = f.upstream_field_ids.map(u => `<span class="link-chip" onclick="jumpField('${{u}}')">${{esc((FLDS[u]||{{}}).display_name_cn||u)}}</span>`).join('');
    return `<tr><td><b>${{esc((OBJS[f.object_id]||{{}}).display_name_cn)}}</b></td><td><span class="link-chip" onclick="jumpField('${{f.id}}')">${{esc(f.field_name)}}</span></td><td><code>${{esc(f.calculation_formula||'-')}}</code></td><td>${{ups}}</td></tr>`;
  }}).join('');
  document.getElementById('view-lineage').innerHTML = `
    <div class="panel lineage-mode-bar" style="max-height:none">
      <div>
        <b>视图展示模式：</b>
        <button id="offBtnGraphMode" class="btn btn-sm btn-primary" onclick="offSwitchLineageMode('graph')">局部图模式（默认）</button>
        <button id="offBtnListMode" class="btn btn-sm btn-light" onclick="offSwitchLineageMode('list')">列表模式</button>
      </div>
      <span class="graph-sub">点击局部图节点看详情，双击追踪上下游或跳转到表字段；需批量复制文本时可切回列表模式</span>
    </div>
    <div id="offLineageGraphHost"></div>
    <div id="offLineageListBox" class="hidden">
      <h3>表间外键关联</h3><ul>${{fks}}</ul>
      <h3>输出账单指标溯源</h3><table><thead><tr><th>输出表</th><th>账单指标</th><th>计算公式</th><th>上游依赖（点击跳详情）</th></tr></thead><tbody>${{outs}}</tbody></table>
    </div>
  `;
  if (window.DDMRPGraph) {{
    offGraphCtrl = window.DDMRPGraph.mountLineageGraphs(document.getElementById('offLineageGraphHost'), DICT, {{
      onJumpObject: offJumpObj,
      onJumpField: jumpField,
    }});
  }}
  offSwitchLineageMode(offLineageMode);
}}

function renderHistory() {{
  const rows = LOGS.map(l => {{
    const diffHtml = Object.entries(l.diff||{{}}).map(([k,v]) => `<div><code>${{esc(k)}}</code>: ${{esc(JSON.stringify(v.before))}} → <b>${{esc(JSON.stringify(v.after))}}</b></div>`).join('');
    return `<tr><td>${{esc(l.timestamp)}}</td><td>${{esc(l.actor)}}</td><td>${{esc(l.action)}}</td><td>${{esc(l.entity_label||l.entity_id)}}</td><td>${{l.impacts_code?'⚠️ 是':'否'}}</td><td>${{esc(l.change_reason)}}</td><td>${{diffHtml}}</td></tr>`;
  }}).join('');
  document.getElementById('view-history').innerHTML = `<h3>全局变更履历</h3><table><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th><th>影响代码</th><th>原因</th><th>属性 Diff</th></tr></thead><tbody>${{rows}}</tbody></table>`;
}}

init();
</script>
</body>
</html>
"""
    if out_path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(html_doc, encoding="utf-8")
    return html_doc


def export_standard_json(out_path: Optional[str | Path] = None, schema_dir: str | Path = DEFAULT_SCHEMA_DIR) -> str:
    data = DictionaryStore(schema_dir).load_dictionary()
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_text(text, encoding="utf-8")
    return text


def export_fields_csv(out_path: Optional[str | Path] = None, schema_dir: str | Path = DEFAULT_SCHEMA_DIR) -> str:
    data = DictionaryStore(schema_dir).load_dictionary()
    buf = io.StringIO()
    writer = csv.writer(buf)
    cols = [
        "id", "object_id", "field_name", "display_name_cn", "business_meaning",
        "detailed_explanation", "data_type", "unit_code", "required", "nullable",
        "default_value", "example_value", "min_value", "max_value", "enum_ref",
        "owner_dept", "implementation_role", "calculation_formula", "consumed_by",
        "status", "version",
    ]
    writer.writerow(cols)
    for f in data["fields"]:
        row = []
        for c in cols:
            v = f.get(c)
            if isinstance(v, list):
                row.append(";".join(v))
            elif v is None:
                row.append("")
            else:
                row.append(v)
        writer.writerow(row)
    text = buf.getvalue()
    if out_path:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    return text
