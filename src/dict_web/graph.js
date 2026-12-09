// DDMRP 数据字典纯原生 SVG 局部图引擎（在线工作台与离线 HTML 单文件共用唯一源码）
// 严格遵守：零第三方依赖、零外部网络请求、严禁全量毛线球图。

(function (global) {
  "use strict";

  const SVG_NS = "http" + "://www.w3.org/2000/svg";

  const ROLE_TEXT = {
    solver_constraint: "直接参与求解",
    preprocess_derived: "参与前置换算",
    des_param: "排队仿真参数",
    report_audit: "仅报表与审计",
    reserved_unused: "预留暂未消费",
  };

  const KIND_STYLE = {
    input_csv: { accent: "#2563eb", fill: "#ffffff", badgeBg: "#eff6ff", badgeFg: "#1d4ed8", kindLabel: "输入字段" },
    policy_kv: { accent: "#0284c7", fill: "#f0f9ff", badgeBg: "#e0f2fe", badgeFg: "#0369a1", kindLabel: "全局策略" },
    derived_metric_group: { accent: "#7c3aed", fill: "#faf5ff", badgeBg: "#f3e8ff", badgeFg: "#6d28d9", kindLabel: "衍生指标" },
    output_csv: { accent: "#16a34a", fill: "#f0fdf4", badgeBg: "#dcfce7", badgeFg: "#15803d", kindLabel: "输出账单" },
  };

  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g, function (m) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m];
    });
  }

  function trunc(text, maxChars) {
    const s = String(text || "");
    if (s.length <= maxChars) return s;
    return s.slice(0, Math.max(1, maxChars - 1)) + "…";
  }

  function svgEl(tag, attrs, text) {
    const el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (attrs[k] !== undefined && attrs[k] !== null) {
          el.setAttribute(k, String(attrs[k]));
        }
      });
    }
    if (text !== undefined && text !== null) {
      el.textContent = String(text);
    }
    return el;
  }

  function addSvgDefs(svg, prefix) {
    const defs = svgEl("defs");
    function mkArrow(id, color) {
      const m = svgEl("marker", {
        id: prefix + "_" + id,
        viewBox: "0 0 10 10",
        refX: "8.5",
        refY: "5",
        markerWidth: "7",
        markerHeight: "7",
        orient: "auto-start-reverse",
      });
      m.appendChild(svgEl("path", { d: "M 1 1.5 L 9 5 L 1 8.5 z", fill: color }));
      return m;
    }
    defs.appendChild(mkArrow("arrow_normal", "#64748b"));
    defs.appendChild(mkArrow("arrow_logic", "#7c3aed"));
    defs.appendChild(mkArrow("arrow_active", "#1d4ed8"));
    svg.appendChild(defs);
  }

  // =========================================================================
  // 1. 图 1：表级关系图（确定性星型分层布局 + 平行外键边合并）
  // =========================================================================
  function _tableSlot(obj) {
    const n = String(obj.name || obj.id || "");
    if (n.indexOf("01_items_master") >= 0) return { slot: "center", x: 432, y: 270 };
    if (n.indexOf("02_bom_edges") >= 0) return { slot: "left_top", x: 64, y: 162 };
    if (n.indexOf("04a_leadtime_bimodal") >= 0 || n.indexOf("04b_leadtime_params") >= 0) return { slot: "left_mid", x: 64, y: 270 };
    if (n.indexOf("04b_leadtime_history") >= 0 || n.indexOf("04a_leadtime_history") >= 0) return { slot: "left_bot", x: 64, y: 378 };
    if (n.indexOf("03a_") >= 0) return { slot: "right_top", x: 800, y: 162 };
    if (n.indexOf("03c_") >= 0) return { slot: "right_mid", x: 800, y: 270 };
    if (n.indexOf("03b_") >= 0) return { slot: "right_bot", x: 800, y: 378 };
    if (n.indexOf("05_warehouse") >= 0) return { slot: "bot_left", x: 292, y: 486 };
    if (n.indexOf("06_") >= 0) return { slot: "bot_right", x: 572, y: 486 };
    if (n.indexOf("07_global_policy") >= 0) return { slot: "top_policy", x: 432, y: 46 };
    return null;
  }

  function buildTableErGraphData(dictData, scope) {
    const chosenScope = scope === "generic" ? "generic" : "aerospace";
    const cardW = 198;
    const cardH = 66;
    const allObjs = (dictData && dictData.objects) || [];
    const allFields = (dictData && dictData.fields) || [];

    const scopeObjs = allObjs.filter(function (o) {
      return o.template_scope === chosenScope && (o.object_kind === "input_csv" || o.object_kind === "policy_kv");
    });
    const objMap = {};
    scopeObjs.forEach(function (o) { objMap[o.id] = o; });

    const fieldCountMap = {};
    allFields.forEach(function (f) {
      if (f.status !== "deprecated" && f.status !== "superseded") {
        fieldCountMap[f.object_id] = (fieldCountMap[f.object_id] || 0) + 1;
      }
    });

    const nodes = [];
    const fallbackObjs = [];
    scopeObjs.forEach(function (o) {
      const pos = _tableSlot(o);
      const nodeBase = {
        id: o.id,
        name: o.name,
        display_name_cn: o.display_name_cn,
        owner_dept: o.owner_dept,
        consumption_status: o.consumption_status || "active",
        object_kind: o.object_kind,
        description: o.description || "",
        relative_path: o.relative_path || "",
        field_count: fieldCountMap[o.id] || 0,
        w: cardW,
        h: cardH,
      };
      if (pos) {
        nodeBase.x = pos.x;
        nodeBase.y = pos.y;
        nodeBase.slot = pos.slot;
        nodes.push(nodeBase);
      } else {
        fallbackObjs.push(nodeBase);
      }
    });

    // 新增自定义表兜底排布到底部扩展行
    let maxY = 582;
    fallbackObjs.forEach(function (nb, idx) {
      const col = idx % 4;
      const row = Math.floor(idx / 4);
      nb.x = 64 + col * 246;
      nb.y = 588 + row * 94;
      nb.slot = "fallback";
      nodes.push(nb);
      maxY = Math.max(maxY, nb.y + cardH + 34);
    });

    // 提取并按 (source, target) 合并外键边
    const fkBuckets = {};
    allFields.forEach(function (f) {
      if (!f.foreign_key || !objMap[f.object_id]) return;
      const targetObjId = f.foreign_key.object_id;
      if (!objMap[targetObjId]) return;
      const edgeKey = f.object_id + "->" + targetObjId;
      if (!fkBuckets[edgeKey]) {
        fkBuckets[edgeKey] = {
          id: "fk:" + edgeKey,
          source: f.object_id,
          target: targetObjId,
          columns: [],
          target_fields: [],
          dashed: false,
          edge_type: "foreign_key",
        };
      }
      if (fkBuckets[edgeKey].columns.indexOf(f.field_name) < 0) {
        fkBuckets[edgeKey].columns.push(f.field_name);
        fkBuckets[edgeKey].target_fields.push(f.foreign_key.field_name);
      }
    });

    const edges = Object.keys(fkBuckets).map(function (k) {
      const e = fkBuckets[k];
      e.label = e.columns.join(" / ");
      return e;
    });

    // 配套虚线逻辑关联边：表 3C -> 表 3A (demand_corr_group)
    if (objMap["aero.03c_demand_correlation"] && objMap["aero.03a_fg_plan_and_economics"]) {
      edges.push({
        id: "logic:aero.03c->aero.03a",
        source: "aero.03c_demand_correlation",
        target: "aero.03a_fg_plan_and_economics",
        columns: ["demand_corr_group"],
        target_fields: ["demand_corr_group"],
        label: "demand_corr_group",
        dashed: true,
        edge_type: "logical_group",
      });
    }

    return {
      scope: chosenScope,
      nodes: nodes,
      edges: edges,
      width: 1062,
      height: maxY,
    };
  }

  function _anchorPair(src, dst) {
    const sx = src.x + src.w / 2;
    const sy = src.y + src.h / 2;
    const dx = dst.x + dst.w / 2;
    const dy = dst.y + dst.h / 2;
    const vx = dx - sx;
    const vy = dy - sy;

    let x1, y1, x2, y2, cx1, cy1, cx2, cy2;
    if (Math.abs(vx) > Math.abs(vy) * 0.9) {
      // 水平方向主跨度
      if (vx >= 0) {
        x1 = src.x + src.w; y1 = sy;
        x2 = dst.x; y2 = dy;
      } else {
        x1 = src.x; y1 = sy;
        x2 = dst.x + dst.w; y2 = dy;
      }
      const midX = (x1 + x2) / 2;
      cx1 = midX; cy1 = y1;
      cx2 = midX; cy2 = y2;
    } else {
      // 垂直方向主跨度（如 03c -> 03a 或 01 -> 05/06）
      if (vy >= 0) {
        x1 = sx; y1 = src.y + src.h;
        x2 = dx; y2 = dst.y;
      } else {
        x1 = sx; y1 = src.y;
        x2 = dx; y2 = dst.y + dst.h;
      }
      const curveShift = src.slot === "right_mid" && dst.slot === "right_top" ? 28 : 0;
      const midY = (y1 + y2) / 2;
      cx1 = x1 + curveShift; cy1 = midY;
      cx2 = x2 + curveShift; cy2 = midY;
    }
    // 三次贝塞尔中点 t=0.5 计算供标签精确落位
    const lx = 0.125 * x1 + 0.375 * cx1 + 0.375 * cx2 + 0.125 * x2;
    const ly = 0.125 * y1 + 0.375 * cy1 + 0.375 * cy2 + 0.125 * y2;
    return {
      d: "M " + x1.toFixed(1) + "," + y1.toFixed(1) + " C " + cx1.toFixed(1) + "," + cy1.toFixed(1) + " " + cx2.toFixed(1) + "," + cy2.toFixed(1) + " " + x2.toFixed(1) + "," + y2.toFixed(1),
      lx: lx,
      ly: ly,
    };
  }

  function renderTableErGraph(svgHostEl, infoEl, dictData, opts) {
    const scope = (opts && opts.scope) || "aerospace";
    const graph = buildTableErGraphData(dictData, scope);
    const nodeById = {};
    graph.nodes.forEach(function (n) { nodeById[n.id] = n; });

    const svg = svgEl("svg", {
      viewBox: "0 0 " + graph.width + " " + graph.height,
      width: graph.width,
      height: graph.height,
      class: "ddmrp-svg-canvas",
    });
    addSvgDefs(svg, "er");

    // 顶部“全局策略配置区”背景框
    const policyZone = svgEl("g");
    policyZone.appendChild(svgEl("rect", {
      x: 34, y: 14, width: 994, height: 112, rx: 10,
      fill: "#f8fafc", stroke: "#94a3b8", "stroke-dasharray": "6,4", "stroke-width": "1.2",
    }));
    policyZone.appendChild(svgEl("text", {
      x: 52, y: 36, fill: "#475569", "font-size": "12", "font-weight": "700",
    }, "全局策略配置区（作用于全模型所有节点与仿真情景，免画放射性连线）"));
    svg.appendChild(policyZone);

    // 区域提示文字
    svg.appendChild(svgEl("text", { x: 64, y: 146, fill: "#64748b", "font-size": "11.5", "font-weight": "700" }, "左侧：结构与交期定义输入"));
    svg.appendChild(svgEl("text", { x: 800, y: 146, fill: "#64748b", "font-size": "11.5", "font-weight": "700" }, "右侧：需求计划与排期输入"));
    svg.appendChild(svgEl("text", { x: 292, y: 474, fill: "#64748b", "font-size": "11.5", "font-weight": "700" }, "下方：共享受控库区与瓶颈设备"));

    const edgeEls = [];
    const nodeEls = {};
    let activeHoverId = null;
    let selectedTableId = (opts && opts.selectedTableId) || (nodeById[scope === "generic" ? "gen.01_items_master" : "aero.01_items_master"] ? (scope === "generic" ? "gen.01_items_master" : "aero.01_items_master") : (graph.nodes[0] && graph.nodes[0].id));

    // 1. 绘制连线层（边在节点下层）
    const edgeLayer = svgEl("g");
    graph.edges.forEach(function (edge) {
      const src = nodeById[edge.source];
      const dst = nodeById[edge.target];
      if (!src || !dst) return;
      const geom = _anchorPair(src, dst);
      const grp = svgEl("g", { class: "er-edge-grp", "data-src": edge.source, "data-dst": edge.target });
      const baseColor = edge.dashed ? "#7c3aed" : "#64748b";
      const markerUrl = edge.dashed ? "url(#er_arrow_logic)" : "url(#er_arrow_normal)";
      const pathEl = svgEl("path", {
        d: geom.d,
        fill: "none",
        stroke: baseColor,
        "stroke-width": edge.dashed ? "1.8" : "2",
        "stroke-dasharray": edge.dashed ? "5,4" : null,
        "marker-end": markerUrl,
      });
      grp.appendChild(pathEl);

      // 边标签白色底衬胶囊
      const lblTxt = edge.label;
      const estW = Math.min(230, Math.max(58, lblTxt.length * 6.8 + 14));
      const pill = svgEl("rect", {
        x: (geom.lx - estW / 2).toFixed(1),
        y: (geom.ly - 10).toFixed(1),
        width: estW.toFixed(1),
        height: "19",
        rx: "9.5",
        fill: "#ffffff",
        stroke: edge.dashed ? "#ddd6fe" : "#cbd5e1",
        "stroke-width": "1",
      });
      const txt = svgEl("text", {
        x: geom.lx.toFixed(1),
        y: (geom.ly + 3.5).toFixed(1),
        "text-anchor": "middle",
        "font-size": "10.8",
        "font-family": "Consolas, monospace",
        fill: edge.dashed ? "#5b21b6" : "#334155",
      }, trunc(lblTxt, 32));
      txt.appendChild(svgEl("title", null, lblTxt));
      grp.appendChild(pill);
      grp.appendChild(txt);
      edgeLayer.appendChild(grp);
      edgeEls.push({ edge: edge, grp: grp, path: pathEl, markerNormal: markerUrl, colorNormal: baseColor });
    });
    svg.appendChild(edgeLayer);

    function updateTableInfo(oid) {
      const o = nodeById[oid];
      if (!o || !infoEl) return;
      const csMap = { active: "直接参与计算", partial: "核心列参与计算", reference_only: "仅档案参考（当前模型暂不读入）" };
      const outEdges = graph.edges.filter(function (e) { return e.source === oid; });
      const inEdges = graph.edges.filter(function (e) { return e.target === oid; });
      const edgeSummary = []
        .concat(outEdges.map(function (e) { return "指向 → <b>" + esc((nodeById[e.target] || {}).display_name_cn || e.target) + "</b> (<code>" + esc(e.label) + "</code>)"; }))
        .concat(inEdges.map(function (e) { return "被引用 ← <b>" + esc((nodeById[e.source] || {}).display_name_cn || e.source) + "</b> (<code>" + esc(e.label) + "</code>)"; }));
      infoEl.innerHTML =
        '<div class="graph-info-head"><div><b>' + esc(o.display_name_cn) + '</b> <code class="muted-code">' + esc(o.name) + '</code>' +
        (o.consumption_status === "reference_only" ? ' <span class="badge b-unused">仅档案参考</span>' : "") +
        '</div><button class="btn btn-sm btn-primary" data-jump-obj="' + esc(o.id) + '">前往字段目录查看本表全部字段 (' + o.field_count + ')</button></div>' +
        '<div class="graph-info-meta">牵头部门：<b>' + esc(o.owner_dept) + '</b> · 消费状态：<b>' + esc(csMap[o.consumption_status] || o.consumption_status) + '</b> · 文件路径：<code>' + esc(o.relative_path) + '</code></div>' +
        '<div class="graph-info-desc">' + esc(o.description) + '</div>' +
        '<div class="graph-info-links">' + (edgeSummary.length ? edgeSummary.join(" ｜ ") : (o.object_kind === "policy_kv" ? "全局策略键值对配置表，作用于模型全部情景与计算模块。" : "当前套件内无外键连线。")) + "</div>";

      const btn = infoEl.querySelector("[data-jump-obj]");
      if (btn && opts && opts.onJumpObject) {
        btn.addEventListener("click", function () { opts.onJumpObject(o.id); });
      }
    }

    function applyHoverHighlight(hoverId) {
      activeHoverId = hoverId;
      if (!hoverId) {
        Object.keys(nodeEls).forEach(function (nid) {
          const item = nodeEls[nid];
          item.grp.setAttribute("opacity", "1");
          item.rect.setAttribute("stroke", nid === selectedTableId ? "#1e3a8a" : (item.node.consumption_status === "reference_only" ? "#d97706" : "#94a3b8"));
          item.rect.setAttribute("stroke-width", nid === selectedTableId ? "2.4" : (item.node.slot === "center" ? "2" : "1.2"));
        });
        edgeEls.forEach(function (item) {
          item.grp.setAttribute("opacity", "1");
          item.path.setAttribute("stroke", item.colorNormal);
          item.path.setAttribute("marker-end", item.markerNormal);
          item.path.setAttribute("stroke-width", item.edge.dashed ? "1.8" : "2");
        });
        return;
      }
      const neighborSet = {};
      neighborSet[hoverId] = true;
      edgeEls.forEach(function (item) {
        const hit = item.edge.source === hoverId || item.edge.target === hoverId;
        if (hit) {
          neighborSet[item.edge.source] = true;
          neighborSet[item.edge.target] = true;
          item.grp.setAttribute("opacity", "1");
          item.path.setAttribute("stroke", "#1d4ed8");
          item.path.setAttribute("marker-end", "url(#er_arrow_active)");
          item.path.setAttribute("stroke-width", "2.6");
        } else {
          item.grp.setAttribute("opacity", "0.25");
          item.path.setAttribute("stroke", item.colorNormal);
          item.path.setAttribute("marker-end", item.markerNormal);
        }
      });
      Object.keys(nodeEls).forEach(function (nid) {
        const item = nodeEls[nid];
        const hit = Boolean(neighborSet[nid]);
        item.grp.setAttribute("opacity", hit ? "1" : "0.25");
        item.rect.setAttribute("stroke", nid === hoverId ? "#1d4ed8" : (hit ? "#3b82f6" : "#94a3b8"));
        item.rect.setAttribute("stroke-width", nid === hoverId ? "2.6" : "1.5");
      });
    }

    // 2. 绘制节点卡片层
    const nodeLayer = svgEl("g");
    graph.nodes.forEach(function (n) {
      const isCenter = n.slot === "center";
      const isRef = n.consumption_status === "reference_only";
      const isPol = n.object_kind === "policy_kv";
      const grp = svgEl("g", { class: "er-node-grp", style: "cursor:pointer" });
      grp.appendChild(svgEl("title", null, n.display_name_cn + " (" + n.name + ")\n牵头：" + n.owner_dept + "\n" + n.description));

      const cardFill = isCenter ? "#eff6ff" : (isRef ? "#fffbeb" : (isPol ? "#f0f9ff" : "#ffffff"));
      const cardStroke = isRef ? "#d97706" : (isCenter ? "#1d4ed8" : "#94a3b8");
      const rect = svgEl("rect", {
        x: n.x, y: n.y, width: n.w, height: n.h, rx: 10,
        fill: cardFill,
        stroke: cardStroke,
        "stroke-width": isCenter ? "2" : "1.2",
        "stroke-dasharray": isRef ? "5,3" : null,
      });
      grp.appendChild(rect);

      // 左侧状态色条
      grp.appendChild(svgEl("rect", {
        x: n.x, y: n.y + 6, width: 4.5, height: n.h - 12, rx: 2,
        fill: isRef ? "#d97706" : (isPol ? "#0284c7" : "#2563eb"),
      }));

      // 第 1 行：中文表名
      grp.appendChild(svgEl("text", {
        x: n.x + 12, y: n.y + 21,
        "font-size": "12.5", "font-weight": "700", fill: "#0f172a",
      }, trunc(n.display_name_cn, 13)));

      // 第 2 行：英文名 + 字段数徽标
      grp.appendChild(svgEl("text", {
        x: n.x + 12, y: n.y + 39,
        "font-size": "11", "font-family": "Consolas, monospace", fill: "#475569",
      }, trunc(n.name, 19)));
      grp.appendChild(svgEl("rect", {
        x: n.x + n.w - 48, y: n.y + 27, width: 40, height: 16, rx: 8,
        fill: "#e2e8f0",
      }));
      grp.appendChild(svgEl("text", {
        x: n.x + n.w - 28, y: n.y + 38.5, "text-anchor": "middle",
        "font-size": "10", "font-weight": "700", fill: "#334155",
      }, n.field_count + "列"));

      // 第 3 行：牵头部门 + 仅档案参考角标
      grp.appendChild(svgEl("text", {
        x: n.x + 12, y: n.y + 56,
        "font-size": "10.8", fill: "#64748b",
      }, trunc(n.owner_dept, isRef ? 10 : 17)));
      if (isRef) {
        grp.appendChild(svgEl("rect", {
          x: n.x + n.w - 72, y: n.y + 45, width: 64, height: 15, rx: 4,
          fill: "#fef3c7", stroke: "#f59e0b", "stroke-width": "0.8",
        }));
        grp.appendChild(svgEl("text", {
          x: n.x + n.w - 40, y: n.y + 56, "text-anchor": "middle",
          "font-size": "9.8", "font-weight": "700", fill: "#92400e",
        }, "仅档案参考"));
      }

      grp.addEventListener("mouseenter", function () { applyHoverHighlight(n.id); });
      grp.addEventListener("mouseleave", function () { applyHoverHighlight(null); });
      grp.addEventListener("click", function () {
        selectedTableId = n.id;
        updateTableInfo(n.id);
        applyHoverHighlight(activeHoverId);
      });
      grp.addEventListener("dblclick", function () {
        if (opts && opts.onJumpObject) opts.onJumpObject(n.id);
      });

      nodeLayer.appendChild(grp);
      nodeEls[n.id] = { node: n, grp: grp, rect: rect };
    });
    svg.appendChild(nodeLayer);

    svgHostEl.innerHTML = "";
    svgHostEl.appendChild(svg);
    if (selectedTableId && nodeById[selectedTableId]) {
      updateTableInfo(selectedTableId);
      applyHoverHighlight(null);
    }
  }

  // =========================================================================
  // 2. 图 2：单字段双向影响图（防环 BFS + 衍生层最长距离分层 + 三次贝塞尔曲线）
  // =========================================================================
  function buildFieldImpactGraphData(dictData, centerFieldId, direction, maxHops) {
    const fields = (dictData && dictData.fields) || [];
    const objs = (dictData && dictData.objects) || [];
    const fieldMap = {};
    const objMap = {};
    fields.forEach(function (f) { fieldMap[f.id] = f; });
    objs.forEach(function (o) { objMap[o.id] = o; });

    const dir = direction === "forward" || direction === "backward" ? direction : "both";
    const hops = Math.max(1, Math.min(5, Number(maxHops || 3)));
    const nodeLimit = hops <= 3 ? 25 : 40;

    if (!centerFieldId || !fieldMap[centerFieldId]) {
      return {
        centerId: centerFieldId || "",
        nodes: [],
        edges: [],
        columns: [],
        truncatedCount: 0,
        nodeLimit: nodeLimit,
        width: 780,
        height: 260,
        emptyReason: "未在字典中找到指定字段",
      };
    }

    // 构造上下游邻接表
    const upAdj = {};
    const downAdj = {};
    fields.forEach(function (f) {
      const ups = (f.upstream_field_ids || []).filter(function (u) { return Boolean(fieldMap[u]); });
      upAdj[f.id] = ups;
      ups.forEach(function (u) {
        if (!downAdj[u]) downAdj[u] = [];
        if (downAdj[u].indexOf(f.id) < 0) downAdj[u].push(f.id);
      });
    });

    const included = {};
    included[centerFieldId] = true;
    let totalNodes = 1;
    let truncatedTotal = 0;
    const truncatedByNode = {};
    const collectedEdgeMap = {};

    function runBfs(adj, isForward) {
      const visited = {};
      visited[centerFieldId] = true;
      const queue = [{ id: centerFieldId, depth: 0 }];
      while (queue.length > 0) {
        const cur = queue.shift();
        if (cur.depth >= hops) continue;
        const neighbors = adj[cur.id] || [];
        for (let i = 0; i < neighbors.length; i++) {
          const nxt = neighbors[i];
          if (!visited[nxt]) {
            if (!included[nxt]) {
              if (totalNodes >= nodeLimit) {
                truncatedTotal += 1;
                truncatedByNode[cur.id] = (truncatedByNode[cur.id] || 0) + 1;
                continue;
              }
              included[nxt] = true;
              totalNodes += 1;
            }
            visited[nxt] = true;
            queue.push({ id: nxt, depth: cur.depth + 1 });
          }
          const srcId = isForward ? cur.id : nxt;
          const dstId = isForward ? nxt : cur.id;
          if (included[srcId] && included[dstId] && srcId !== dstId) {
            collectedEdgeMap[srcId + "->" + dstId] = { source: srcId, target: dstId };
          }
        }
      }
    }

    if (dir === "backward" || dir === "both") runBfs(upAdj, false);
    if (dir === "forward" || dir === "both") runBfs(downAdj, true);

    // 补充已纳入节点之间的诱导连线（使同一视图下路径关系完整）
    const includedIds = Object.keys(included);
    includedIds.forEach(function (fid) {
      (upAdj[fid] || []).forEach(function (u) {
        if (included[u] && u !== fid) {
          if (dir === "both" || collectedEdgeMap[u + "->" + fid]) {
            collectedEdgeMap[u + "->" + fid] = { source: u, target: fid };
          }
        }
      });
    });

    const edges = Object.keys(collectedEdgeMap).map(function (k) { return collectedEdgeMap[k]; });

    // 按三大业务大区与衍生层最长上游距离计算列归属 colIndex
    const derivedDist = {};
    includedIds.forEach(function (fid) {
      const o = objMap[fieldMap[fid].object_id] || {};
      if (o.object_kind === "derived_metric_group") {
        derivedDist[fid] = 1;
      }
    });
    const derivedIds = Object.keys(derivedDist);
    // 最多放松 N 轮防止环路死循环
    for (let pass = 0; pass < derivedIds.length; pass++) {
      let changed = false;
      edges.forEach(function (e) {
        const oSrc = objMap[fieldMap[e.source].object_id] || {};
        const oDst = objMap[fieldMap[e.target].object_id] || {};
        if (oSrc.object_kind === "derived_metric_group" && oDst.object_kind === "derived_metric_group") {
          const cand = Math.min(derivedIds.length, (derivedDist[e.source] || 1) + 1);
          if (cand > (derivedDist[e.target] || 1)) {
            derivedDist[e.target] = cand;
            changed = true;
          }
        }
      });
      if (!changed) break;
    }

    let maxDerivedCol = 0;
    derivedIds.forEach(function (fid) {
      if (derivedDist[fid] > maxDerivedCol) maxDerivedCol = derivedDist[fid];
    });
    const hasDerived = derivedIds.length > 0;
    const outBaseCol = hasDerived ? maxDerivedCol : 0;

    // 同样将最长上游距离自动分列逻辑应用于 output_csv（避免多张表及表内二级派生指标同列堆叠回环）
    const outputDist = {};
    includedIds.forEach(function (fid) {
      const o = objMap[fieldMap[fid].object_id] || {};
      if (o.object_kind === "output_csv") {
        outputDist[fid] = 1;
      }
    });
    const outputIds = Object.keys(outputDist);
    for (let pass = 0; pass < outputIds.length; pass++) {
      let changed = false;
      edges.forEach(function (e) {
        const oSrc = objMap[fieldMap[e.source].object_id] || {};
        const oDst = objMap[fieldMap[e.target].object_id] || {};
        if (oSrc.object_kind === "output_csv" && oDst.object_kind === "output_csv") {
          const cand = Math.min(outputIds.length, (outputDist[e.source] || 1) + 1);
          if (cand > (outputDist[e.target] || 1)) {
            outputDist[e.target] = cand;
            changed = true;
          }
        }
      });
      if (!changed) break;
    }

    // 分组进列并压缩全空列以保证紧凑无空白间隔
    const rawCols = {};
    includedIds.forEach(function (fid) {
      const f = fieldMap[fid];
      const o = objMap[f.object_id] || {};
      const okind = o.object_kind || "input_csv";
      let rawCol = 0;
      if (okind === "derived_metric_group") rawCol = derivedDist[fid] || 1;
      else if (okind === "output_csv") rawCol = outBaseCol + (outputDist[fid] || 1);
      if (!rawCols[rawCol]) rawCols[rawCol] = [];
      rawCols[rawCol].push(fid);
    });

    const sortedColKeys = Object.keys(rawCols).map(Number).sort(function (a, b) { return a - b; });
    const cardW = 222;
    const cardH = 62;
    const colGap = 94;
    const rowGap = 20;
    const padX = 34;
    const rightPad = 76;
    const headerY = 58;

    const nodes = [];
    const columns = [];
    let maxRowsInCol = 1;

    sortedColKeys.forEach(function (rk, visualIdx) {
      const fids = rawCols[rk].slice().sort(function (a, b) {
        const fa = fieldMap[a];
        const fb = fieldMap[b];
        const oa = (objMap[fa.object_id] || {}).name || "";
        const ob = (objMap[fb.object_id] || {}).name || "";
        if (oa !== ob) return oa < ob ? -1 : 1;
        return fa.field_name < fb.field_name ? -1 : (fa.field_name > fb.field_name ? 1 : 0);
      });
      maxRowsInCol = Math.max(maxRowsInCol, fids.length);

      let colTitle = "原始输入字段";
      const sampleKind = (objMap[fieldMap[fids[0]].object_id] || {}).object_kind;
      if (sampleKind === "derived_metric_group") {
        colTitle = rk <= 1 ? "中间计算指标" : "中间汇总指标 (L" + rk + ")";
      } else if (sampleKind === "output_csv") {
        const outLevel = rk - outBaseCol;
        if (outLevel <= 1) colTitle = "决策输出账单";
        else if (outLevel === 2) colTitle = "综合汇总账单";
        else colTitle = "综合汇总账单 (L" + outLevel + ")";
      }

      const colX = padX + visualIdx * (cardW + colGap);
      columns.push({ index: visualIdx, title: colTitle, x: colX, count: fids.length });

      fids.forEach(function (fid, rIdx) {
        const f = fieldMap[fid];
        const o = objMap[f.object_id] || {};
        nodes.push({
          id: fid,
          field_name: f.field_name,
          display_name_cn: f.display_name_cn,
          object_id: f.object_id,
          object_name: o.name || f.object_id,
          object_cn: o.display_name_cn || f.object_id,
          object_kind: o.object_kind || "input_csv",
          unit_code: f.unit_code || "NONE",
          business_meaning: f.business_meaning || "",
          calculation_formula: f.calculation_formula || "",
          consumed_by: f.consumed_by || [],
          implementation_role: f.implementation_role || "report_audit",
          math_symbol: f.math_symbol || "",
          is_center: fid === centerFieldId,
          truncated_children: truncatedByNode[fid] || 0,
          col: visualIdx,
          row: rIdx,
          x: colX,
          y: headerY + rIdx * (cardH + rowGap),
          w: cardW,
          h: cardH,
        });
      });
    });

    // 若仅含中心单节点（无任何血缘），将其置中并附中文友好说明
    let emptyReason = "";
    const centerField = fieldMap[centerFieldId];
    const centerObj = objMap[centerField.object_id] || {};
    if (nodes.length === 1) {
      nodes[0].x = 290;
      nodes[0].y = 108;
      if (columns[0]) columns[0].x = 290;
      if (centerField.implementation_role === "reserved_unused" || centerObj.consumption_status === "reference_only") {
        emptyReason = "该字段标记为「预留暂未消费」，仅供档案留存，当前优化引擎与输出账单均未引用。";
      } else if (centerObj.object_kind === "output_csv") {
        emptyReason = "该输出账单列暂未登记上游输入来源字段，属于综合汇总或情景标签列。";
      } else {
        emptyReason = "该字段暂无已登记的上游来源或下游衍生指标链接（多为说明文案、主键或直接求解输入参数）。";
      }
    }

    const totalW = nodes.length === 1 ? 800 : Math.max(760, padX + rightPad + sortedColKeys.length * cardW + Math.max(0, sortedColKeys.length - 1) * colGap);
    const totalH = nodes.length === 1 ? 260 : Math.max(290, headerY + maxRowsInCol * cardH + Math.max(0, maxRowsInCol - 1) * rowGap + 44);

    return {
      centerId: centerFieldId,
      direction: dir,
      maxHops: hops,
      nodeLimit: nodeLimit,
      truncatedCount: truncatedTotal,
      nodes: nodes,
      edges: edges,
      columns: columns,
      width: totalW,
      height: totalH,
      emptyReason: emptyReason,
    };
  }

  function renderFieldImpactGraph(svgHostEl, infoEl, bannerEl, dictData, opts) {
    const centerId = opts.centerId;
    const direction = opts.direction || "both";
    const maxHops = opts.maxHops || 3;
    const graph = buildFieldImpactGraphData(dictData, centerId, direction, maxHops);

    const nodeById = {};
    graph.nodes.forEach(function (n) { nodeById[n.id] = n; });
    const unitMap = {};
    ((dictData && dictData.units) || []).forEach(function (u) { unitMap[u.code] = u; });

    if (bannerEl) {
      const truncNote = graph.truncatedCount > 0
        ? '<span class="badge b-warn">局部节点已达上限 ' + graph.nodeLimit + "，已折叠截断末端 " + graph.truncatedCount + " 个扩展节点（已在对应卡片右侧标注“还有 N 个节点”）</span>"
        : '<span class="badge b-ok">已展示当前条件全部连通节点：共 ' + graph.nodes.length + " 个节点 · " + graph.edges.length + " 条血缘边</span>";
      bannerEl.innerHTML = truncNote;
    }

    const svg = svgEl("svg", {
      viewBox: "0 0 " + graph.width + " " + graph.height,
      width: graph.width,
      height: graph.height,
      class: "ddmrp-svg-canvas",
    });
    addSvgDefs(svg, "imp");

    // 列标题背景条
    graph.columns.forEach(function (col) {
      svg.appendChild(svgEl("rect", {
        x: col.x, y: 14, width: 222, height: 28, rx: 6,
        fill: "#f1f5f9", stroke: "#cbd5e1", "stroke-width": "1",
      }));
      svg.appendChild(svgEl("text", {
        x: col.x + 111, y: 32, "text-anchor": "middle",
        "font-size": "12", "font-weight": "700", fill: "#1e3a8a",
      }, col.title + " (" + col.count + ")"));
    });

    // 若为单节点空链路，绘制左右直观提示说明
    if (graph.nodes.length === 1 && graph.emptyReason) {
      svg.appendChild(svgEl("rect", {
        x: 70, y: 186, width: 660, height: 48, rx: 8,
        fill: "#fffbeb", stroke: "#fcd34d", "stroke-dasharray": "5,3", "stroke-width": "1",
      }));
      svg.appendChild(svgEl("text", {
        x: 400, y: 214, "text-anchor": "middle",
        "font-size": "12.5", "font-weight": "600", fill: "#92400e",
      }, graph.emptyReason));
    }

    // 绘制三次贝塞尔血缘曲线
    const subUp = {};
    const subDown = {};
    const edgeVisuals = [];
    const nodeVisuals = {};
    const edgeLayer = svgEl("g");

    graph.edges.forEach(function (e) {
      const s = nodeById[e.source];
      const d = nodeById[e.target];
      if (!s || !d) return;
      if (!subDown[e.source]) subDown[e.source] = [];
      subDown[e.source].push(e.target);
      if (!subUp[e.target]) subUp[e.target] = [];
      subUp[e.target].push(e.source);

      let x1 = s.x + s.w;
      let y1 = s.y + s.h / 2;
      let x2 = d.x;
      let y2 = d.y + d.h / 2;
      let pathD;
      if (s.col === d.col) {
        // 极端防同列兜底：向右侧弯曲避免遮挡节点文本
        const arc = 42;
        x1 = s.x + s.w;
        x2 = d.x + d.w;
        pathD = "M " + x1 + "," + y1 + " C " + (x1 + arc) + "," + y1 + " " + (x2 + arc) + "," + y2 + " " + x2 + "," + y2;
      } else {
        // 跨越多列时增加温和纵向避让弧度，降低经过中间列节点卡片的概率
        const colSpan = Math.abs(d.col - s.col);
        const midX = (x1 + x2) / 2;
        const arcY = colSpan > 1 ? (s.row <= d.row ? -26 : 26) : 0;
        pathD = "M " + x1 + "," + y1 + " C " + midX + "," + (y1 + arcY) + " " + midX + "," + (y2 + arcY) + " " + x2 + "," + y2;
      }
      const p = svgEl("path", {
        d: pathD,
        fill: "none",
        stroke: "#94a3b8",
        "stroke-width": "1.8",
        "marker-end": "url(#imp_arrow_normal)",
      });
      edgeLayer.appendChild(p);
      edgeVisuals.push({ source: e.source, target: e.target, path: p });
    });
    svg.appendChild(edgeLayer);

    function collectConnectedPath(startId) {
      const keepNodes = {};
      keepNodes[startId] = true;
      function walk(adj) {
        const seen = {};
        seen[startId] = true;
        const q = [startId];
        while (q.length) {
          const cur = q.shift();
          (adj[cur] || []).forEach(function (nxt) {
            keepNodes[nxt] = true;
            if (!seen[nxt]) {
              seen[nxt] = true;
              q.push(nxt);
            }
          });
        }
      }
      walk(subUp);
      walk(subDown);
      return keepNodes;
    }

    function applyImpactHover(hoverId) {
      if (!hoverId) {
        Object.keys(nodeVisuals).forEach(function (nid) { nodeVisuals[nid].grp.setAttribute("opacity", "1"); });
        edgeVisuals.forEach(function (ev) {
          ev.path.setAttribute("opacity", "1");
          ev.path.setAttribute("stroke", "#94a3b8");
          ev.path.setAttribute("stroke-width", "1.8");
          ev.path.setAttribute("marker-end", "url(#imp_arrow_normal)");
        });
        return;
      }
      const pathSet = collectConnectedPath(hoverId);
      Object.keys(nodeVisuals).forEach(function (nid) {
        nodeVisuals[nid].grp.setAttribute("opacity", pathSet[nid] ? "1" : "0.2");
      });
      edgeVisuals.forEach(function (ev) {
        const hit = pathSet[ev.source] && pathSet[ev.target];
        ev.path.setAttribute("opacity", hit ? "1" : "0.18");
        ev.path.setAttribute("stroke", hit ? "#1d4ed8" : "#94a3b8");
        ev.path.setAttribute("stroke-width", hit ? "2.5" : "1.6");
        ev.path.setAttribute("marker-end", hit ? "url(#imp_arrow_active)" : "url(#imp_arrow_normal)");
      });
    }

    function updateFieldInfo(fid) {
      const nd = nodeById[fid];
      if (!nd || !infoEl) return;
      const u = unitMap[nd.unit_code] || { label_cn: nd.unit_code };
      const st = KIND_STYLE[nd.object_kind] || KIND_STYLE.input_csv;
      infoEl.innerHTML =
        '<div class="graph-info-head"><div><span class="badge" style="background:' + st.badgeBg + ";color:" + st.badgeFg + '">' + esc(st.kindLabel) + "</span> <b>" + esc(nd.display_name_cn) + "</b>" +
        (nd.unit_code === "CNY_WAN" ? ' <span class="badge b-wan">⚠️ 万元</span>' : "") +
        '</div><div class="impact-btn-pair">' +
        '<button class="btn btn-sm btn-primary" data-recenter="' + esc(nd.id) + '">以它为中心重画影响图</button>' +
        '<button class="btn btn-sm btn-light" data-jump-fld="' + esc(nd.id) + '">跳回字段目录看完整详情</button>' +
        "</div></div>" +
        '<div class="graph-info-meta">所属表：<b>' + esc(nd.object_cn) + "</b> (<code>" + esc(nd.object_name + "." + nd.field_name) + "</code>) · 单位：<b>" + esc(u.label_cn) + "</b> (<code>" + esc(nd.unit_code) + "</code>) · 作用：<b>" + esc(ROLE_TEXT[nd.implementation_role] || nd.implementation_role) + "</b></div>" +
        '<div class="graph-info-desc">含义：' + esc(nd.business_meaning) + "</div>" +
        '<div class="graph-info-links">公式：<code>' + esc(nd.calculation_formula || "原始输入/直接定义无衍生公式") + "</code> ｜ 消费模块：" + esc((nd.consumed_by || []).join(", ") || "当前代码未消费") + "</div>";

      const bRec = infoEl.querySelector("[data-recenter]");
      if (bRec && opts.onSelectCenter) {
        bRec.addEventListener("click", function () { opts.onSelectCenter(nd.id); });
      }
      const bJump = infoEl.querySelector("[data-jump-fld]");
      if (bJump && opts.onJumpField) {
        bJump.addEventListener("click", function () { opts.onJumpField(nd.id); });
      }
    }

    // 绘制字段卡片节点
    const nodeLayer = svgEl("g");
    graph.nodes.forEach(function (n) {
      const st = KIND_STYLE[n.object_kind] || KIND_STYLE.input_csv;
      const grp = svgEl("g", { style: "cursor:pointer" });
      grp.appendChild(svgEl("title", null, n.display_name_cn + "\n" + n.object_name + "." + n.field_name + "\n公式: " + (n.calculation_formula || "-")));

      if (n.is_center) {
        grp.appendChild(svgEl("rect", {
          x: n.x - 4, y: n.y - 4, width: n.w + 8, height: n.h + 8, rx: 11,
          fill: "none", stroke: "#1e3a8a", "stroke-width": "2.2",
        }));
      }

      const rect = svgEl("rect", {
        x: n.x, y: n.y, width: n.w, height: n.h, rx: 8,
        fill: n.is_center ? "#eff6ff" : st.fill,
        stroke: n.is_center ? "#1e3a8a" : "#94a3b8",
        "stroke-width": n.is_center ? "2.4" : "1.2",
      });
      grp.appendChild(rect);

      // 左边框角色色条
      grp.appendChild(svgEl("rect", {
        x: n.x, y: n.y + 4, width: 5, height: n.h - 8, rx: 2,
        fill: st.accent,
      }));

      // 第 1 行：中文名 + 若 CNY_WAN 则显示醒目红标 万元
      const isWan = n.unit_code === "CNY_WAN";
      grp.appendChild(svgEl("text", {
        x: n.x + 12, y: n.y + 20,
        "font-size": "12.5", "font-weight": "700", fill: "#0f172a",
      }, trunc(n.display_name_cn, isWan ? 11 : 14)));
      if (isWan) {
        grp.appendChild(svgEl("rect", {
          x: n.x + n.w - 42, y: n.y + 8, width: 34, height: 16, rx: 8,
          fill: "#fef2f2", stroke: "#ef4444", "stroke-width": "0.9",
        }));
        grp.appendChild(svgEl("text", {
          x: n.x + n.w - 25, y: n.y + 19.5, "text-anchor": "middle",
          "font-size": "9.8", "font-weight": "700", fill: "#dc2626",
        }, "万元"));
      }

      // 第 2 行：表名.字段名
      grp.appendChild(svgEl("text", {
        x: n.x + 12, y: n.y + 38,
        "font-size": "10.6", "font-family": "Consolas, monospace", fill: "#475569",
      }, trunc(n.object_name + "." + n.field_name, 26)));

      // 第 3 行：角色与截断徽标
      grp.appendChild(svgEl("text", {
        x: n.x + 12, y: n.y + 54,
        "font-size": "10.5", fill: st.accent, "font-weight": "600",
      }, st.kindLabel + " · " + (ROLE_TEXT[n.implementation_role] || n.implementation_role)));

      if (n.truncated_children > 0) {
        grp.appendChild(svgEl("rect", {
          x: n.x + n.w - 80, y: n.y + n.h - 19, width: 74, height: 15, rx: 7.5,
          fill: "#fffbeb", stroke: "#f59e0b", "stroke-width": "0.9",
        }));
        grp.appendChild(svgEl("text", {
          x: n.x + n.w - 43, y: n.y + n.h - 8, "text-anchor": "middle",
          "font-size": "9.5", "font-weight": "700", fill: "#92400e",
        }, "还有 " + n.truncated_children + " 个节点"));
      }

      grp.addEventListener("mouseenter", function () { applyImpactHover(n.id); });
      grp.addEventListener("mouseleave", function () { applyImpactHover(null); });
      grp.addEventListener("click", function () { updateFieldInfo(n.id); });
      grp.addEventListener("dblclick", function () {
        if (opts.onSelectCenter) opts.onSelectCenter(n.id);
      });

      nodeLayer.appendChild(grp);
      nodeVisuals[n.id] = { node: n, grp: grp, rect: rect };
    });
    svg.appendChild(nodeLayer);

    svgHostEl.innerHTML = "";
    svgHostEl.appendChild(svg);
    updateFieldInfo(centerId);
  }

  // =========================================================================
  // 3. 统一挂载控制器（同时供在线工作台与离线 HTML 调用）
  // =========================================================================
  function mountLineageGraphs(hostEl, dictData, opts) {
    if (!hostEl || !dictData) return null;
    const options = opts || {};
    const fields = dictData.fields || [];
    const objs = dictData.objects || [];
    const objMap = {};
    const fieldMap = {};
    objs.forEach(function (o) { objMap[o.id] = o; });
    fields.forEach(function (f) { fieldMap[f.id] = f; });

    const defaultCenter =
      (options.initialCenterFieldId && fieldMap[options.initialCenterFieldId])
        ? options.initialCenterFieldId
        : (fieldMap["out.table1_financial_efficiency.全口径年化供应链成本_万元"]
          ? "out.table1_financial_efficiency.全口径年化供应链成本_万元"
          : (fieldMap["aero.01_items_master.purchase_price"]
            ? "aero.01_items_master.purchase_price"
            : ((fields[0] && fields[0].id) || "")));

    const state = {
      scope: options.initialScope || "aerospace",
      selectedTableId: null,
      centerId: defaultCenter,
      direction: options.initialDirection || "both",
      maxHops: options.initialHops || 3,
      searchFilter: "",
    };

    hostEl.innerHTML =
      '<div class="graph-stack">' +
        '<div class="panel graph-panel">' +
          '<div class="panel-head">' +
            '<div><h3>图 1：表级关系图（Table ER Local Graph）</h3><span class="graph-sub">点击选中表查看外键清单，双击直接跳至字段目录；平行外键自动合并为单线</span></div>' +
            '<div class="graph-toolbar">' +
              '<button class="btn btn-sm ' + (state.scope === "aerospace" ? "btn-primary" : "btn-light") + '" data-er-scope="aerospace">商业航天 10 表</button>' +
              '<button class="btn btn-sm ' + (state.scope === "generic" ? "btn-primary" : "btn-light") + '" data-er-scope="generic">通用基线 9 表</button>' +
            '</div>' +
          '</div>' +
          '<div class="graph-legend">' +
            '<span><i class="lg-line lg-solid"></i>实线：外键引用（已合并平行列）</span>' +
            '<span><i class="lg-line lg-dash"></i>虚线：分组逻辑关联 (demand_corr_group)</span>' +
            '<span><i class="lg-box lg-ref"></i>虚线黄底：仅档案参考表（当前未读入求解）</span>' +
          '</div>' +
          '<div class="svg-scroll-wrap" data-er-svg></div>' +
          '<div class="graph-info-card" data-er-info></div>' +
        '</div>' +
        '<div class="panel graph-panel">' +
          '<div class="panel-head">' +
            '<div><h3>图 2：单字段双向影响图（Field Bidirectional Impact Graph）</h3><span class="graph-sub">左列原始输入 → 中列衍生指标按最长跳数分列 → 右列输出账单；双击任意节点顺藤摸瓜</span></div>' +
            '<div class="graph-toolbar">' +
              '<button class="btn btn-sm btn-light" data-imp-reset>重置视图</button>' +
            '</div>' +
          '</div>' +
          '<div class="filter-bar graph-control-bar">' +
            '<input type="search" data-imp-search placeholder="模糊筛选字段（列名/中文名/表名）..." style="min-width:210px" />' +
            '<select data-imp-select style="min-width:280px;max-width:420px;flex:1"></select>' +
            '<select data-imp-dir>' +
              '<option value="both">双向全链路</option>' +
              '<option value="forward">仅查影响谁（正向 →）</option>' +
              '<option value="backward">仅查由谁算（← 反向）</option>' +
            '</select>' +
            '<select data-imp-hops>' +
              '<option value="2">2 跳</option>' +
              '<option value="3" selected>3 跳（默认）</option>' +
              '<option value="5">全部（最多 5 跳）</option>' +
            '</select>' +
          '</div>' +
          '<div class="graph-examples">' +
            '<span class="ex-label">一键典型场景：</span>' +
            '<button class="btn btn-sm btn-light" data-ex-id="aero.01_items_master.purchase_price" data-ex-dir="forward">示例：采购单价影响链（正向）</button>' +
            '<button class="btn btn-sm btn-light" data-ex-id="aero.03a_fg_plan_and_economics.plan_fulfillment_gamma" data-ex-dir="forward">示例：计划兑现率影响链（正向）</button>' +
            '<button class="btn btn-sm btn-light" data-ex-id="out.table1_financial_efficiency.全口径年化供应链成本_万元" data-ex-dir="backward">示例：全口径供应链成本溯源（反向）</button>' +
            '<button class="btn btn-sm btn-light" data-ex-id="out.table4b_buffer_plan_detail.TOR_红区" data-ex-dir="backward">示例：红区 TOR 溯源（反向）</button>' +
          '</div>' +
          '<div class="graph-legend">' +
            '<span><i class="lg-dot" style="background:#2563eb"></i>输入字段</span>' +
            '<span><i class="lg-dot" style="background:#7c3aed"></i>衍生计算指标</span>' +
            '<span><i class="lg-dot" style="background:#16a34a"></i>输出账单指标</span>' +
            '<span><i class="lg-dot" style="background:#1e3a8a"></i>当前中心（深蓝双框）</span>' +
            '<span data-imp-banner></span>' +
          '</div>' +
          '<div class="svg-scroll-wrap" data-imp-svg></div>' +
          '<div class="graph-info-card" data-imp-info></div>' +
        '</div>' +
      '</div>';

    const erSvgEl = hostEl.querySelector("[data-er-svg]");
    const erInfoEl = hostEl.querySelector("[data-er-info]");
    const impSearchEl = hostEl.querySelector("[data-imp-search]");
    const impSelectEl = hostEl.querySelector("[data-imp-select]");
    const impDirEl = hostEl.querySelector("[data-imp-dir]");
    const impHopsEl = hostEl.querySelector("[data-imp-hops]");
    const impBannerEl = hostEl.querySelector("[data-imp-banner]");
    const impSvgEl = hostEl.querySelector("[data-imp-svg]");
    const impInfoEl = hostEl.querySelector("[data-imp-info]");

    function populateCenterSelect() {
      const q = state.searchFilter.trim().toLowerCase();
      let matched = fields.filter(function (f) {
        if (!q) return true;
        const o = objMap[f.object_id] || {};
        const hay = [f.field_name, f.display_name_cn, o.name, o.display_name_cn].join(" ").toLowerCase();
        return hay.indexOf(q) >= 0;
      });
      if (state.centerId && fieldMap[state.centerId] && !matched.some(function (f) { return f.id === state.centerId; })) {
        matched = [fieldMap[state.centerId]].concat(matched);
      }
      impSelectEl.innerHTML = matched.map(function (f) {
        const o = objMap[f.object_id] || {};
        return '<option value="' + esc(f.id) + '">' + esc((o.name || f.object_id) + "." + f.field_name + " — " + f.display_name_cn) + "</option>";
      }).join("");
      if (state.centerId && fieldMap[state.centerId]) {
        impSelectEl.value = state.centerId;
      }
    }

    function drawEr() {
      hostEl.querySelectorAll("[data-er-scope]").forEach(function (btn) {
        const sc = btn.getAttribute("data-er-scope");
        btn.classList.toggle("btn-primary", sc === state.scope);
        btn.classList.toggle("btn-light", sc !== state.scope);
      });
      renderTableErGraph(erSvgEl, erInfoEl, dictData, {
        scope: state.scope,
        selectedTableId: state.selectedTableId,
        onJumpObject: options.onJumpObject,
      });
    }

    function drawImpact() {
      impDirEl.value = state.direction;
      impHopsEl.value = String(state.maxHops);
      renderFieldImpactGraph(impSvgEl, impInfoEl, impBannerEl, dictData, {
        centerId: state.centerId,
        direction: state.direction,
        maxHops: state.maxHops,
        onSelectCenter: function (fid) {
          state.centerId = fid;
          populateCenterSelect();
          drawImpact();
        },
        onJumpField: options.onJumpField,
      });
    }

    hostEl.querySelectorAll("[data-er-scope]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.scope = btn.getAttribute("data-er-scope");
        state.selectedTableId = null;
        drawEr();
      });
    });

    impSearchEl.addEventListener("input", function () {
      state.searchFilter = impSearchEl.value;
      const q = state.searchFilter.trim().toLowerCase();
      if (q) {
        const firstHit = fields.find(function (f) {
          const o = objMap[f.object_id] || {};
          return [f.field_name, f.display_name_cn, o.name, o.display_name_cn].join(" ").toLowerCase().indexOf(q) >= 0;
        });
        if (firstHit) state.centerId = firstHit.id;
      }
      populateCenterSelect();
      drawImpact();
    });

    impSelectEl.addEventListener("change", function () {
      state.centerId = impSelectEl.value;
      drawImpact();
    });

    impDirEl.addEventListener("change", function () {
      state.direction = impDirEl.value;
      drawImpact();
    });

    impHopsEl.addEventListener("change", function () {
      state.maxHops = Number(impHopsEl.value || 3);
      drawImpact();
    });

    hostEl.querySelectorAll("[data-ex-id]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const targetId = btn.getAttribute("data-ex-id");
        const targetDir = btn.getAttribute("data-ex-dir") || "both";
        if (fieldMap[targetId]) {
          state.centerId = targetId;
          state.direction = targetDir;
          state.searchFilter = "";
          impSearchEl.value = "";
          populateCenterSelect();
          drawImpact();
        }
      });
    });

    hostEl.querySelector("[data-imp-reset]").addEventListener("click", function () {
      state.searchFilter = "";
      impSearchEl.value = "";
      state.direction = "both";
      state.maxHops = 3;
      impSvgEl.scrollLeft = 0;
      impSvgEl.scrollTop = 0;
      erSvgEl.scrollLeft = 0;
      erSvgEl.scrollTop = 0;
      populateCenterSelect();
      drawImpact();
    });

    populateCenterSelect();
    drawEr();
    drawImpact();

    return {
      setImpactCenter: function (fid, direction) {
        if (!fieldMap[fid]) return;
        state.centerId = fid;
        if (direction) state.direction = direction;
        state.searchFilter = "";
        impSearchEl.value = "";
        populateCenterSelect();
        drawImpact();
      },
      refreshData: function (nextDict) {
        dictData = nextDict;
        mountLineageGraphs(hostEl, nextDict, {
          initialScope: state.scope,
          initialCenterFieldId: state.centerId,
          initialDirection: state.direction,
          initialHops: state.maxHops,
          onJumpObject: options.onJumpObject,
          onJumpField: options.onJumpField,
        });
      },
    };
  }

  global.DDMRPGraph = {
    buildTableErGraphData: buildTableErGraphData,
    buildFieldImpactGraphData: buildFieldImpactGraphData,
    renderTableErGraph: renderTableErGraph,
    renderFieldImpactGraph: renderFieldImpactGraph,
    mountLineageGraphs: mountLineageGraphs,
  };
})(typeof window !== "undefined" ? window : globalThis);
