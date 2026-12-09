"""基于 Python 标准库 ThreadingHTTPServer 的本地数据字典管理工作台后端服务。"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

from src.dict_audit import audit_contract_consistency, audit_dataset_directory
from src.dict_export import (
    export_change_report,
    export_excel_template,
    export_fields_csv,
    export_offline_html,
    export_standard_json,
)
from src.dict_models import (
    DictConflictError,
    DictNotFoundError,
    DictValidationError,
    NoOpChangeError,
)
from src.dict_store import DEFAULT_SCHEMA_DIR, REPO_ROOT, DictionaryStore

WEB_DIR = Path(__file__).resolve().parent / "dict_web"


class DictionaryAppContext:
    """封装服务端共享的存储路径与线程写锁，支持多实例独立测试。"""

    def __init__(self, schema_dir: str | Path = DEFAULT_SCHEMA_DIR, docs_dir: Optional[str | Path] = None):
        self.schema_dir = Path(schema_dir)
        self.store = DictionaryStore(self.schema_dir)
        self.docs_dir = Path(docs_dir) if docs_dir else (REPO_ROOT / "docs")
        self.lock = threading.Lock()


class DictionaryRequestHandler(BaseHTTPRequestHandler):
    """REST API 与纯原生单页前端路由器。"""

    protocol_version = "HTTP/1.1"

    def __init__(self, *args, app_ctx: DictionaryAppContext, **kwargs):
        self.app_ctx = app_ctx
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args) -> None:
        # 保持安静输出，避免淹没测试或 CLI 控制台
        return

    def _send_bytes(self, status: int, body: bytes, content_type: str, extra_headers: Optional[dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _read_json_body(self) -> dict[str, Any]:
        cl = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(cl) if cl > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise DictValidationError(f"请求体 JSON 解析失败: {exc}") from exc
        if not isinstance(obj, dict):
            raise DictValidationError("请求体必须为 JSON 对象")
        return obj

    def _handle_error(self, exc: Exception) -> None:
        if isinstance(exc, (DictValidationError, NoOpChangeError)):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        elif isinstance(exc, DictNotFoundError):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        elif isinstance(exc, DictConflictError):
            self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
        elif isinstance(exc, FileNotFoundError):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        else:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"服务器内部错误: {exc}"})

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/" or path == "/index.html":
                html_path = WEB_DIR / "index.html"
                self._send_bytes(HTTPStatus.OK, html_path.read_bytes(), "text/html; charset=utf-8")
                return

            if path.startswith("/static/"):
                rel = path[len("/static/"):].lstrip("/")
                web_root = WEB_DIR.resolve()
                target = (WEB_DIR / rel).resolve()
                if not target.is_relative_to(web_root) or not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "静态文件不存在"})
                    return
                ctype, _ = mimetypes.guess_type(str(target))
                if target.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif target.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                else:
                    ctype = ctype or "application/octet-stream"
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), ctype)
                return

            if path == "/api/dictionary":
                with self.app_ctx.lock:
                    res = self.app_ctx.store.get_dictionary_with_summary()
                    contract = audit_contract_consistency(self.app_ctx.schema_dir)
                res["summary"]["contract_passed"] = contract.passed
                res["summary"]["contract_checked_at"] = contract.checked_at
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/changelog":
                qs = parse_qs(parsed.query)
                ent = qs.get("entity_id", [None])[0]
                act = qs.get("actor", [None])[0]
                since = qs.get("since", [None])[0]
                until = qs.get("until", [None])[0]
                imp_raw = qs.get("impacts_code", [None])[0]
                imp = None if imp_raw in (None, "", "all") else (imp_raw.lower() in ("true", "1", "yes"))
                lim_raw = qs.get("limit", [None])[0]
                lim = int(lim_raw) if lim_raw and lim_raw.isdigit() else None
                events = self.app_ctx.store.read_changelog(
                    entity_id=ent, actor=act, since=since, until=until, impacts_code=imp, limit=lim
                )
                self._send_json(HTTPStatus.OK, {"events": events, "total": len(events)})
                return

            if path == "/api/audit/contract":
                rep = audit_contract_consistency(self.app_ctx.schema_dir)
                self._send_json(HTTPStatus.OK, rep.to_dict())
                return

            if path == "/api/export/json":
                jtxt = export_standard_json(out_path=None, schema_dir=self.app_ctx.schema_dir)
                self._send_bytes(
                    HTTPStatus.OK,
                    jtxt.encode("utf-8"),
                    "application/json; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="dictionary_snapshot.json"'},
                )
                return

            if path == "/api/export/csv":
                ctxt = export_fields_csv(out_path=None, schema_dir=self.app_ctx.schema_dir)
                self._send_bytes(
                    HTTPStatus.OK,
                    b"\xef\xbb\xbf" + ctxt.encode("utf-8"),
                    "text/csv; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="dictionary_fields.csv"'},
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未知 GET 路由: {path}"})
        except Exception as exc:
            self._handle_error(exc)

    def do_POST(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == "/api/fields":
                actor = body.pop("actor", "")
                reason = body.pop("change_reason", "")
                ctype = body.pop("change_type", "minor")
                payload = body.get("field", body)
                with self.app_ctx.lock:
                    fld, ev = self.app_ctx.store.create_field(payload, actor=actor, change_reason=reason, change_type=ctype)
                self._send_json(HTTPStatus.CREATED, {"field": fld, "event": ev})
                return

            if path.startswith("/api/fields/") and path.endswith("/status"):
                fid = unquote(path[len("/api/fields/"):-len("/status")])
                new_status = body.get("status", "")
                actor = body.get("actor", "")
                reason = body.get("change_reason", "")
                sup_by = body.get("superseded_by")
                ctype = body.get("change_type")
                with self.app_ctx.lock:
                    fld, ev = self.app_ctx.store.change_field_status(
                        fid, new_status=new_status, actor=actor, change_reason=reason, superseded_by=sup_by, change_type=ctype
                    )
                self._send_json(HTTPStatus.OK, {"field": fld, "event": ev})
                return

            if path == "/api/objects":
                actor = body.pop("actor", "")
                reason = body.pop("change_reason", "")
                payload = body.get("object", body)
                with self.app_ctx.lock:
                    obj, ev = self.app_ctx.store.create_object(payload, actor=actor, change_reason=reason)
                self._send_json(HTTPStatus.CREATED, {"object": obj, "event": ev})
                return

            if path == "/api/audit/dataset":
                data_dir = str(body.get("data_dir") or "").strip()
                mode = str(body.get("mode") or "aerospace").strip()
                if not data_dir:
                    raise DictValidationError("data_dir 不能为空")
                p = Path(data_dir)
                if not p.is_absolute():
                    p = REPO_ROOT / p
                if not p.exists():
                    raise DictValidationError(f"数据目录不存在: {p}")
                rep = audit_dataset_directory(p, mode=mode, schema_dir=self.app_ctx.schema_dir)
                self._send_json(HTTPStatus.OK, rep.to_dict())
                return

            if path == "/api/export/html":
                out_file = self.app_ctx.docs_dir / "data_dictionary.html"
                with self.app_ctx.lock:
                    html_txt = export_offline_html(out_path=out_file, schema_dir=self.app_ctx.schema_dir)
                self._send_bytes(
                    HTTPStatus.OK,
                    html_txt.encode("utf-8"),
                    "text/html; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="data_dictionary.html"'},
                )
                return

            if path == "/api/export/json":
                jtxt = export_standard_json(out_path=None, schema_dir=self.app_ctx.schema_dir)
                self._send_bytes(
                    HTTPStatus.OK,
                    jtxt.encode("utf-8"),
                    "application/json; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="dictionary_snapshot.json"'},
                )
                return

            if path == "/api/export/csv":
                ctxt = export_fields_csv(out_path=None, schema_dir=self.app_ctx.schema_dir)
                self._send_bytes(
                    HTTPStatus.OK,
                    b"\xef\xbb\xbf" + ctxt.encode("utf-8"),
                    "text/csv; charset=utf-8",
                    {"Content-Disposition": 'attachment; filename="dictionary_fields.csv"'},
                )
                return

            if path == "/api/export/xlsx":
                mode = str(body.get("mode") or "aerospace").strip()
                include_sample = bool(body.get("include_sample", True))
                xbytes = export_excel_template(mode=mode, include_sample=include_sample, schema_dir=self.app_ctx.schema_dir)
                fname = f"ddmrp_{mode}_template.xlsx"
                self._send_bytes(
                    HTTPStatus.OK,
                    xbytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    {"Content-Disposition": f'attachment; filename="{fname}"'},
                )
                return

            if path == "/api/export/change-report":
                since = body.get("since") or None
                until = body.get("until") or None
                min_ver = body.get("min_version") or None
                fmt = str(body.get("format") or "md").lower()
                text = export_change_report(since=since, until=until, min_version=min_ver, fmt=fmt, schema_dir=self.app_ctx.schema_dir)
                if fmt == "csv":
                    self._send_bytes(
                        HTTPStatus.OK,
                        b"\xef\xbb\xbf" + text.encode("utf-8"),
                        "text/csv; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="change_report.csv"'},
                    )
                else:
                    self._send_bytes(
                        HTTPStatus.OK,
                        text.encode("utf-8"),
                        "text/markdown; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="change_report.md"'},
                    )
                return

            if path == "/api/import/preview":
                content = str(body.get("content") or "")
                fmt = str(body.get("format") or "json")
                prev = self.app_ctx.store.preview_import(content=content, fmt=fmt)
                self._send_json(HTTPStatus.OK, prev)
                return

            if path == "/api/import/commit":
                content = str(body.get("content") or "")
                fmt = str(body.get("format") or "json")
                actor = str(body.get("actor") or "")
                reason = str(body.get("change_reason") or "")
                with self.app_ctx.lock:
                    res = self.app_ctx.store.commit_import(content=content, fmt=fmt, actor=actor, change_reason=reason)
                self._send_json(HTTPStatus.OK, res)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未知 POST 路由: {path}"})
        except Exception as exc:
            self._handle_error(exc)

    def do_PUT(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path.startswith("/api/fields/"):
                fid = unquote(path[len("/api/fields/"):])
                actor = body.pop("actor", "")
                reason = body.pop("change_reason", "")
                ctype = body.pop("change_type", None)
                updates = body.get("updates", body)
                with self.app_ctx.lock:
                    fld, ev = self.app_ctx.store.update_field(fid, updates=updates, actor=actor, change_reason=reason, change_type=ctype)
                self._send_json(HTTPStatus.OK, {"field": fld, "event": ev})
                return

            if path.startswith("/api/objects/"):
                oid = unquote(path[len("/api/objects/"):])
                actor = body.pop("actor", "")
                reason = body.pop("change_reason", "")
                updates = body.get("updates", body)
                with self.app_ctx.lock:
                    obj, ev = self.app_ctx.store.update_object(oid, updates=updates, actor=actor, change_reason=reason)
                self._send_json(HTTPStatus.OK, {"object": obj, "event": ev})
                return

            if path.startswith("/api/policies/"):
                pid = unquote(path[len("/api/policies/"):])
                actor = body.pop("actor", "")
                reason = body.pop("change_reason", "")
                ctype = body.pop("change_type", None)
                updates = body.get("updates", body)
                with self.app_ctx.lock:
                    pol, ev = self.app_ctx.store.update_policy_param(pid, updates=updates, actor=actor, change_reason=reason, change_type=ctype)
                self._send_json(HTTPStatus.OK, {"policy_param": pol, "event": ev})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"未知 PUT 路由: {path}"})
        except Exception as exc:
            self._handle_error(exc)


class _DictHTTPServer(ThreadingHTTPServer):
    """在 Windows 下关闭 SO_REUSEADDR，防止双实例静默抢绑同一端口。"""

    allow_reuse_address = os.name != "nt"


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
    docs_dir: Optional[str | Path] = None,
) -> ThreadingHTTPServer:
    """创建并绑定本地 HTTP 服务器（port=0 时由系统分配空闲端口）。"""
    ctx = DictionaryAppContext(schema_dir=schema_dir, docs_dir=docs_dir)
    ctx.store.ensure_initialized()
    handler = partial(DictionaryRequestHandler, app_ctx=ctx)
    return _DictHTTPServer((host, port), handler)


def create_server_with_fallback(
    host: str = "127.0.0.1",
    port: int = 8765,
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
    docs_dir: Optional[str | Path] = None,
    max_attempts: int = 20,
) -> ThreadingHTTPServer:
    """绑定服务端口；当指定端口被占用时自动向后顺延探测空闲端口。"""
    if port == 0:
        return create_server(host=host, port=0, schema_dir=schema_dir, docs_dir=docs_dir)
    last_exc: Optional[OSError] = None
    for offset in range(max_attempts):
        candidate = port + offset
        try:
            srv = create_server(host=host, port=candidate, schema_dir=schema_dir, docs_dir=docs_dir)
            if offset > 0:
                print(f"[提示] 端口 {port} 已被占用，已自动顺延切换至空闲端口 {candidate}")
            return srv
        except OSError as exc:
            last_exc = exc
    raise OSError(f"端口 {port}..{port + max_attempts - 1} 均被占用，请释放端口或使用 --port 指定其他端口") from last_exc


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    schema_dir: str | Path = DEFAULT_SCHEMA_DIR,
    open_browser: bool = False,
) -> None:
    """阻塞运行本地工作台 HTTP 服务。"""
    srv = create_server_with_fallback(host=host, port=port, schema_dir=schema_dir)
    url = f"http://{host}:{srv.server_port}/"
    print(f"DDMRP 数据字典管理工作台已启动: {url} (按 Ctrl+C 停止)")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭服务...")
    finally:
        srv.shutdown()
        srv.server_close()
