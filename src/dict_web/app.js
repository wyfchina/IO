// DDMRP 数据字典管理工作台前端逻辑（零外部依赖，主数据全部由本地 Python 后端持久化）

let DICT = null;
let SUMMARY = {};
let UNITS = {};
let ENUMS = {};
let OBJS = {};
let FIELDS = {};
let SELECTED_OBJ = null;
let SELECTED_FIELD = null;
let EDITING_FIELD_ID = null;
let EDITING_POLICY_ID = null;
let LAST_AUDIT_REPORT = null;
let LINEAGE_MODE = "graph";
let GRAPH_CTRL = null;

const ROLE_META = {
  solver_constraint: ["直接参与求解", "b-solver"],
  preprocess_derived: ["参与前置换算", "b-prep"],
  des_param: ["排队仿真参数", "b-des"],
  report_audit: ["仅报表与审计", "b-audit"],
  reserved_unused: ["预留暂未消费", "b-unused"],
};

const PREF_ACTOR_KEY = "ddmrp_dict_last_actor";
const PREF_SCOPE_KEY = "ddmrp_dict_scope";

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

async function apiJson(url, opts = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `请求失败 (${resp.status})`);
  }
  return data;
}

function rememberActor(name) {
  const n = String(name || "").trim();
  if (n) localStorage.setItem(PREF_ACTOR_KEY, n);
}

function getLastActor() {
  return localStorage.getItem(PREF_ACTOR_KEY) || "";
}

async function refreshDictionary() {
  const res = await apiJson("/api/dictionary");
  DICT = res.dictionary;
  SUMMARY = res.summary || {};
  UNITS = Object.fromEntries(DICT.units.map((u) => [u.code, u]));
  ENUMS = Object.fromEntries(DICT.enums.map((e) => [e.id, e]));
  OBJS = Object.fromEntries(DICT.objects.map((o) => [o.id, o]));
  FIELDS = Object.fromEntries(DICT.fields.map((f) => [f.id, f]));

  document.getElementById("hdrVersion").textContent = "v" + DICT.dictionary_version;
  document.getElementById("hdrUpdated").textContent = DICT.updated_at;
  document.getElementById("kpiObjects").textContent = SUMMARY.objects_count ?? DICT.objects.length;
  document.getElementById("kpiFields").textContent = SUMMARY.fields_active ?? 0;
  document.getElementById("kpiCalc").textContent = SUMMARY.fields_in_calc ?? 0;

  const box = document.getElementById("kpiContractBox");
  const lbl = document.getElementById("kpiContract");
  box.classList.remove("ok", "err");
  if (SUMMARY.contract_passed) {
    box.classList.add("ok");
    lbl.textContent = "绿灯对齐";
  } else {
    box.classList.add("err");
    lbl.textContent = "存在差异";
  }

  populateFilterOptions();
  renderDomainTree();
  renderFieldList();
  if (SELECTED_FIELD && FIELDS[SELECTED_FIELD]) {
    await renderDetailDrawer(SELECTED_FIELD);
  }
  renderLineageView();
}

function populateFilterOptions() {
  const depts = Array.from(new Set(DICT.fields.map((f) => f.owner_dept).filter(Boolean))).sort();
  const dSel = document.getElementById("deptFilter");
  const prevD = dSel.value;
  dSel.innerHTML = '<option value="all">全部负责部门</option>' + depts.map((d) => `<option value="${esc(d)}">${esc(d)}</option>`).join("");
  if (depts.includes(prevD)) dSel.value = prevD;

  const uSel = document.getElementById("unitFilter");
  const prevU = uSel.value;
  uSel.innerHTML =
    '<option value="all">全部单位</option>' +
    DICT.units
      .map((u) => `<option value="${esc(u.code)}">${u.code === "CNY_WAN" ? "⚠️ " : ""}${esc(u.label_cn)} (${esc(u.code)})</option>`)
      .join("");
  if (DICT.units.some((u) => u.code === prevU)) uSel.value = prevU;

  const savedScope = localStorage.getItem(PREF_SCOPE_KEY);
  if (savedScope) document.getElementById("scopeFilter").value = savedScope;
}

function onScopeChange() {
  localStorage.setItem(PREF_SCOPE_KEY, document.getElementById("scopeFilter").value);
  renderDomainTree();
  renderFieldList();
}

function switchView(viewId) {
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.view === viewId));
  ["catalog", "lineage", "history", "audit"].forEach((v) => {
    document.getElementById("view-" + v).classList.toggle("hidden", v !== viewId);
  });
  if (viewId === "history") loadChangelog();
  if (viewId === "audit") runContractAudit();
}

// ---------------- 视图 1：字段目录 ----------------
function renderDomainTree() {
  const sc = document.getElementById("scopeFilter").value;
  const cntMap = {};
  DICT.fields.forEach((f) => { cntMap[f.object_id] = (cntMap[f.object_id] || 0) + 1; });

  let html = `<div class="obj-item ${SELECTED_OBJ === null ? "active" : ""}" onclick="selectObject(null)"><span>全部表对象</span><span class="obj-cnt">${DICT.fields.length}</span></div>`;
  DICT.domains
    .slice()
    .sort((a, b) => a.order - b.order)
    .forEach((dom) => {
      const objs = DICT.objects.filter((o) => o.domain_id === dom.id && (sc === "all" || o.template_scope === sc || o.template_scope === "both"));
      if (!objs.length) return;
      html += `<div class="domain-title">${esc(dom.name)}</div>`;
      objs.forEach((o) => {
        const badgeRef = o.consumption_status === "reference_only" ? " [仅参考]" : "";
        html += `<div class="obj-item ${SELECTED_OBJ === o.id ? "active" : ""}" onclick="selectObject('${o.id}')"><span>${esc(o.display_name_cn)}${badgeRef}</span><span class="obj-cnt">${cntMap[o.id] || 0}</span></div>`;
      });
    });
  document.getElementById("domainTree").innerHTML = html;
}

function selectObject(oid) {
  SELECTED_OBJ = oid;
  renderDomainTree();
  renderFieldList();
}

function renderFieldList() {
  const sc = document.getElementById("scopeFilter").value;
  const q = document.getElementById("searchInput").value.trim().toLowerCase();
  const r = document.getElementById("roleFilter").value;
  const d = document.getElementById("deptFilter").value;
  const u = document.getElementById("unitFilter").value;
  const st = document.getElementById("statusFilter").value;

  const banner = document.getElementById("objMetaBanner");
  if (SELECTED_OBJ && OBJS[SELECTED_OBJ]) {
    const o = OBJS[SELECTED_OBJ];
    const csTxt = { active: "全部参与计算", partial: "核心字段参与计算", reference_only: "仅档案留存（当前代码未自动读入）" }[o.consumption_status];
    banner.innerHTML = `<b>${esc(o.display_name_cn)}</b> (${esc(o.relative_path)}) · 牵头：${esc(o.owner_dept)} · 消费状态：<b>${csTxt}</b><br/><span style="color:#475569">${esc(o.description)}</span>`;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  const rows = DICT.fields.filter((f) => {
    const o = OBJS[f.object_id];
    if (sc !== "all" && o && o.template_scope !== sc && o.template_scope !== "both") return false;
    if (SELECTED_OBJ && f.object_id !== SELECTED_OBJ) return false;
    if (r !== "all" && f.implementation_role !== r) return false;
    if (d !== "all" && f.owner_dept !== d) return false;
    if (u !== "all" && f.unit_code !== u) return false;
    if (st !== "all" && f.status !== st) return false;
    if (q) {
      const hay = [f.field_name, f.display_name_cn, f.business_meaning, f.detailed_explanation, f.math_symbol, f.owner_dept].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const tbody = document.getElementById("fieldTableBody");
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-tip">当前筛选条件下无匹配字段</td></tr>';
  } else {
    tbody.innerHTML = rows
      .map((f) => {
        const rm = ROLE_META[f.implementation_role] || [f.implementation_role, "b-audit"];
        const uObj = UNITS[f.unit_code] || { label_cn: f.unit_code };
        const uHtml = f.unit_code === "CNY_WAN" ? `<span class="badge b-wan">⚠️ ${esc(uObj.label_cn)}</span>` : esc(uObj.label_cn);
        const reqHtml = f.required ? '<span class="req-star">*</span>' : "";
        return `<tr class="clickable ${SELECTED_FIELD === f.id ? "active" : ""}" onclick="selectField('${f.id}')">
          <td><b>${esc(f.field_name)}</b>${reqHtml}<div style="font-size:11px;color:#64748b">${esc((OBJS[f.object_id] || {}).name)}</div></td>
          <td><b>${esc(f.display_name_cn)}</b><div style="font-size:12px;color:#475569">${esc(f.business_meaning)}</div></td>
          <td>${uHtml}</td>
          <td><span class="badge ${rm[1]}">${rm[0]}</span></td>
          <td>${esc(f.owner_dept)}</td>
          <td>${esc(f.status)}<div style="font-size:11px;color:#64748b">v${esc(f.version)}</div></td>
        </tr>`;
      })
      .join("");
  }

  // 若选中的是策略表，额外展示 policy_params 明细
  const pBox = document.getElementById("policyParamsBox");
  const pBody = document.getElementById("policyTableBody");
  if (SELECTED_OBJ && OBJS[SELECTED_OBJ] && OBJS[SELECTED_OBJ].object_kind === "policy_kv") {
    const pList = DICT.policy_params.filter((p) => p.object_id === SELECTED_OBJ);
    pBody.innerHTML = pList
      .map((p) => {
        const rm = ROLE_META[p.implementation_role] || [p.implementation_role, "b-audit"];
        const uLbl = (UNITS[p.unit_code] || {}).label_cn || p.unit_code;
        return `<tr>
          <td><code>${esc(p.param_key)}</code></td>
          <td><b>${esc(p.display_name_cn)}</b><div style="font-size:11.5px;color:#5b6b82">${esc(p.business_meaning)}</div></td>
          <td><code>${esc(p.default_value || "(留空)")}</code></td>
          <td>${esc(uLbl)}</td>
          <td><span class="badge ${rm[1]}">${rm[0]}</span></td>
          <td><button class="btn btn-sm btn-light" onclick="openPolicyModal('${p.id}')">编辑</button></td>
        </tr>`;
      })
      .join("");
    pBox.classList.remove("hidden");
  } else {
    pBox.classList.add("hidden");
  }
}

async function selectField(fid) {
  SELECTED_FIELD = fid;
  renderFieldList();
  await renderDetailDrawer(fid);
}

async function renderDetailDrawer(fid) {
  const f = FIELDS[fid];
  const drawer = document.getElementById("detailDrawer");
  if (!f) {
    drawer.innerHTML = '<div class="empty-tip">未找到字段详情</div>';
    return;
  }
  const o = OBJS[f.object_id] || {};
  const u = UNITS[f.unit_code] || { label_cn: f.unit_code };
  const rm = ROLE_META[f.implementation_role] || [f.implementation_role, "b-audit"];

  let enumDesc = "非枚举字段";
  if (f.enum_ref && ENUMS[f.enum_ref]) {
    enumDesc = ENUMS[f.enum_ref].values.map((v) => `<div><code>${esc(v.code)}</code>：${esc(v.label_cn)}（${esc(v.description)}）</div>`).join("");
  }

  const relRules = DICT.cross_rules
    .filter((cr) => cr.target_fields.includes(f.field_name) || cr.target_objects.includes(f.object_id))
    .slice(0, 4)
    .map((cr) => `<div><span class="badge ${cr.severity === "ERROR" ? "b-err" : "b-warn"}">${cr.severity}</span> ${esc(cr.name_cn)}</div>`)
    .join("") || "无特定跨字段红线";

  const ups = (f.upstream_field_ids || []).length
    ? f.upstream_field_ids.map((uid) => `<span class="chip" onclick="jumpToField('${uid}')">${esc((FIELDS[uid] || {}).display_name_cn || uid)}</span>`).join("")
    : "原始输入字段";

  let fkTxt = "无";
  if (f.foreign_key) {
    const targetF = `${f.foreign_key.object_id}.${f.foreign_key.field_name}`;
    fkTxt = `<span class="chip" onclick="jumpToField('${targetF}')">→ ${esc((OBJS[f.foreign_key.object_id] || {}).name)}.${esc(f.foreign_key.field_name)}</span>`;
  }

  const logRes = await apiJson(`/api/changelog?entity_id=${encodeURIComponent(fid)}&limit=20`).catch(() => ({ events: [] }));
  const logHtml = logRes.events.length
    ? logRes.events
        .map((ev) => {
          const rows = Object.entries(ev.diff || {})
            .map(([k, pair]) => `<tr><td><code>${esc(k)}</code></td><td>${esc(JSON.stringify(pair.before))}</td><td><b>${esc(JSON.stringify(pair.after))}</b></td></tr>`)
            .join("");
          return `<div class="log-card">
            <div><b>${esc(ev.actor)}</b> · ${esc(String(ev.timestamp).slice(0, 19).replace("T", " "))} · ${ev.impacts_code ? '<span class="badge b-err">影响程序</span>' : "文案修订"}</div>
            <div style="color:#475569;margin:3px 0">${esc(ev.change_reason)}</div>
            <table><thead><tr><th>属性</th><th>改前</th><th>改后</th></tr></thead><tbody>${rows}</tbody></table>
          </div>`;
        })
        .join("")
    : '<div style="color:#64748b">暂无修改记录</div>';

  drawer.innerHTML = `
    <h3 style="margin:0 0 6px">${esc(f.display_name_cn)} <small style="color:#64748b">${esc(f.field_name)}</small></h3>
    ${f.unit_code === "CNY_WAN" ? `<div class="badge b-wan" style="margin-bottom:8px">${esc(u.warning_hint)}</div>` : ""}
    <div class="sec-head">1. 业务含义与填报避坑</div>
    <div class="kv">
      <div class="k">所属表</div><div>${esc(o.display_name_cn)}</div>
      <div class="k">一句话含义</div><div>${esc(f.business_meaning)}</div>
      <div class="k">详细口径</div><div>${esc(f.detailed_explanation)}</div>
      <div class="k">负责部门</div><div>${esc(f.owner_dept)}</div>
      <div class="k">ERP/PLM来源</div><div>${esc(f.erp_plm_source || "未指定")}</div>
    </div>
    <div class="sec-head">2. 类型、单位与取值规则</div>
    <div class="kv">
      <div class="k">类型 / 必填</div><div>${esc(f.data_type)} / ${f.required ? "必填" : "选填"} (${f.nullable ? "可留空" : "不可空"})</div>
      <div class="k">受控单位</div><div>${esc(u.label_cn)} (<code>${esc(f.unit_code)}</code>)</div>
      <div class="k">默认与示例</div><div>默认: <code>${esc(f.default_value || "-")}</code> · 示例: <code>${esc(f.example_value || "-")}</code></div>
      <div class="k">数值上下限</div><div>[${f.min_value ?? "-∞"}, ${f.max_value ?? "+∞"}]</div>
      <div class="k">枚举选项</div><div>${enumDesc}</div>
      <div class="k">关联外键</div><div>${fkTxt}</div>
      <div class="k">跨表校验规则</div><div>${relRules}</div>
    </div>
    <div class="sec-head" style="display:flex;justify-content:space-between;align-items:center">
      <span>3. 在模型中的作用与血缘</span>
      <button class="btn btn-sm btn-light" onclick="openInImpactGraph('${f.id}')">在影响图中查看</button>
    </div>
    <div class="kv">
      <div class="k">模型作用</div><div><span class="badge ${rm[1]}">${rm[0]}</span></div>
      <div class="k">消费代码模块</div><div>${esc((f.consumed_by || []).join(", ") || "当前代码未消费")}</div>
      <div class="k">数学符号</div><div><code>${esc(f.math_symbol || "-")}</code></div>
      <div class="k">中文公式</div><div><code>${esc(f.calculation_formula || "-")}</code></div>
      <div class="k">上游来源</div><div>${ups}</div>
    </div>
    <div class="sec-head">4. 本字段变更记录</div>
    ${logHtml}
    <div class="drawer-actions">
      <button class="btn btn-primary" onclick="openFieldModal('${f.id}')">编辑字段</button>
      <button class="btn btn-light" onclick="openStatusModal('${f.id}')">变更状态 / 停用替代</button>
    </div>
  `;
}

function jumpToField(fid) {
  const f = FIELDS[fid];
  if (!f) return;
  switchView("catalog");
  SELECTED_OBJ = f.object_id;
  document.getElementById("scopeFilter").value = "all";
  document.getElementById("searchInput").value = "";
  document.getElementById("roleFilter").value = "all";
  document.getElementById("deptFilter").value = "all";
  document.getElementById("unitFilter").value = "all";
  document.getElementById("statusFilter").value = "all";
  renderDomainTree();
  selectField(fid);
}

function jumpToObject(oid) {
  if (!OBJS[oid]) return;
  switchView("catalog");
  SELECTED_OBJ = oid;
  SELECTED_FIELD = null;
  document.getElementById("scopeFilter").value = "all";
  document.getElementById("searchInput").value = "";
  document.getElementById("roleFilter").value = "all";
  document.getElementById("deptFilter").value = "all";
  document.getElementById("unitFilter").value = "all";
  document.getElementById("statusFilter").value = "all";
  renderDomainTree();
  renderFieldList();
}

function switchLineageMode(mode) {
  LINEAGE_MODE = mode === "list" ? "list" : "graph";
  const gHost = document.getElementById("lineageGraphHost");
  const lBox = document.getElementById("lineageListBox");
  const btnG = document.getElementById("btnLineageGraphMode");
  const btnL = document.getElementById("btnLineageListMode");
  if (gHost) gHost.classList.toggle("hidden", LINEAGE_MODE !== "graph");
  if (lBox) lBox.classList.toggle("hidden", LINEAGE_MODE !== "list");
  if (btnG) {
    btnG.classList.toggle("btn-primary", LINEAGE_MODE === "graph");
    btnG.classList.toggle("btn-light", LINEAGE_MODE !== "graph");
  }
  if (btnL) {
    btnL.classList.toggle("btn-primary", LINEAGE_MODE === "list");
    btnL.classList.toggle("btn-light", LINEAGE_MODE !== "list");
  }
}

function openInImpactGraph(fid) {
  if (!FIELDS[fid]) return;
  switchView("lineage");
  switchLineageMode("graph");
  if (GRAPH_CTRL && GRAPH_CTRL.setImpactCenter) {
    GRAPH_CTRL.setImpactCenter(fid, "both");
  }
}

// ---------------- 视图 2：关系与血缘 ----------------
function renderLineageView() {
  const fkFlds = DICT.fields.filter((f) => f.foreign_key);
  document.getElementById("fkCards").innerHTML = fkFlds
    .map((f) => {
      const srcO = OBJS[f.object_id] || {};
      const dstO = OBJS[f.foreign_key.object_id] || {};
      const dstFid = `${f.foreign_key.object_id}.${f.foreign_key.field_name}`;
      return `<div class="fk-card">
        <div><b>${esc(srcO.display_name_cn)}</b> · <span class="chip" onclick="jumpToField('${f.id}')">${esc(f.field_name)}</span></div>
        <div style="margin-top:4px;color:#475569">关联指向 → <b>${esc(dstO.display_name_cn)}</b> · <span class="chip" onclick="jumpToField('${dstFid}')">${esc(f.foreign_key.field_name)}</span></div>
      </div>`;
    })
    .join("");

  const outObjs = DICT.objects.filter((o) => o.object_kind === "output_csv");
  const sel = document.getElementById("lineageOutSelect");
  const prev = sel.value;
  sel.innerHTML = outObjs.map((o) => `<option value="${o.id}">${esc(o.display_name_cn)}</option>`).join("");
  if (prev && outObjs.some((o) => o.id === prev)) sel.value = prev;
  renderOutputLineage();

  const graphHost = document.getElementById("lineageGraphHost");
  if (graphHost && window.DDMRPGraph) {
    GRAPH_CTRL = window.DDMRPGraph.mountLineageGraphs(graphHost, DICT, {
      onJumpObject: jumpToObject,
      onJumpField: jumpToField,
    });
  }
  switchLineageMode(LINEAGE_MODE);
}

function renderUpstreamChips(fid, depth = 0) {
  const f = FIELDS[fid];
  if (!f || depth > 4) return "";
  const o = OBJS[f.object_id] || {};
  const ups = (f.upstream_field_ids || []).filter((u) => FIELDS[u]);
  return `<div style="margin-left:${depth * 18}px;margin-top:4px;border-left:2px solid #cbd5e1;padding-left:8px;">
    <span class="chip" onclick="jumpToField('${f.id}')">${esc(o.name)}.${esc(f.field_name)}（${esc(f.display_name_cn)}）</span>
    ${f.calculation_formula ? `<code style="font-size:11.5px;color:#475569">${esc(f.calculation_formula)}</code>` : ""}
    ${ups.map((u) => renderUpstreamChips(u, depth + 1)).join("")}
  </div>`;
}

function renderOutputLineage() {
  const oid = document.getElementById("lineageOutSelect").value;
  const flds = DICT.fields.filter((f) => f.object_id === oid);
  document.getElementById("lineageTree").innerHTML = flds
    .map((f) => `<div class="fk-card">${renderUpstreamChips(f.id, 0)}</div>`)
    .join("");
}

// ---------------- 视图 3：变更履历与审查 ----------------
async function loadChangelog() {
  const act = document.getElementById("logActorFilter").value.trim();
  const since = document.getElementById("logSince").value;
  const until = document.getElementById("logUntil").value;
  const imp = document.getElementById("logImpactFilter").value;
  const qs = new URLSearchParams();
  if (act) qs.set("actor", act);
  if (since) qs.set("since", since);
  if (until) qs.set("until", until);
  if (imp !== "all") qs.set("impacts_code", imp);
  const res = await apiJson("/api/changelog?" + qs.toString());
  const box = document.getElementById("changelogTimeline");
  if (!res.events.length) {
    box.innerHTML = '<div class="empty-tip">当前筛选范围内无变更履历</div>';
    return;
  }
  box.innerHTML = res.events
    .map((ev) => {
      const diffRows = Object.entries(ev.diff || {})
        .map(([k, p]) => `<tr><td><code>${esc(k)}</code></td><td>${esc(JSON.stringify(p.before))}</td><td><b>${esc(JSON.stringify(p.after))}</b></td></tr>`)
        .join("");
      return `<div class="log-card">
        <div class="log-head">
          <div><b>${esc(ev.entity_label || ev.entity_id)}</b> · <span class="badge b-prep">${esc(ev.action)}</span> (${esc(ev.version_before || "-")} → ${esc(ev.version_after || "-")})</div>
          <div>${ev.impacts_code ? '<span class="badge b-err">⚠️ 影响程序</span>' : '<span class="badge b-audit">说明修订</span>'} · <b>${esc(ev.actor)}</b> · ${esc(String(ev.timestamp).slice(0, 19).replace("T", " "))}</div>
        </div>
        <div style="margin-bottom:6px;color:#334155">变更原因：${esc(ev.change_reason)}</div>
        ${diffRows ? `<table><thead><tr><th>修改项</th><th>修改前</th><th>修改后</th></tr></thead><tbody>${diffRows}</tbody></table>` : ""}
      </div>`;
    })
    .join("");
}

async function exportChangeReport(fmt) {
  const payload = {
    since: document.getElementById("logSince").value || null,
    until: document.getElementById("logUntil").value || null,
    format: fmt,
  };
  await downloadPost("/api/export/change-report", payload, fmt === "csv" ? "change_report.csv" : "change_report.md");
}

// ---------------- 视图 4：数据体检与程序一致性 ----------------
function fillAuditPreset(dir, mode) {
  document.getElementById("auditDirInput").value = dir;
  document.getElementById("auditModeSelect").value = mode;
}

async function runDatasetAudit() {
  const dataDir = document.getElementById("auditDirInput").value.trim();
  const mode = document.getElementById("auditModeSelect").value;
  const rep = await apiJson("/api/audit/dataset", {
    method: "POST",
    body: JSON.stringify({ data_dir: dataDir, mode }),
  });
  LAST_AUDIT_REPORT = rep;
  const box = document.getElementById("datasetAuditResult");
  const hdr = `<div style="margin:8px 0">体检结论：${rep.passed ? '<span class="badge b-ok">通过（零阻断错误）</span>' : '<span class="badge b-err">未通过</span>'} · 红灯阻断 <b>${rep.error_count}</b> 项 · 黄灯提醒 <b>${rep.warning_count}</b> 项</div>`;
  const all = [...rep.errors, ...rep.warnings];
  if (!all.length) {
    box.innerHTML = hdr + '<div class="empty-tip">所有文件与字段均完全符合字典规则！</div>';
    return;
  }
  const rows = all
    .map(
      (it) => `<tr>
      <td><span class="badge ${it.severity === "ERROR" ? "b-err" : "b-warn"}">${it.severity === "ERROR" ? "红灯阻断" : "黄灯提醒"}</span></td>
      <td><code>${esc(it.file_name)}</code></td>
      <td>${it.row_number ?? "-"}</td>
      <td><code>${esc(it.field_name)}</code></td>
      <td><code>${esc(it.current_value)}</code></td>
      <td>${esc(it.message)}</td>
      <td>${esc(it.remediation_hint)}</td>
    </tr>`
    )
    .join("");
  box.innerHTML = hdr + `<div style="max-height:360px;overflow:auto"><table><thead><tr><th>等级</th><th>文件名</th><th>行号</th><th>字段</th><th>当前值</th><th>问题描述</th><th>修改建议</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function downloadAuditReport(fmt) {
  if (!LAST_AUDIT_REPORT) {
    alert("请先点击“开始体检”生成体检结果。");
    return;
  }
  let content = "";
  const all = [...LAST_AUDIT_REPORT.errors, ...LAST_AUDIT_REPORT.warnings];
  if (fmt === "csv") {
    const lines = ["severity,rule_id,file_name,row_number,field_name,current_value,message,remediation_hint"];
    all.forEach((it) => {
      lines.push([it.severity, it.rule_id, it.file_name, it.row_number ?? "", it.field_name, it.current_value, it.message, it.remediation_hint].map((x) => `"${String(x).replace(/"/g, '""')}"`).join(","));
    });
    content = "\ufeff" + lines.join("\n");
  } else {
    const lines = [`# 数据体检报告 (${LAST_AUDIT_REPORT.mode})`, `- ERROR: ${LAST_AUDIT_REPORT.error_count} | WARNING: ${LAST_AUDIT_REPORT.warning_count}`, ""];
    all.forEach((it) => lines.push(`- [${it.severity}] ${it.file_name} 行${it.row_number ?? "-"} ${it.field_name}=${it.current_value}: ${it.message}`));
    content = lines.join("\n");
  }
  triggerBlobDownload(new Blob([content], { type: "text/plain;charset=utf-8" }), `audit_report.${fmt}`);
}

async function runContractAudit() {
  const rep = await apiJson("/api/audit/contract");
  const box = document.getElementById("contractAuditResult");
  const top = `<div style="margin:6px 0 10px">核对结果：${rep.passed ? '<span class="badge b-ok">四方完全对齐</span>' : '<span class="badge b-err">发现差异，请及时同步</span>'} <small style="color:#64748b">(${esc(rep.checked_at)})</small></div>`;
  box.innerHTML =
    top +
    rep.checks
      .map(
        (ck) => `<div class="check-card">
      <div>${ck.passed ? '<span class="badge b-ok">通过</span>' : '<span class="badge b-err">失败</span>'} <b>${esc(ck.check_name)}</b> — ${esc(ck.summary)}</div>
      ${ck.discrepancies.length ? `<ul>${ck.discrepancies.map((d) => `<li><code>${esc(d)}</code></li>`).join("")}</ul>` : ""}
    </div>`
      )
      .join("");
}

// ---------------- 弹窗交互：编辑 / 新增 / 状态变更 / 导入 / 导出 ----------------
function closeModal(id) { document.getElementById(id).classList.add("hidden"); }

function onRequiredToggle() {
  const isReq = document.getElementById("fmRequired").value === "true";
  document.getElementById("fmNullable").value = isReq ? "false" : "true";
}

function openFieldModal(fid) {
  EDITING_FIELD_ID = fid;
  document.getElementById("fieldModalErr").textContent = "";
  const oSel = document.getElementById("fmObjectId");
  oSel.innerHTML = DICT.objects.map((o) => `<option value="${o.id}">${esc(o.display_name_cn)} (${esc(o.name)})</option>`).join("");
  const uSel = document.getElementById("fmUnitCode");
  uSel.innerHTML = DICT.units.map((u) => `<option value="${u.code}">${esc(u.label_cn)} (${esc(u.code)})</option>`).join("");
  const eSel = document.getElementById("fmEnumRef");
  eSel.innerHTML = '<option value="">无枚举</option>' + DICT.enums.map((e) => `<option value="${e.id}">${esc(e.name_cn)} (${esc(e.id)})</option>`).join("");

  document.getElementById("fmActor").value = getLastActor();
  document.getElementById("fmReason").value = "";
  document.getElementById("fmChangeType").value = "";

  if (fid && FIELDS[fid]) {
    const f = FIELDS[fid];
    document.getElementById("fieldModalTitle").textContent = `编辑字段：${f.field_name}`;
    oSel.value = f.object_id;
    oSel.disabled = true;
    document.getElementById("fmFieldName").value = f.field_name;
    document.getElementById("fmDisplayCn").value = f.display_name_cn;
    document.getElementById("fmDataType").value = f.data_type;
    uSel.value = f.unit_code;
    eSel.value = f.enum_ref || "";
    document.getElementById("fmOwnerDept").value = f.owner_dept;
    document.getElementById("fmRole").value = f.implementation_role;
    document.getElementById("fmRequired").value = String(Boolean(f.required));
    document.getElementById("fmNullable").value = String(Boolean(f.nullable));
    document.getElementById("fmDefault").value = f.default_value || "";
    document.getElementById("fmExample").value = f.example_value || "";
    document.getElementById("fmMin").value = f.min_value ?? "";
    document.getElementById("fmMax").value = f.max_value ?? "";
    document.getElementById("fmMeaning").value = f.business_meaning;
    document.getElementById("fmDetail").value = f.detailed_explanation;
    document.getElementById("fmMath").value = f.math_symbol || "";
    document.getElementById("fmErp").value = f.erp_plm_source || "";
    document.getElementById("fmFormula").value = f.calculation_formula || "";
  } else {
    document.getElementById("fieldModalTitle").textContent = "新增字段";
    oSel.disabled = false;
    if (SELECTED_OBJ) oSel.value = SELECTED_OBJ;
    ["fmFieldName", "fmDisplayCn", "fmOwnerDept", "fmDefault", "fmExample", "fmMin", "fmMax", "fmMeaning", "fmDetail", "fmMath", "fmErp", "fmFormula"].forEach((id) => {
      document.getElementById(id).value = "";
    });
    document.getElementById("fmDataType").value = "float";
    uSel.value = "NONE";
    eSel.value = "";
    document.getElementById("fmRole").value = "report_audit";
    document.getElementById("fmRequired").value = "false";
    document.getElementById("fmNullable").value = "true";
  }
  document.getElementById("fieldModal").classList.remove("hidden");
}

async function submitFieldModal() {
  const actor = document.getElementById("fmActor").value.trim();
  const reason = document.getElementById("fmReason").value.trim();
  const errEl = document.getElementById("fieldModalErr");
  if (!actor) { errEl.textContent = "操作人姓名不能为空"; return; }
  if (reason.length < 4) { errEl.textContent = "变更原因不得少于 4 个字"; return; }

  const minV = document.getElementById("fmMin").value.trim();
  const maxV = document.getElementById("fmMax").value.trim();
  const bodyObj = {
    object_id: document.getElementById("fmObjectId").value,
    field_name: document.getElementById("fmFieldName").value.trim(),
    display_name_cn: document.getElementById("fmDisplayCn").value.trim(),
    data_type: document.getElementById("fmDataType").value,
    unit_code: document.getElementById("fmUnitCode").value,
    enum_ref: document.getElementById("fmEnumRef").value || null,
    owner_dept: document.getElementById("fmOwnerDept").value.trim(),
    implementation_role: document.getElementById("fmRole").value,
    required: document.getElementById("fmRequired").value === "true",
    nullable: document.getElementById("fmNullable").value === "true",
    default_value: document.getElementById("fmDefault").value,
    example_value: document.getElementById("fmExample").value.trim(),
    min_value: minV === "" ? null : Number(minV),
    max_value: maxV === "" ? null : Number(maxV),
    business_meaning: document.getElementById("fmMeaning").value.trim(),
    detailed_explanation: document.getElementById("fmDetail").value.trim(),
    math_symbol: document.getElementById("fmMath").value.trim(),
    erp_plm_source: document.getElementById("fmErp").value.trim(),
    calculation_formula: document.getElementById("fmFormula").value.trim(),
  };
  const ct = document.getElementById("fmChangeType").value;

  try {
    if (EDITING_FIELD_ID) {
      await apiJson(`/api/fields/${encodeURIComponent(EDITING_FIELD_ID)}`, {
        method: "PUT",
        body: JSON.stringify({ updates: bodyObj, actor, change_reason: reason, ...(ct ? { change_type: ct } : {}) }),
      });
    } else {
      const res = await apiJson("/api/fields", {
        method: "POST",
        body: JSON.stringify({ field: bodyObj, actor, change_reason: reason, change_type: ct || "minor" }),
      });
      SELECTED_FIELD = res.field.id;
    }
    rememberActor(actor);
    closeModal("fieldModal");
    await refreshDictionary();
  } catch (exc) {
    errEl.textContent = exc.message;
  }
}

function openStatusModal(fid) {
  EDITING_FIELD_ID = fid;
  const f = FIELDS[fid];
  document.getElementById("statusModalErr").textContent = "";
  document.getElementById("stTargetLabel").innerHTML = `当前字段：<b>${esc(f.display_name_cn)}</b> (<code>${esc(f.id)}</code>)`;
  document.getElementById("stNewStatus").value = f.status;
  document.getElementById("stSupersededBy").value = f.superseded_by || "";
  document.getElementById("stActor").value = getLastActor();
  document.getElementById("stReason").value = "";
  document.getElementById("statusModal").classList.remove("hidden");
}

async function submitStatusModal() {
  const actor = document.getElementById("stActor").value.trim();
  const reason = document.getElementById("stReason").value.trim();
  const errEl = document.getElementById("statusModalErr");
  if (!actor || reason.length < 4) { errEl.textContent = "请填写操作人与至少 4 个字的变更原因"; return; }
  try {
    await apiJson(`/api/fields/${encodeURIComponent(EDITING_FIELD_ID)}/status`, {
      method: "POST",
      body: JSON.stringify({
        status: document.getElementById("stNewStatus").value,
        superseded_by: document.getElementById("stSupersededBy").value.trim() || null,
        actor,
        change_reason: reason,
      }),
    });
    rememberActor(actor);
    closeModal("statusModal");
    await refreshDictionary();
  } catch (exc) {
    errEl.textContent = exc.message;
  }
}

function openNewObjectModal() {
  document.getElementById("objModalErr").textContent = "";
  document.getElementById("obDomain").innerHTML = DICT.domains.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");
  document.getElementById("obActor").value = getLastActor();
  document.getElementById("objModal").classList.remove("hidden");
}

async function submitObjectModal() {
  const actor = document.getElementById("obActor").value.trim();
  const reason = document.getElementById("obReason").value.trim();
  const errEl = document.getElementById("objModalErr");
  if (!actor || reason.length < 4) { errEl.textContent = "请填写操作人与至少 4 个字的原因"; return; }
  try {
    const res = await apiJson("/api/objects", {
      method: "POST",
      body: JSON.stringify({
        object: {
          id: document.getElementById("obId").value.trim(),
          name: document.getElementById("obName").value.trim(),
          display_name_cn: document.getElementById("obCn").value.trim(),
          domain_id: document.getElementById("obDomain").value,
          object_kind: document.getElementById("obKind").value,
          template_scope: document.getElementById("obScope").value,
          owner_dept: document.getElementById("obDept").value.trim(),
          description: reason,
        },
        actor,
        change_reason: reason,
      }),
    });
    rememberActor(actor);
    SELECTED_OBJ = res.object.id;
    closeModal("objModal");
    await refreshDictionary();
  } catch (exc) {
    errEl.textContent = exc.message;
  }
}

function openPolicyModal(pid) {
  EDITING_POLICY_ID = pid;
  const p = DICT.policy_params.find((x) => x.id === pid);
  if (!p) return;
  document.getElementById("policyModalErr").textContent = "";
  document.getElementById("pmCn").value = p.display_name_cn;
  document.getElementById("pmDefault").value = p.default_value || "";
  document.getElementById("pmMeaning").value = p.business_meaning;
  document.getElementById("pmDetail").value = p.detailed_explanation || p.business_meaning || "";
  document.getElementById("pmActor").value = getLastActor();
  document.getElementById("pmReason").value = "";
  document.getElementById("policyModal").classList.remove("hidden");
}

async function submitPolicyModal() {
  const actor = document.getElementById("pmActor").value.trim();
  const reason = document.getElementById("pmReason").value.trim();
  const meaning = document.getElementById("pmMeaning").value.trim();
  const detail = document.getElementById("pmDetail").value.trim();
  const errEl = document.getElementById("policyModalErr");
  if (!actor || reason.length < 4) { errEl.textContent = "请填写操作人与至少 4 个字的变更原因"; return; }
  if (!meaning || !detail) { errEl.textContent = "一句话含义与详细口径说明均不能为空"; return; }
  try {
    await apiJson(`/api/policies/${encodeURIComponent(EDITING_POLICY_ID)}`, {
      method: "PUT",
      body: JSON.stringify({
        updates: {
          display_name_cn: document.getElementById("pmCn").value.trim(),
          default_value: document.getElementById("pmDefault").value,
          business_meaning: meaning,
          detailed_explanation: detail,
        },
        actor,
        change_reason: reason,
      }),
    });
    rememberActor(actor);
    closeModal("policyModal");
    await refreshDictionary();
  } catch (exc) {
    errEl.textContent = exc.message;
  }
}

// 导出交互
function triggerBlobDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

async function downloadPost(url, payload, filename) {
  const resp = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  if (!resp.ok) {
    const d = await resp.json().catch(() => ({}));
    alert(d.error || "导出失败");
    return;
  }
  const blob = await resp.blob();
  triggerBlobDownload(blob, filename);
}

async function exportOfflineHtml() {
  await downloadPost("/api/export/html", {}, "data_dictionary.html");
}
async function exportStandardJson() {
  await downloadPost("/api/export/json", {}, "dictionary_snapshot.json");
}
async function exportFieldsCsv() {
  await downloadPost("/api/export/csv", {}, "dictionary_fields.csv");
}
function openXlsxModal() { document.getElementById("xlsxModal").classList.remove("hidden"); }
async function confirmExportXlsx() {
  const mode = document.getElementById("xlsxMode").value;
  const include_sample = document.getElementById("xlsxSample").value === "true";
  closeModal("xlsxModal");
  await downloadPost("/api/export/xlsx", { mode, include_sample }, `ddmrp_${mode}_template.xlsx`);
}

// 安全导入预览与提交
function openImportModal() {
  document.getElementById("impModalErr").textContent = "";
  document.getElementById("impPreviewBox").innerHTML = "";
  document.getElementById("btnImportCommit").disabled = true;
  document.getElementById("impActor").value = getLastActor();
  document.getElementById("impReason").value = "";
  document.getElementById("importModal").classList.remove("hidden");
}

function loadImportFile(ev) {
  const file = ev.target.files[0];
  if (!file) return;
  if (file.name.toLowerCase().endsWith(".csv")) document.getElementById("impFormat").value = "csv";
  else document.getElementById("impFormat").value = "json";
  const reader = new FileReader();
  reader.onload = () => { document.getElementById("impText").value = reader.result; };
  reader.readAsText(file, "utf-8");
}

async function runImportPreview() {
  const content = document.getElementById("impText").value;
  const format = document.getElementById("impFormat").value;
  const errEl = document.getElementById("impModalErr");
  const box = document.getElementById("impPreviewBox");
  errEl.textContent = "";
  try {
    const p = await apiJson("/api/import/preview", { method: "POST", body: JSON.stringify({ content, format }) });
    let h = `<div>共解析 <b>${p.total_rows}</b> 条 · 新增 <b>${p.create_count}</b> · 修改 <b>${p.update_count}</b> · 无变化 ${p.unchanged_count} · 错误 <b style="color:#dc2626">${p.error_count}</b></div>`;
    if (p.errors.length) {
      h += `<ul style="color:#dc2626">${p.errors.map((e) => `<li>第 ${e.row} 行 (${esc(e.id)}): ${esc(e.error)}</li>`).join("")}</ul>`;
    }
    p.creates.forEach((c) => { h += `<div>[新增] <code>${esc(c.record.id)}</code> — ${esc(c.record.display_name_cn)}</div>`; });
    p.updates.forEach((u) => {
      const ks = Object.entries(u.diff).map(([k, v]) => `${k}: ${JSON.stringify(v.before)}→${JSON.stringify(v.after)}`).join("; ");
      h += `<div>[修改] <code>${esc(u.id)}</code> (${u.impacts_code ? "⚠️影响程序" : "说明"}): ${esc(ks)}</div>`;
    });
    box.innerHTML = h;
    document.getElementById("btnImportCommit").disabled = !p.can_commit;
  } catch (exc) {
    errEl.textContent = exc.message;
    document.getElementById("btnImportCommit").disabled = true;
  }
}

async function commitImport() {
  const actor = document.getElementById("impActor").value.trim();
  const reason = document.getElementById("impReason").value.trim();
  const errEl = document.getElementById("impModalErr");
  if (!actor || reason.length < 4) { errEl.textContent = "请填写操作人与至少 4 个字的导入说明"; return; }
  try {
    await apiJson("/api/import/commit", {
      method: "POST",
      body: JSON.stringify({
        content: document.getElementById("impText").value,
        format: document.getElementById("impFormat").value,
        actor,
        change_reason: reason,
      }),
    });
    rememberActor(actor);
    closeModal("importModal");
    await refreshDictionary();
  } catch (exc) {
    errEl.textContent = exc.message;
  }
}

refreshDictionary().catch((e) => alert("初始化加载失败: " + e.message));
