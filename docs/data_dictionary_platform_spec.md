# DDMRP 数据字典管理平台实施规范（Spec）

> **文档状态**：Ready for Implementation（可直接移交开发 Agent 执行）  
> **适用仓库**：`C:\AI\DDMRP`  
> **目标运行环境**：Windows + Python 3.10+（已实测本地环境为 Python 3.10.11，已装 `pandas`、`numpy`、`scipy`、`pydantic`、`gurobipy`；**未安装** `openpyxl`、`pyyaml`、`fastapi`、`uvicorn`、`pytest`）  
> **设计原则**：零外部构建链、单一仓库权威文件、面向非数据治理人员直白易用、与计算引擎硬绑定防漂移。

---

## 1. 项目背景、目标与边界

### 1.1 必须解决的 4 个现状问题
1. **字段说明多处分散且已漂移**：当前定义同时散落在 `src/schema.py`、商业航天 10 张 CSV（`assets/aerospace_templates/`）、通用基线 9 张 CSV（`assets/data_templates/`）、输出账单（`output/aerospace_eval/`）及多份 Markdown 文档中，已出现如 `default_lambda_yr_cost` 与 `default_lambda_cost` 命名分叉。
2. **货币量纲混用暗坑**：输入表中 `purchase_price`、`dpa_test_fee_per_lot`、`late_penalty_per_day` 单位为**元**，而 `unit_selling_price`、`unit_gross_margin`、`isolation_annual_capex_opex_B2` 单位为**万元**；缺乏受控单位字典与量级预警时极易误填差 10,000 倍。
3. **字段实际消费状态不透明**：例如 `04b_leadtime_history_log.csv` 当前商业航天加载器未读取，`factor_loadings`/`idio_std` 仅预留内存接口，`alt_item_group`/`lot_matching_rule` 等未进入求解约束；业务与开发人员无法直观区分“真正进求解器”与“仅做记录/预留”。
4. **阅读、变更留痕与客户填报体验不足**：纯 Markdown 难以检索筛选，客户直接填 CSV 缺下拉校验与防坑指引，字段口径变动缺乏属性级“改前 vs 改后”留痕。

### 1.2 四类用户的核心使用闭环
- **元数据维护人**：在本地浏览器打开工作台查字段、改定义、停用旧字段，保存时强制填写操作人与变更原因，自动落盘并生成属性级变更明细与《累计变更审查说明》。
- **业务填报人**：一键获取带中文表头、单位标记、填写示例、部门分工页和枚举下拉菜单的 Excel 采集包（`.xlsx`）；交回数据后一键跑“数据体检”（区分红灯阻断项与黄灯复核项）。
- **业务专家 / 管理层 / 新成员**：通过一键导出的单文件离线网页（`docs/data_dictionary.html`），无需安装任何运行环境即可双击浏览器检索字段含义、查看是否参与计算，并从输出账单列反查上游输入与中文公式。
- **程序 / AI 开发者**：程序读取同一份权威字典驱动数据体检；通过一键“程序一致性核对”与自动化契约测试，阻断代码、模板与字典两张皮。

### 1.3 明确的非目标（Non-Goals / 红线）
1. **严禁使用浏览器 `localStorage` 作为字典主数据存储**：所有编辑必须经本地 Python 后端原子写回仓库文件；`localStorage` 仅允许保存上次操作人姓名、筛选记忆等轻量 UI 偏好。
2. **严禁引入 Node.js / React / Vite / Playwright / 数据库服务器**：不得增加前端构建链或外部数据库依赖。
3. **默认零新增第三方 Python 依赖**：全部核心功能（包括本地 Web 服务、数据体检、离线 HTML 导出、带下拉菜单的 `.xlsx` 导出、测试套件）必须仅凭 Python 3.10 标准库及仓库现有依赖（`pandas`、`numpy`、`pydantic`）即可运行。
4. **不得破坏现有计算引擎兼容性**：`src/schema.py` 的 `load_aerospace_dataset`、`load_generic_dataset` 等既有函数签名与行为必须 100% 向后兼容，现有 `python tests/test_engine.py` 必须全部通过。
5. **不硬编码修改现有货币口径**：首版如实登记当前“元”与“万元”字段并用受控单位与量级预警防错，不擅自更改既有 CSV 数值单位以免破坏已验证的算例结果。

---

## 2. 目标目录结构与模块职责

```text
C:\AI\DDMRP\
├── schema\
│   ├── dictionary.json            # 唯一权威当前状态（域、表、字段、枚举、单位、跨字段规则、策略参数）
│   └── changelog.jsonl            # 只追加不可变变更日志（每行一条 JSON，记录属性级 before/after diff）
├── src\
│   ├── dict_models.py             # 强类型模型与基础校验（使用 pydantic 或 dataclass）
│   ├── dict_store.py              # 字典读取、原子写回、稳定ID追踪、属性级Diff计算、版本递增与软删除
│   ├── dict_audit.py              # 两大审计器：(1) 业务数据体检（Error/Warning）；(2) 代码/模板四方契约一致性核对
│   ├── dict_export.py             # 四类导出：离线单页HTML、防呆Excel(.xlsx)、累计变更审查说明(.md/.csv)、标准JSON/CSV
│   ├── dict_seed.py               # 幂等初始化脚本：从现有代码与CSV抽取并补齐完整中文元信息，生成初始 dictionary.json
│   ├── dict_cli.py                # 统一命令行入口（供人工、CI 与其他 Agent 无头调用）
│   ├── dict_server.py             # 基于标准库 ThreadingHTTPServer 的本地 Web 工作台服务（默认 127.0.0.1:8765）
│   └── dict_web\                  # 纯原生单页前端（无构建步骤、无外部CDN）
│       ├── index.html
│       ├── styles.css
│       └── app.js
├── docs\
│   └── data_dictionary.html       # 自动生成的单文件离线交互字典（可直接发给客户/管理层双击查阅）
├── start_data_dictionary.cmd      # Windows 一键启动并自动打开浏览器脚本
└── tests\
    └── test_dictionary.py         # 完整自动化验收测试（支持 python tests/test_dictionary.py 直接运行）
```

---

## 3. 权威数据模型规范（`schema/dictionary.json` 与 `schema/changelog.jsonl`）

### 3.1 `schema/dictionary.json` 顶层结构

```json
{
  "schema_version": 1,
  "dictionary_version": "1.0.0",
  "project_name": "DDMRP 战略库存定位与商业航天双战略评估",
  "updated_at": "2026-12-07T09:30:00+08:00",
  "units": [ ... ],
  "enums": [ ... ],
  "domains": [ ... ],
  "objects": [ ... ],
  "fields": [ ... ],
  "policy_params": [ ... ],
  "cross_rules": [ ... ]
}
```

#### （1）`units`：受控单位字典（强防呆核心）
每条记录包含：
- `code`（唯一键）：如 `CNY_YUAN`、`CNY_WAN`、`CALENDAR_DAYS`、`YEARS`、`RATIO_0_1`、`PERCENT_0_100`、`BASE_UOM`、`BASE_UOM_PER_DAY`、`SETS`、`UNITS_COUNT`、`DIMENSIONLESS`、`NONE`
- `label_cn`：如 `元`、`万元`、`自然日`、`年`、`小数比例(0~1)`、`百分比(%)`
- `dimension`：`currency` / `time` / `ratio` / `quantity` / `capacity` / `none`
- `to_base_multiplier`：数值换算系数（如 `CNY_YUAN = 1.0`，`CNY_WAN = 10000.0`，用于自动量纲异常检查）
- `warning_hint`：前端醒目提示文案（如对 `CNY_WAN` 标红提示“注意：本列单位为万元，非元”）

#### （2）`enums`：集中枚举中心
每条记录包含：
- `id`（如 `enum.expiry_action`、`enum.design_freeze_status`、`enum.business_track`、`enum.quality_grade`、`enum.fulfillment_mode`、`enum.regime_override`、`enum.lt_category`、`enum.supply_variability_tier`、`enum.dist_type`、`enum.sizing_basis`、`enum.protection_policy`、`enum.unit_purpose`、`enum.data_quality_flag`、`enum.item_type`）
- `name_cn`：中文枚举名
- `values`：数组，每项为 `{ "code": "SCRAP", "label_cn": "到期强制报废", "description": "如特种胶水、电芯，超期必须报废" }`

#### （3）`domains`：业务域清单（建议 8 个域，覆盖全链路）
| `id` | `name` | `order` | 覆盖范围 |
| :--- | :--- | :---: | :--- |
| `master_bom` | 物料主数据与 BOM 结构 | 1 | 物料属性、质量防火墙、冻结状态、BOM 单耗与良率 |
| `demand_plan` | 需求计划与发射排期 | 2 | 成品滚动计划、波次误差、发射排期、相关性分组 |
| `leadtime_supply` | 提前期与供应波动 | 3 | 四段交期、双峰返工跳跃、供应商联动、历史交期日志 |
| `warehouse_physical` | 库容与保质期红线 | 4 | 特种受控库区、硬报废与复验/Date Code 双通道规则 |
| `ait_capacity` | AIT 瓶颈设备与产能 | 5 | 热真空/振动台/暗室拼罐参数、混线与隔离配置 |
| `policy_stress` | 全局策略与黑天鹅压测 | 6 | WACC、LTF/VF 档位、CVaR 置信度、双黑天鹅开关 |
| `derived_metrics` | 核心衍生计算指标 | 7 | 有效毛单耗、FDU、池化 CV、直接材料现金、AOH、DLT |
| `output_reports` | 决策输出账单与诊断 | 8 | `table1–table5`、`table4b`、`table4c`、`pareto_frontier` |

#### （4）`objects`：表 / 对象清单
每条记录包含：
- `id`（稳定唯一标识，如 `aero.01_items_master`、`gen.01_items_master`、`out.table1_financial_efficiency`、`derived.node_metrics`）
- `domain_id`
- `name`（标准英文名或文件名去后缀）
- `display_name_cn`（直白中文名，如 `物料主数据表（商业航天）`）
- `object_kind`：`input_csv` | `policy_kv` | `derived_metric_group` | `output_csv`
- `template_scope`：`aerospace` | `generic` | `both`
- `relative_path`（如 `assets/aerospace_templates/01_items_master.csv`）
- `owner_dept`（填报牵头部门，如 `供应链计划部` / `研发工艺部` / `市场与财务部` / `采购部` / `AIT 试验中心` / `系统自动输出`）
- `primary_key`（主键列名数组，如 `["item_id"]` 或 `["parent_item_id", "child_item_id"]`）
- `code_binding`（绑定代码结构体，如 `src.schema.ItemSpec` 或 `null`）
- `consumption_status`：`active` | `partial` | `reference_only`（例如 `aero.04b_leadtime_history_log` 必须标为 `reference_only`，并说明当前未自动读取）
- `description`

#### （5）`fields`：字段定义清单（完整核心 Schema）
每条记录必须包含以下字段：

| 字段 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `id` | string | 是 | 稳定唯一键，如 `aero.01_items_master.purchase_price`（改名或迁移对象时保持 `id` 不变） |
| `object_id` | string | 是 | 所属对象 `id` |
| `field_name` | string | 是 | CSV 列名或代码属性名（须与物理表头完全一致） |
| `display_name_cn` | string | 是 | 直观中文名 |
| `business_meaning` | string | 是 | 一句话大白话业务含义（展示在列表页） |
| `detailed_explanation` | string | 是 | 业务场景、取数口径与防填错提示（展示在详情页） |
| `data_type` | enum | 是 | `string` / `integer` / `float` / `boolean_01` / `date` / `enum` |
| `unit_code` | string | 是 | 引用 `units[].code`（强约束，不得填自由文本） |
| `required` | boolean | 是 | 业务填报是否必填 |
| `nullable` | boolean | 是 | 是否允许留空 |
| `default_value` | string | 否 | 代码缺省值（字符串表示，空串代表无默认） |
| `example_value` | string | 否 | 从真实样板表抽取的典型值 |
| `min_value` | number \| null | 否 | 数值下限（用于自动体检） |
| `max_value` | number \| null | 否 | 数值上限（用于自动体检） |
| `enum_ref` | string \| null | 否 | 引用 `enums[].id`（仅枚举字段非空） |
| `foreign_key` | object \| null | 否 | `{"object_id": "...", "field_name": "..."}`（用于外键体检与血缘图） |
| `owner_dept` | string | 是 | 负责填报或确认口径的业务部门 |
| `erp_plm_source` | string | 否 | 客户 ERP/PLM/MES 常见来源提示 |
| `math_symbol` | string | 否 | 对应《算法深度学习手册》符号（如 `q_ij`, `γ_k`, `λ_i`） |
| `implementation_role` | enum | 是 | **5 档固定值**：`solver_constraint`（直接参与求解）/ `preprocess_derived`（参与前置换算）/ `des_param`（参与排队仿真）/ `report_audit`（仅报表与审计展示）/ `reserved_unused`（当前预留、代码未消费） |
| `calculation_formula` | string | 否 | 中文 + 表达式口径说明（衍生指标与输出账单列必填） |
| `consumed_by` | string[] | 是 | 实际读取该字段的代码模块列表，如 `["src/schema.py", "src/preprocess.py"]`；未消费填 `[]` |
| `upstream_field_ids` | string[] | 否 | 血缘上游字段 `id` 列表（衍生指标和输出账单列用于追溯来源） |
| `deprecated_aliases` | string[] | 否 | 兼容的旧字段名，如 `["default_lambda_cost"]` |
| `status` | enum | 是 | `draft` / `in-review` / `active` / `deprecated` / `superseded` |
| `superseded_by` | string \| null | 否 | 停用或替代时指向的新字段 `id` |
| `version` | string | 是 | 语义化版本号 `major.minor.patch`（如 `1.0.0`） |
| `effective_from` | string | 是 | `YYYY-MM-DD` |
| `updated_at` | string | 是 | ISO-8601 时间戳（含 `+08:00`） |

#### （6）`policy_params`：表 7 全局策略参数专项定义
专门承载 key-value 形态的策略表（`07_global_policy_and_stress.csv` 与 `07_global_policy_params.csv`）：
- 每项包含：`id`, `object_id`, `param_key`, `display_name_cn`, `business_meaning`, `detailed_explanation`, `data_type`, `unit_code`, `enum_ref`, `min_value`, `max_value`, `default_value`, `template_scope`, `implementation_role`, `consumed_by`, `deprecated_aliases`, `status`, `version`, `updated_at`。

#### （7）`cross_rules`：跨字段 / 跨表业务校验规则注册表
每条记录包含：`id`, `name_cn`, `template_scope`, `severity`（`ERROR` 阻断 / `WARNING` 人工复核）, `rule_type`, `target_objects`, `target_fields`, `expression_desc`（中文大白话规则说明）, `remediation_hint`（修错建议）, `enabled`。

首版必须内置并在 `dict_audit.py` 中实际执行的 **10 条跨字段规则**：
1. `RULE_LT_P90_GE_P50`（`ERROR`）：表 4A 中 `mfg_or_sup_lt_p90 >= mfg_or_sup_lt_p50`（通用表 4B 中 `lt_min <= lt_p50 <= lt_p90 <= lt_max`）。
2. `RULE_JUMP_MAX_GE_MIN`（`ERROR`）：表 4A 中 `jump_extra_lt_max_days >= jump_extra_lt_min_days`。
3. `RULE_BOM_DAG_ACYCLIC`（`ERROR`）：表 2 BOM 父子连线不得存在环路，且 `parent_item_id != child_item_id`。
4. `RULE_FG_ALL_PLANNED`（`ERROR`）：表 1 中全部 `item_type == FG` 的成品在表 3A 中均须有计划行，且表 3A 不得引用非 FG 料号。
5. `RULE_ALL_ITEMS_HAVE_LT`（`ERROR`）：表 1 中每个物料在表 4A（航天）或表 4B（通用）中均须有提前期参数行。
6. `RULE_SCRAP_SHELF_LIFE_VALID`（`ERROR`）：表 1 中 `expiry_action == SCRAP` 时，`shelf_life_days > min_remaining_shelf_life_days` 且 `shelf_life_days < 9000`。
7. `RULE_UNIT_YUAN_VS_WAN_SANITY`（`WARNING`）：表 3A 中 `unit_selling_price`（万元）折算成元后若小于其底层估算直接材料成本或 `unit_gross_margin > unit_selling_price`，报黄灯提示“疑似元/万元量纲误填”。
8. `RULE_HORIZON_VS_LT_WAVE`（`WARNING`）：表 3A 中 `horizon_days < max(nominal_lt_days, wave_cycle_days)` 时报黄灯。
9. `RULE_CORR_MATRIX_PSD`（`WARNING`）：表 3C 拼出的相关矩阵若存在负特征值（触发 `nearest_psd_projection`），报黄灯并列明修正前后最大差值。
10. `RULE_UNUSED_FIELD_POPULATED`（`WARNING`）：标记为 `reserved_unused` 的输入列若被用户填入非空/非默认值，报黄灯提示“该列当前未参与求解计算，请注意预期”。

### 3.2 `schema/changelog.jsonl` 变更日志规范（只追加）
每行一条独立 JSON，绝不修改历史行：

```json
{
  "event_id": "evt_20261207_093512_a1b2c3",
  "batch_id": "batch_single_20261207_093512",
  "timestamp": "2026-12-07T09:35:12+08:00",
  "actor": "吴一帆",
  "change_reason": "明确单套售价单位为万元并补充防错提示",
  "change_type": "patch",
  "action": "update",
  "entity_type": "field",
  "entity_id": "aero.03a_fg_plan_and_economics.unit_selling_price",
  "entity_label": "03a_fg_plan_and_economics.unit_selling_price（单套售价）",
  "version_before": "1.0.0",
  "version_after": "1.0.1",
  "impacts_code": false,
  "diff": {
    "detailed_explanation": {
      "before": "用于计算年营收",
      "after": "用于计算单位亿元营收库存占用；注意本列单位为万元/套，切勿按元填写"
    }
  }
}
```

**版本递增与代码影响判定硬规则**：
- `change_type` 三选一，决定版本号递增：
  - `patch`（`1.0.0 → 1.0.1`）：文案润色、示例值、ERP 取数提示、部门调整；
  - `minor`（`1.0.1 → 1.1.0`）：新增可选字段、新增枚举值、放宽取值范围；
  - `major`（`1.1.0 → 2.0.0`）：修改 `field_name`、`data_type`、`unit_code`、缩小范围、把可选改为必填、改变计算公式或消费角色、停用核心字段。
- 只要 `diff` 的键包含 `field_name`、`data_type`、`unit_code`、`required`、`enum_ref`、`min_value`、`max_value`、`implementation_role`、`calculation_formula`、`status`（进入 `deprecated`/`superseded`）中的任一项，后端自动置 `impacts_code = true`，且默认建议 `change_type = major`（或新增可选字段时为 `minor`）。

---

## 4. 首版必须完整覆盖的对象清单（已按仓库实测清点）

初始化脚本 `src/dict_seed.py` 必须完整登记以下全部物理对象与列（**总计 28 个对象：10 张航天输入表 + 9 张通用输入表 + 8 张输出账单表 + 1 组核心衍生指标**）：

1. **商业航天 10 张输入表（`assets/aerospace_templates/`）**：
   - `01_items_master.csv`（44 列）
   - `02_bom_edges.csv`（8 列）
   - `03a_fg_plan_and_economics.csv`（17 列）
   - `03b_mission_launch_schedule.csv`（8 列）
   - `03c_demand_correlation.csv`（4 列）
   - `04a_leadtime_bimodal_params.csv`（11 列）
   - `04b_leadtime_history_log.csv`（10 列，**须如实标注为 `reference_only` / `reserved_unused`**）
   - `05_warehouse_zones.csv`（9 列）
   - `06_ait_drum_resources.csv`（22 列）
   - `07_global_policy_and_stress.csv`（4 列 + `policy_params` 中登记全部 23 个 `param_key`）
2. **通用基线 9 张输入表（`assets/data_templates/`）**：
   - `01_items_master.csv`（26 列）、`02_bom_edges.csv`（5 列）、`03a_fg_demand_summary.csv`（7 列）、`03b_fg_demand_history.csv`（3 列）、`04a_leadtime_history.csv`（8 列）、`04b_leadtime_params.csv`（7 列）、`05_warehouse_zones.csv`（8 列）、`06_drum_resources.csv`（7 列）、`07_global_policy_params.csv`（4 列 + 16 个 `param_key`）
3. **输出账单 8 张表（`output/aerospace_eval/`）**：
   - `table1_financial_efficiency.csv`（19 列）
   - `table2_complexity_tax.csv`（4 列）
   - `table3_custom_incremental_roi.csv`（8 列）
   - `table4_delivery_diagnostics.csv`（10 列）
   - `table4b_buffer_plan_detail.csv`（17 列）
   - `table4c_warehouse_zones.csv`（8 列）
   - `table5_black_swan_stress.csv`（7 列）
   - `pareto_frontier.csv`（7 列）
4. **核心衍生计算指标组（`derived.node_metrics`）**：
   - 至少登记 `effective_ratio`、`phi_ik`、`FDU`、`fdu_std`、`pooled_cv`、`mapped_vf`、`mapped_ltf`、`direct_material_cost`、`h_base_yr`、`retest_free_qty`、`dpa_delta_yr`、`net_moq`、`q_wave_spike`、`design_dlt`、`RZ`、`GZ`、`AOH`、`PEAK_OH` 共 18 个核心中间指标（含中文公式与上下游字段 `id` 关联）。

**如实标注约束（极其重要）**：执行 Agent 在编写 `src/dict_seed.py` 时，必须逐一核查 `src/schema.py`、`src/preprocess.py`、`src/queue_scenarios.py`、`src/milp_solver.py`、`src/validator_des.py`、`src/strategy_eval.py` 源码，如实填写每个字段的 `implementation_role` 和 `consumed_by`——凡代码仅读取未用于计算、或完全未读取的字段（如 `alt_item_group`、`lot_matching_rule`、`export_control_flag`、`04b_leadtime_history_log.csv` 全部列、`factor_loadings`），**绝不得虚标为 `solver_constraint`**。

---

## 5. 本地 Web 交互工作台规格（`src/dict_web/` + `src/dict_server.py`）

### 5.1 界面语言与易用性原则
- 全界面使用**普通业务中文**，禁止向最终用户暴露 `schema_version`、`jsonl`、`SSOT`、`payload` 等开发黑话；
- 单位为 `万元` 的字段在列表和详情中以醒目色标提示（避免与 `元` 混淆）；
- 顶部显示 4 个一眼可读的概览数字：对象表总数、有效字段数、参与计算字段数、最近一致性核对状态（绿灯对齐 / 红灯有差异）。

### 5.2 四个主功能视图（顶部 Tab 切换）

#### 视图 1：字段目录（三栏主从布局）
- **左栏（导航树）**：按模板范围切换（`商业航天` / `通用基线` / `全部`），下方按 8 个业务域折叠列出各数据表与字段数；支持“+ 新增数据表”。
- **中栏（检索与字段简表）**：
  - 搜索框：实时按英文名、中文名、一句话含义、详细说明、数学符号、负责部门检索；
  - 组合筛选器：**模型作用**（默认显示“全部有效字段”，可切“直接参与计算 / 参与前置换算 / 仿真参数 / 仅报表展示 / 当前预留未用”）、**负责部门**、**单位**（可一键只看“元”或只看“万元”）、**状态**（草稿/审核中/生效/已停用）；
  - 简表列：`字段名（含必填红点）` | `中文名与一句话含义` | `单位` | `模型作用标签` | `负责部门` | `状态与版本`；
  - 右上角“+ 新增字段”按钮。
- **右栏（结构化详情抽屉）**：点选任意行后分 4 块展示：
  1. **业务含义与填报避坑**（一句话含义、详细说明、负责部门、ERP/PLM 来源建议）；
  2. **类型、单位与取值规则**（数据类型、醒目单位标签、必填/可空、默认值、示例值、数值上下限、枚举下拉选项中文解释、关联的外键表、关联的跨字段校验规则）；
  3. **在模型中的作用与血缘**（模型作用标签、数学符号、中文计算公式、实际消费该字段的程序模块、上游来源字段点击可跳转）；
  4. **本字段变更记录**（按时间倒序直接列出本字段历次修改的“属性 | 改前 | 改后 | 原因 | 操作人”）；
  - 底部操作条：`编辑`、`变更状态`、`停用/标记替代`（无物理删除按钮）。

#### 视图 2：关系与血缘视图
- **表间关系面板**：卡片/列表直观展示全部外键关联（如 `02_bom_edges.parent_item_id → 01_items_master.item_id`、`01_items_master.drum_resource_id → 06_ait_drum_resources.drum_resource_id`）。
- **指标溯源面板**：选择任意一张输出账单（如 `table1_financial_efficiency` 的 `全口径年化供应链成本_万元` 或 `table4b` 的 `TOR_红区`），逐层展开显示它所依赖的“衍生指标 ← 原始输入字段”，支持点击任一节点跳回字段详情。

#### 视图 3：变更履历与审查
- 展示 `changelog.jsonl` 全局时间线，支持按对象、操作人、是否影响程序、日期区间筛选；
- 每条变更直接内联展示**属性级 Diff 对照表**（`修改项 | 修改前 | 修改后`），影响代码的记录标出醒目“影响程序”提示；
- 顶部提供**“导出累计变更说明”**按钮：选定起止时间或版本后，一键下载面向客户/领导审阅的 `.md` 与 `.csv` 变更明细包。

#### 视图 4：数据体检与程序一致性核对
分上下两块：
1. **业务数据体检面板**：输入或选择数据目录（默认预填 `assets/aerospace_templates` 与 `assets/data_templates` 快捷按钮），点击“开始体检”，分**红灯阻断问题（Error）**与**黄灯人工复核提醒（Warning）**列出具体文件名、行号、字段名、当前值、原因与修改建议，支持导出体检报告（`.csv` / `.md`）。
2. **程序与字典一致性核对面板**：点击“立即核对”，实时检查并展示 4 项结果：
   - 字典输入表列 vs 实际 CSV 模板表头（标出多出/缺失的列）；
   - 字典绑定字段 vs `src/schema.py` dataclass 字段；
   - 字典输出表列 vs `output/aerospace_eval/*.csv` 实际列名；
   - 字典标注“参与计算”与代码实际引用是否冲突。

### 5.3 顶部全局导出与安全导入
- **导出离线阅览版（`.html`）**：生成并同步更新 `docs/data_dictionary.html`（单文件自包含，无外部网络依赖，含搜索、筛选、详情、血缘与历史查看，只读模式），同时触发浏览器下载副本。
- **导出客户填报包（`.xlsx`）**：弹出选项选择“商业航天 10 表”或“通用基线 9 表”，生成带防错下拉菜单与填报说明的 Excel 工作簿：
  - 第 1 个 Sheet：`00_填表分工与填写说明`（按部门汇总填报清单、列出所有受控单位特别是“元 vs 万元”警示、列出跨字段红线）；
  - 每个输入表 1 个 Sheet：第 1 行保留英文标准列名（供程序回读）、第 2 行显示 `中文名 [单位] (必填/选填)` 冻结表头、第 3 行给出填写说明与示例、数据区第 4 行起填现有样板数据（可选勾选“包含样板行”或“仅空模板”）；所有带 `enum_ref` 的列在数据区绑定真实 Excel 下拉验证（`<dataValidations>`，引用隐藏页 `_enums`）；
  - **实现约束**：若 `openpyxl` 已安装则使用；未安装时必须通过纯 Python 标准库 OOXML 生成器产出符合 Excel 2016+/WPS 标准、打开无修复弹窗的 `.xlsx` 文件。
- **安全导入（JSON / CSV）**：上传后仅先做**校验与属性级 Diff 预览弹窗**（明确展示新增/修改项的逐属性变化，**严禁**以第一条记录兜底填充缺省列），输入本次导入的操作人与变更原因并确认后才落盘并记入同一 `batch_id` 的 `changelog.jsonl`。

### 5.4 编辑表单硬规则
- 新增/编辑字段保存时，**前端与后端 API 双重强校验**：
  - `actor` 必填（前端自动回填上次输入的操作人姓名）；
  - 编辑已有字段或变更状态时，`change_reason` 必填且去除空白后长度 `>= 4`；
  - `unit_code` 必须存在于 `units[]`；若 `data_type == "enum"` 则 `enum_ref` 必填且存在于 `enums[]`；若同时填写 `min_value` 和 `max_value` 则须满足 `min_value <= max_value`；
  - 若 `diff` 为空（未做实质改动），后端返回提示且不写入无意义空履历。

---

## 6. REST API 与 CLI 契约

### 6.1 本地 HTTP API（`src/dict_server.py`，默认绑定 `127.0.0.1:8765`）

| 方法与路径 | 功能 | 关键要求 |
| :--- | :--- | :--- |
| `GET /` 及 `/static/*` | 返回单页工作台静态文件 | 纯本地提供，无外链 CDN |
| `GET /api/dictionary` | 返回完整 `schema/dictionary.json` 与摘要统计 | 含最近一次契约检查摘要 |
| `POST /api/fields` | 新增字段 | 校验唯一性、`actor`、`change_reason`，原子写盘并追加 `changelog.jsonl` |
| `PUT /api/fields/<field_id>` | 修改已有字段 | 计算属性级 `diff`，校验 `actor`/`change_reason`，递增版本号并写盘 |
| `POST /api/fields/<field_id>/status` | 变更字段状态（如停用/替代） | 禁止物理删除，记录 `status_change` 履历 |
| `POST /api/objects` / `PUT /api/objects/<id>` | 新增或更新表/对象定义 | 同步写入变更履历 |
| `PUT /api/policies/<policy_id>` | 更新表 7 全局策略参数定义 | 同步写入变更履历 |
| `GET /api/changelog` | 查询变更履历（支持 `entity_id` / `actor` / `since` / `until` / `impacts_code` 过滤） | 倒序分页或全量返回 |
| `POST /api/audit/dataset` | 传入 `{"data_dir": "...", "mode": "aerospace\|generic"}` 运行业务数据体检 | 返回结构化 `errors[]`、`warnings[]`、`summary` |
| `GET /api/audit/contract` | 运行四方契约一致性核对 | 返回 `passed` 与分项差异清单 |
| `POST /api/export/html` | 生成并同步写入 `docs/data_dictionary.html` | 返回文件内容或下载流 |
| `POST /api/export/xlsx` | 传入 `{"mode": "aerospace\|generic", "include_sample": true}` 生成防呆 Excel | 返回 `.xlsx` 二进制流 |
| `POST /api/export/change-report` | 传入起止时间或事件区间导出《累计变更审查说明》 | 支持 `format=md` 或 `csv` |
| `POST /api/import/preview` | 预览 JSON/CSV 导入校验结果与属性级 Diff | **只读不落盘** |
| `POST /api/import/commit` | 提交导入并记录同一 `batch_id` 履历 | 校验 `actor`、`change_reason` 后原子替换 |

### 6.2 命令行接口（`python -m src.dict_cli`）
必须支持以下无头子命令，便于脚本、其他 Agent 与自动化测试直接调用：
- `python -m src.dict_cli seed`：生成或校验初始 `schema/dictionary.json` 与创世履历（支持 `--force` 重建）
- `python -m src.dict_cli serve --port 8765 [--open]`：启动本地工作台（`--open` 自动打开默认浏览器）
- `python -m src.dict_cli audit-contract`：执行字典 vs 代码 vs CSV 契约核对，发现阻断项时返回非零退出码
- `python -m src.dict_cli audit-data --dir assets/aerospace_templates --mode aerospace [--out report.md]`：执行业务数据体检
- `python -m src.dict_cli export-html --out docs/data_dictionary.html`：生成单文件离线阅览版
- `python -m src.dict_cli export-xlsx --mode aerospace --out output/client_aerospace_template.xlsx [--blank]`：生成带下拉防错的客户填报 Excel
- `python -m src.dict_cli export-changes [--since 2026-12-01] [--out output/change_report.md]`：导出累计变更审查说明

---

## 7. 与现有计算引擎（`src/schema.py`）的联动方式

1. **保持既有接口零破坏**：`load_aerospace_dataset(data_dir)` 与 `load_generic_dataset(data_dir)` 签名与默认返回值完全不变。
2. **新增轻量挂载点**：在 `src/dict_audit.py` 提供 `audit_dataset_directory(data_dir, mode="aerospace") -> DatasetAuditReport`，并在 `src/schema.py` 增加可选参数 `run_dict_audit: bool = False`（默认 `False` 不影响既有单测性能；设为 `True` 时将体检 `warnings` 并入 `dataset.warnings`，若存在阻断 `ERROR` 则抛出含全部清单的清晰 `ValueError`）。
3. **文件原子写回保障**：`src/dict_store.py` 写 `schema/dictionary.json` 时必须采用“同目录写临时文件 → `flush` + `fsync` → `os.replace`”模式，防止写入中断损坏权威文件；写 `schema/changelog.jsonl` 采用 UTF-8 追加模式。

---

## 8. 实施里程碑与强制验收清单

### 8.1 建议执行顺序
- **M1（权威数据层与初始化）**：实现 `dict_models.py`、`dict_store.py`、`dict_seed.py`，生成完整且人工可读质量高的 `schema/dictionary.json` 与创世 `schema/changelog.jsonl`（确保 28 个对象、全部列、全部策略参数、全部中文说明、单位、消费角色与跨字段规则 100% 就位）。
- **M2（审计与导出引擎）**：实现 `dict_audit.py`（数据体检 + 四方契约核对）、`dict_export.py`（单文件离线 HTML + 纯标准库/可选 `openpyxl` 的带下拉验证 `.xlsx` + 变更审查报告）与 `dict_cli.py`。
- **M3（本地 Web 工作台）**：实现 `dict_server.py`、`src/dict_web/`（4 大视图 + 编辑抽屉 + Diff 展示 + 安全导入预览）及 `start_data_dictionary.cmd`。
- **M4（全量验收与回归）**：编写并跑通 `tests/test_dictionary.py`，导出最新 `docs/data_dictionary.html`，回归跑通原有 `tests/test_engine.py`。

### 8.2 强制验收标准（共 12 条，执行 Agent 须逐条实测并附实际输出证据）
1. **全量覆盖对齐**：`python -m src.dict_cli audit-contract` 返回退出码 `0`——商业航天 10 表、通用 9 表、输出 8 表、表 7 策略项与 `src/schema.py` 字段 100% 对齐，零漏列、零虚标消费状态（明确验证 `04b_leadtime_history_log.csv` 为 `reference_only`/`reserved_unused`）。
2. **无 `localStorage` 持久化验证**：通过 HTTP API 修改某字段中文名与详细说明后，重启 `dict_server` 再查 `GET /api/dictionary`，修改完整保留且磁盘 `schema/dictionary.json` 已更新。
3. **变更原因硬拦截**：调用 `PUT /api/fields/<id>` 时留空或少于 4 字 `change_reason`，返回 HTTP `400`，不改动磁盘文件也不追加空履历。
4. **属性级 Diff 与代码影响标记**：把某字段 `unit_code` 从 `CNY_YUAN` 试改为 `CNY_WAN`（测试临时目录中），`changelog.jsonl` 新行必须准确记录 `diff.unit_code = {"before": "CNY_YUAN", "after": "CNY_WAN"}` 且 `impacts_code == true`。
5. **软删除与稳定 ID**：对字段执行停用或改名，原记录留在 `fields[]` 中且 `id` 不变，历史履历完整可查。
6. **正常数据体检通过**：对 `assets/aerospace_templates` 与 `assets/data_templates` 运行 `audit-data`，`ERROR` 数量必须为 `0`。
7. **异常数据精准拦截**：在临时拷贝数据中人为注入 4 类故障——① 缺必填单元格；② `mfg_or_sup_lt_p90 < mfg_or_sup_lt_p50`；③ 非法枚举值；④ 把 `unit_selling_price` 错填为远小于成本的数值（疑似元/万元混用）——`audit-data` 必须精准产出对应 3 条 `ERROR` 与 1 条 `WARNING` 并指出文件名与行号。
8. **Excel 防呆导出可用**：运行 `export-xlsx` 生成商业航天与通用基线 `.xlsx`；用 `zipfile` + XML 解析验证工作簿包含 `00_填表分工与填写说明`、全部数据表、隐藏页 `_enums` 且枚举列均含合法 `<dataValidation type="list">` 节点（不依赖 `openpyxl` 也能通过）。
9. **离线单页 HTML 可用**：生成的 `docs/data_dictionary.html` 不含任何 `http://` / `https://` 外部脚本或样式链接，内嵌完整字典与履历 JSON，可离线独立渲染搜索、筛选、详情与血缘。
10. **安全导入无脏覆盖**：导入缺列的 CSV 时预览能正确检出变更且**不会**借用首行字段属性污染新增字段；确认提交后生成同一 `batch_id` 履历。
11. **累计变更说明导出**：针对含多次修改的临时历史导出 `.md` 与 `.csv` 变更审查说明，准确列出新增、停用及逐字段改前/改后属性表。
12. **既有计算引擎回归无损**：运行 `python tests/test_dictionary.py` 与 `python tests/test_engine.py` 均全部通过（注：若 Gurobi 授权在受限环境不可读，按原有跳过逻辑通过 HiGHS/CPLEX 校验）。
