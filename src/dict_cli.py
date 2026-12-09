"""DDMRP 数据字典管理平台统一命令行接口（供人工、CI 与 Agent 无头调用）。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.dict_audit import audit_contract_consistency, audit_dataset_directory
from src.dict_export import (
    export_change_report,
    export_excel_template,
    export_fields_csv,
    export_offline_html,
    export_standard_json,
)
from src.dict_seed import seed_dictionary
from src.dict_store import DEFAULT_SCHEMA_DIR, REPO_ROOT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DDMRP 数据字典管理平台 CLI")
    parser.add_argument("--schema-dir", type=str, default=str(DEFAULT_SCHEMA_DIR), help="字典 schema 目录")
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. seed
    p_seed = sub.add_parser("seed", help="初始化或重建 schema/dictionary.json 与创世变更日志")
    p_seed.add_argument("--force", action="store_true", help="强制从源码与模板重建权威字典")

    # 2. serve
    p_srv = sub.add_parser("serve", help="启动本地 Web 数据字典管理工作台")
    p_srv.add_argument("--host", type=str, default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--open", action="store_true", help="启动后自动打开默认浏览器")

    # 3. audit-contract
    sub.add_parser("audit-contract", help="执行四方契约一致性核对，发现差异返回非零退出码")

    # 4. audit-data
    p_aud = sub.add_parser("audit-data", help="对业务数据目录执行字典体检")
    p_aud.add_argument("--dir", type=str, required=True, help="待体检 CSV 目录")
    p_aud.add_argument("--mode", type=str, default="aerospace", choices=["aerospace", "generic"])
    p_aud.add_argument("--out", type=str, default=None, help="可选：导出体检报告 (.md 或 .csv)")

    # 5. export-html
    p_html = sub.add_parser("export-html", help="生成单文件自包含离线 HTML 阅览版")
    p_html.add_argument("--out", type=str, default=str(REPO_ROOT / "docs/data_dictionary.html"))

    # 6. export-xlsx
    p_xls = sub.add_parser("export-xlsx", help="生成带下拉防错菜单的客户填报 Excel (.xlsx)")
    p_xls.add_argument("--mode", type=str, default="aerospace", choices=["aerospace", "generic"])
    p_xls.add_argument("--out", type=str, default=str(REPO_ROOT / "output/client_aerospace_template.xlsx"))
    p_xls.add_argument("--blank", action="store_true", help="导出空白模板（不含样板数据行）")

    # 7. export-changes
    p_chg = sub.add_parser("export-changes", help="导出累计变更审查说明 (.md 或 .csv)")
    p_chg.add_argument("--since", type=str, default=None, help="起始日期 YYYY-MM-DD")
    p_chg.add_argument("--until", type=str, default=None, help="截止日期 YYYY-MM-DD")
    p_chg.add_argument("--min-version", type=str, default=None, help="最低字段版本号")
    p_chg.add_argument("--format", type=str, default=None, choices=["md", "csv"])
    p_chg.add_argument("--out", type=str, default=str(REPO_ROOT / "output/change_report.md"))

    # 8. export-json
    p_jsn = sub.add_parser("export-json", help="导出权威字典标准 JSON 快照")
    p_jsn.add_argument("--out", type=str, default=str(REPO_ROOT / "output/dictionary_snapshot.json"))

    # 9. export-csv
    p_csv = sub.add_parser("export-csv", help="导出全量字段展开明细 CSV")
    p_csv.add_argument("--out", type=str, default=str(REPO_ROOT / "output/dictionary_fields.csv"))

    args = parser.parse_args(argv)
    s_dir = Path(args.schema_dir)

    if args.command == "seed":
        d = seed_dictionary(schema_dir=s_dir, force=args.force)
        print(f"Seeded {s_dir}: {len(d['objects'])} objects, {len(d['fields'])} fields, {len(d['policy_params'])} policy_params")
        return 0

    if args.command == "serve":
        from src.dict_server import run_server

        run_server(host=args.host, port=args.port, schema_dir=s_dir, open_browser=args.open)
        return 0

    if args.command == "audit-contract":
        rep = audit_contract_consistency(schema_dir=s_dir)
        print(f"四方契约核对结论: {'PASSED' if rep.passed else 'FAILED'} ({rep.checked_at})")
        for ck in rep.checks:
            tag = "[OK]" if ck.passed else "[FAIL]"
            print(f"  {tag} {ck.check_name}: {ck.summary}")
            for diff in ck.discrepancies:
                print(f"     - {diff}")
        return 0 if rep.passed else 2

    if args.command == "audit-data":
        rep = audit_dataset_directory(args.dir, mode=args.mode, schema_dir=s_dir)
        print(f"数据体检 [{args.mode}] {args.dir}: {'PASSED' if rep.passed else 'FAILED'} (ERROR={rep.error_count}, WARNING={rep.warning_count})")
        for e in rep.errors:
            print(f"  [ERROR] {e.file_name} 行{e.row_number or '-'} {e.field_name}: {e.message}")
        for w in rep.warnings:
            print(f"  [WARN ] {w.file_name} 行{w.row_number or '-'} {w.field_name}: {w.message}")
        if args.out:
            out_p = Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            if out_p.suffix.lower() == ".csv":
                out_p.write_bytes(b"\xef\xbb\xbf" + rep.to_csv().encode("utf-8"))
            else:
                out_p.write_text(rep.to_markdown(), encoding="utf-8")
            print(f"已导出体检报告: {out_p}")
        return 0 if rep.passed else 1

    if args.command == "export-html":
        export_offline_html(out_path=args.out, schema_dir=s_dir)
        print(f"已导出单文件离线字典: {args.out}")
        return 0

    if args.command == "export-xlsx":
        export_excel_template(mode=args.mode, include_sample=not args.blank, out_path=args.out, schema_dir=s_dir)
        print(f"已导出客户防呆填报 Excel ({args.mode}, sample={not args.blank}): {args.out}")
        return 0

    if args.command == "export-changes":
        fmt = args.format or ("csv" if str(args.out).lower().endswith(".csv") else "md")
        export_change_report(since=args.since, until=args.until, min_version=args.min_version, fmt=fmt, out_path=args.out, schema_dir=s_dir)
        print(f"已导出累计变更审查说明 ({fmt}): {args.out}")
        return 0

    if args.command == "export-json":
        export_standard_json(out_path=args.out, schema_dir=s_dir)
        print(f"已导出标准 JSON 字典快照: {args.out}")
        return 0

    if args.command == "export-csv":
        export_fields_csv(out_path=args.out, schema_dir=s_dir)
        print(f"已导出全量字段 CSV 明细: {args.out}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
