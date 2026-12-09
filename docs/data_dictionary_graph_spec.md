# DDMRP 数据字典“局部图”增强功能实施规范（Spec）

> **文档状态**：Ready for Implementation（可直接移交开发 Agent 执行）  
> **前置基线**：基于已实现的 DDMRP 数据字典平台（`docs/data_dictionary_platform_spec.md`、`src/dict_web/`、`src/dict_export.py`、`schema/dictionary.json`）增量扩展  
> **核心目标**：在不引入图数据库、本体引擎或任何第三方 JS 图表库的前提下，利用现有 `schema/dictionary.json` 中的 `foreign_key` 与 `upstream_field_ids`，在「2. 关系与血缘」视图及离线单页 `docs/data_dictionary.html` 中增加**两张可交互原生 SVG 局部图**——**表级关系图**与**单字段双向影响图**。

---

## 1. 设计原则与红线（Constraints & Non-Goals）

1. **严禁全量毛线球图**：禁止把全部 310 个字段一次性画在一张力导向网络图里；每张图必须严格控制节点规模（表级图 `≤ 12` 个节点，字段双向影响图默认聚焦单中心字段 `≤ 25` 个局部节点）。
2. **零新增依赖**：不得引入 D3.js、ECharts、Cytoscape、Mermaid CDN、React 或任何外部网络资源；必须使用浏览器原生 SVG（`document.createElementNS("http://www.w3.org/2000/svg", ...)`）与原生 JS/CSS。
3. **单一绘图源码双端复用**：新建独立共享模块 `src/dict_web/graph.js`；在线工作台通过 `/static/graph.js` 加载，离线导出 `src/dict_export.py` 的 `export_offline_html()` 直接内联该文件内容，确保在线工作台与 `docs/data_dictionary.html` 交互完全一致，避免维护两套绘图代码。
4. **不破坏现有字典结构与契约**：不修改 `schema/dictionary.json` 的顶层 Schema，不改动 `src/schema.py`，保持原有 `audit-contract`、`tests/test_dictionary.py` 与 `tests/test_engine.py` 100% 通过。
5. **保留原有列表视图**：在「2. 关系与血缘」页签顶部提供 `局部图模式（默认）` / `列表模式` 切换，保留现有卡片与缩进列表以便需要复制文字时使用。

---

## 2. 改动文件范围

```text
C:\AI\DDMRP\
├── src\dict_web\
│   ├── graph.js              # 【新增】纯原生 SVG 局部图渲染引擎（表级关系图 + 单字段双向影响图）
│   ├── index.html            # 【修改】在视图 2 增加模式切换与两张局部图容器，并引入 /static/graph.js
│   ├── app.js                # 【修改】接入 graph.js 渲染与回调；详情抽屉增加“在影响图中查看”快捷入口
│   └── styles.css            # 【修改】补充 SVG 画布、节点卡片、悬停高亮与图例样式
├── src\dict_export.py        # 【修改】export_offline_html 内联 graph.js，离线 HTML 的「关系与血缘」页签同步支持两张交互局部图
├── docs\data_dictionary.html # 【重新导出】包含最新交互局部图的单文件离线字典
└── tests\test_dictionary.py  # 【修改】追加局部图相关自动化验收用例
```

---

## 3. 图 1：表级关系图（Table ER Local Graph）规格

### 3.1 适用范围与节点集合
- 顶部提供套件切换：`商业航天 10 表`（默认） / `通用基线 9 表`。
- 节点仅包含所选 `template_scope` 下的全部输入表与策略表（`object_kind in ("input_csv", "policy_kv")`）：
  - 商业航天模式共 10 个表节点；通用基线模式共 9 个表节点。

### 3.2 连线提取与合并规则（防止重叠）
1. **实线外键边（来自 `fields[].foreign_key`）**：
   - 收集两端对象均在当前套件内的外键边 `source_object -> target_object`；
   - **平行边合并（强制）**：若同一对 `(source_object, target_object)` 存在多条外键（例如 `02_bom_edges` 有 `parent_item_id` 与 `child_item_id` 两条均指向 `01_items_master`），必须合并为 **1 条带箭头的连线**，边标签显示合并后的列名（如 `parent_item_id / child_item_id`），不得两条线重叠绘制。
2. **虚线逻辑关联边（仅用于无显式外键的配套关联表）**：
   - 当 `aero.03c_demand_correlation` 与 `aero.03a_fg_plan_and_economics` 同时存在时，画 1 条虚线逻辑边（标签 `demand_corr_group`），说明相关矩阵按需求联动组关联表 3A；
   - `07_global_policy_and_stress` / `07_global_policy_params` 作为全局策略表，固定摆放在右上/顶部“全局策略配置区”，标注“作用于全模型”，不向所有表乱画放射性连线。

### 3.3 确定性布局算法（拒绝抖动与重叠）
采用**星型分层确定性布局**（以入度+出度最高的核心主表 `01_items_master` 为画布中心，零随机力导向）：
- **中心层**：`01_items_master`（物料主数据表）置于中心；
- **左侧列（上游定义与结构输入）**：`02_bom_edges`、`04a_leadtime_bimodal_params` / `04b_leadtime_params`、`04b_leadtime_history_log` / `04a_leadtime_history`；
- **右侧列（需求与计划输入）**：`03a_*`、`03b_*`、`03c_*`（如有）；
- **下方行（共享资源与库容主数据）**：`05_warehouse_zones`、`06_ait_drum_resources` / `06_drum_resources`；
- **顶部独立横栏（全局策略）**：`07_global_policy_*`；
- **兜底规则**：若用户未来通过“+ 新增表”添加了不在上述位置映射中的新表，自动追加排布到画布底部扩展行，不得遗漏或报错。

### 3.4 节点视觉与交互规范
- 每个表节点为一个圆角矩形卡片（约 `190px × 64px`），展示：
  - 第 1 行：中文表名（加粗）；
  - 第 2 行：英文名（小字灰）+ 字段数徽标；
  - 第 3 行：牵头部门 + 若 `consumption_status == "reference_only"` 显示浅黄角标 `仅档案参考`（虚线边框区分）。
- **悬停（Hover）**：鼠标移上某张表时，该表、与它直接相连的边及相邻表保持 100% 不透明并高亮描边，其余无关节点与连线降至 `opacity: 0.25`。
- **单击（Click）**：在图下方或右侧信息条展示该表的中文说明、牵头部门、消费状态、出入外键清单，并提供按钮 `前往字段目录查看本表全部字段`（点击后跳转视图 1 并自动选中该表）。
- **双击（Double-click）**：直接跳转至视图 1「字段目录」并选中该表。

---

## 4. 图 2：单字段双向影响图（Field Bidirectional Impact Graph）规格

### 4.1 交互入口与控制栏
在图 2 顶部提供简洁中文控制条：
1. **中心字段选择器**：支持**模糊搜索下拉 / 输入联想**（按字段英文名、中文名、所属表名实时过滤），默认预选一个典型高连通字段（如 `out.table1_financial_efficiency.全口径年化供应链成本_万元` 或 `aero.01_items_master.purchase_price`），并提供 4 个一键示例快捷按钮：
   - `示例：采购单价影响链（正向）` → `aero.01_items_master.purchase_price`
   - `示例：计划兑现率影响链（正向）` → `aero.03a_fg_plan_and_economics.plan_fulfillment_gamma`
   - `示例：全口径供应链成本溯源（反向）` → `out.table1_financial_efficiency.全口径年化供应链成本_万元`
   - `示例：红区 TOR 溯源（反向）` → `out.table4b_buffer_plan_detail.TOR_红区`
2. **展开方向切换**：
   - `双向全链路`（默认：同时显示上游来源 + 下游影响）
   - `仅查影响谁（正向 →）`（只向右展开下游受影响的衍生指标与输出账单）
   - `仅查由谁算（← 反向）`（只向左展开上游依赖的衍生指标与原始输入）
3. **最大展开跳数**：下拉选择 `2 跳` / `3 跳（默认）` / `全部（最多 5 跳，且局部节点上限 40，超出时提示截断并在边端显示“还有 N 个节点”）`。
4. **从字段详情一键直达**：在视图 1「字段目录」右侧详情抽屉的第 3 块“在模型中的作用与血缘”旁增加按钮 `在影响图中查看`，点击直接切到视图 2 并以该字段为中心绘制双向影响图。

### 4.2 图遍历与自适应分层布局算法（保证从左到右零遮挡）
1. **构建邻接表**：
   - 反向边（上游）：`field.id -> upstream_field_ids`（过滤不存在 ID）；
   - 正向边（下游）：反向索引 `u -> [f.id for f in fields if u in f.upstream_field_ids]`；
   - **防环保护**：BFS 遍历必须维护 `visited` 集合，防止用户后续误录循环血缘导致死循环。
2. **列归属与多跳衍生自动分列**：
   - 所有提取出的局部节点归为三大业务大区，并计算列号 `colIndex`：
     - **最左列（输入层）**：`object_kind in ("input_csv", "policy_kv")` 统一置于 `col = 0`（列标题：`原始输入字段`）；
     - **中间列（衍生层）**：`object_kind == "derived_metric_group"` 的节点，按其在当前子图内的最长上游衍生距离分入 `col = 1, 2, ...`（列标题：`中间计算指标` / `中间汇总指标`），彻底避免同列内部节点连线互相遮挡；
     - **最右列（输出层）**：`object_kind == "output_csv"` 统一置于 `col = maxDerivedCol + 1`（列标题：`决策输出账单`）。
   - 每列内部按 `(所属表名, 字段名)` 排序，节点垂直等距排布；连线使用平滑三次贝塞尔曲线（Cubic Bézier `M x1,y1 C mx,y1 mx,y2 x2,y2`）加 SVG `<marker>` 箭头，视觉清晰无折角重叠。
   - SVG `viewBox` 与画布宽高随当前局部节点的列数与每列最大行数自动伸缩，外层容器支持横向/纵向滚动与 `重置视图` 按钮。

### 4.3 节点样式与语义编码
- 每个节点矩形卡片（约 `210px × 58px`）清晰显示：
  - 第 1 行：中文名（截断超长文字并附 `<title>` 完整提示）+ 若为单位 `CNY_WAN` 显示醒目红标 `万元`；
  - 第 2 行：`表名.字段名`（小字等宽）；
  - 第 3 行：模型作用色条（左边框颜色区分：输入字段蓝、衍生指标紫、输出账单绿、中心当前选中字段深蓝加粗双框高亮）。
- **空链路友好提示**：若选中的是当前无上下游血缘登记的字段（例如备注列或未消费字段），画布中央居中显示该字段卡片，并在左右两侧给出直白中文说明（例如“该字段为原始输入，暂无登记的下游衍生指标引用”或“该字段标记为预留暂未消费”），绝不显示空白画布。

### 4.4 点击与双击交互
- **单击任意节点**：图右侧（或下方）固定信息卡片立即展示该节点的：
  - 中文名、所属表、单位（万元红标警告）、一句话含义、中文计算公式、消费代码模块；
  - 两个快捷操作按钮：`以它为中心重画影响图` 与 `跳回字段目录看完整详情`。
- **双击任意节点**：直接将该节点设为新中心重新展开局部影响图（支持顺藤摸瓜连续追踪）。
- **悬停任意节点**：高亮经过该节点的整条上游与下游连通路径，其余分支淡化。

---

## 5. 离线单页 HTML 同步规范

- `src/dict_export.py` 中的 `export_offline_html()` 必须：
  1. 读取 `src/dict_web/graph.js` 文本并直接内联写入输出 HTML 的 `<script>` 中（同样执行 `</` 转义防脚本截断）；
  2. 在离线 HTML 的「关系与血缘」页签内提供与在线工作台一致的**表级关系图 + 单字段双向影响图 + 列表模式切换**；
  3. 保持 **100% 零外部协议链接**（不得出现任何 `http://` / `https://` 外部资源）。

---

## 6. 强制验收标准（追加至 `tests/test_dictionary.py` 并实测通过）

开发 Agent 完成实现后，必须运行全部既有测试并新增验证以下 **6 条验收项**：
1. **共享模块与零外链**：确认 `src/dict_web/graph.js` 存在、无任何 `http://`/`https://` 外部引用，且可通过 HTTP `GET /static/graph.js` 返回 HTTP `200` 与 `application/javascript`。
2. **离线 HTML 同步包含局部图**：运行 `python -m src.dict_cli export-html`，验证 `docs/data_dictionary.html` 同时内联了表级关系图与双向影响图渲染函数、依然零外部链接。
3. **无外部依赖回归**：不新增任何 `pip` 依赖包，原有 `python tests/test_dictionary.py`、`python -m src.dict_cli audit-contract` 与 `python tests/test_engine.py` 全部通过。
4. **表级图拓扑数据正确性**：验证从 `schema/dictionary.json` 提取的表级图中，商业航天模式含 10 个表节点且 `aero.02_bom_edges -> aero.01_items_master` 的两条外键（`parent_item_id`、`child_item_id`）被合并为单条带组合标签的边，通用基线模式含 9 个表节点。
5. **双向血缘遍历正确性**：验证对 `aero.01_items_master.purchase_price` 正向遍历能到达至少 1 个衍生指标与至少 1 个输出账单列；对 `out.table1_financial_efficiency.全口径年化供应链成本_万元` 反向遍历能回溯到衍生指标与原始输入字段；且对人为构造的环路不会死循环。
6. **实测页面渲染无 JS 报错**：启动本地 `dict_server`，验证 `/` 与 `/static/graph.js`、`/static/app.js`、`/static/styles.css` 均返回 `200` 且前端脚本语法无误（如本地有 `node --check` 可静态语法检查，或使用 Python 检查平衡括号/导出函数签名完整）。
