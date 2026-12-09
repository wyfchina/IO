# 商业航天控制系统“双战略方案”量化评估数据搜集模板说明

> **文档用途**：本规范与 [aerospace_dual_strategy_model.md](./aerospace_dual_strategy_model.md) 严格一一对应，专为**商业航天控制系统（星务计算机 OBC、星敏感器、动量轮/CMG、陀螺、电源/推进驱动模块等）**企业设计，用于采集评估 **情景 A（偏商业星座脉动批产）** vs **情景 B1/B2（批产 + 高可靠定制并重）** 所需的全量数据。  
> **配套 Excel 可填模板目录**：[`assets/aerospace_templates/`](../assets/aerospace_templates/)（全部为 UTF-8-BOM 编码 `.csv` 文件，Windows 下可用 Excel 直接双击打开填写无中文乱码，且内置了一套 **18 个料号、涵盖批产+定制双轨、宇航/COTS 防火墙、氮气柜/洁净室库容与热真空罐 AIT 瓶颈**的完整样板数据）。  
> **与通用基线的关系**：原有通用制造模板 [data_collection_template.md](./data_collection_template.md) 及 [`assets/data_templates/`](../assets/data_templates/) 保持不变；本模板为其面向商业航天高端装备行业的深度定制版。

---

## 一、10 张模块化采集表与客户内部部门分工清单

发给商业航天客户搜集数据时，建议按以下牵头部门拆分下发，避免单一部门填不全：

| 序号 | 模板文件名 | 核心采集内容 | 建议客户牵头部门 | 必填度 |
| :---: | :--- | :--- | :--- | :---: |
| **表 1** | [`01_items_master.csv`](../assets/aerospace_templates/01_items_master.csv) | 物料主数据（质量等级防火墙、冻结状态、呆滞率、DPA 抽检、硬报废/复验双通道效期、库容单耗、AIT 瓶颈归属） | **供应链计划部牵头**（质量/研发/财务/仓储协同） | **必填** |
| **表 2** | [`02_bom_edges.csv`](../assets/aerospace_templates/02_bom_edges.csv) | BOM 结构、单耗、装配损耗、**入厂筛选通过率**、替代组与批号一致规则 | **总体/研发/工艺部（PLM/ERP）** | **必填** |
| **表 3A** | [`03a_fg_plan_and_economics.csv`](../assets/aerospace_templates/03a_fg_plan_and_economics.csv) | 成品滚动前瞻计划、`FDU` 兑现率、**波次计划误差标准差**、分级 `CTT`、单套售价与毛利（用于算净 ROI） | **市场/项目管理部 + 财务部** | **必填** |
| **表 3B** | [`03b_mission_launch_schedule.csv`](../assets/aerospace_templates/03b_mission_launch_schedule.csv) | 未来 12 个月发射任务/波次排期明细（含正样 FM/鉴定件 QM、发射窗口硬红线、所属星座） | **型号总师办 / 项目管理部** | 推荐（驱动 365 天仿真与压测） |
| **表 3C** | [`03c_demand_correlation.csv`](../assets/aerospace_templates/03c_demand_correlation.csv) | 成品/星座需求相关性矩阵（精准区分“跨星座真池化”与“同箭发射伪池化”） | **市场部 + 咨询顾问共同标定** | **必填** |
| **表 4A** | [`04a_leadtime_bimodal_params.csv`](../assets/aerospace_templates/04a_leadtime_bimodal_params.csv) | 提前期四段拆解（审批/制造/筛选/排队）+ **整批拒收/试验返工双峰跳跃参数** | **采购部 + AIT 生产测试部** | **必填** |
| **表 4B** | [`04b_leadtime_history_log.csv`](../assets/aerospace_templates/04b_leadtime_history_log.csv) | 历史 PO/工单/AIT 实绩日志（含缺料等待与返工剥离，用于校准表 4A） | **采购 SRM + 车间 MES** | 选填（有则校准更准） |
| **表 5** | [`05_warehouse_zones.csv`](../assets/aerospace_templates/05_warehouse_zones.csv) | 特种受控库区库容上限（氮气防静电柜、千级洁净室、防磁库、宇航危化库等） | **仓储物流部 / 器材库** | **必填** |
| **表 6** | [`06_ait_drum_resources.csv`](../assets/aerospace_templates/06_ait_drum_resources.csv) | AIT 瓶颈试验设备表（热真空罐/振动台/光学暗室的拼罐容量、批产 vs 定制耗时与通过率、**B2 隔离新增设备年费**） | **AIT 试验中心 + 生产制造部** | **必填** |
| **表 7** | [`07_global_policy_and_stress.csv`](../assets/aerospace_templates/07_global_policy_and_stress.csv) | 全局策略、资金成本 `WACC`、三轨分流门槛、超长交期 `LTF` 档位与**双黑天鹅压测参数** | **企业高管 + 咨询顾问拍板** | **必填** |

---

## 二、商业航天客户填表必守的 6 条“数据防坑红线”

顾问在启动会（Kick-off）向客户发模板时，务必重点强调以下 6 条业务口径红线，防止“垃圾进、垃圾出”：

1. **质量等级防火墙红线（防“伪共用”）**：  
   同一物理功能的器件（例如某型号 FPGA），若**宇航抗辐射级（`SPACE_RADHARD`）**与**工业筛选级（`COTS_SCREENED`）**不可混用，**必须在表 1 拆成两条独立 `item_id` 并填不同的 `qualification_group`**；只有经质量部门书面认可完全兼容的物料，才允许共用节点并享受风险池化红利。
2. **技术状态冻结红线（防 ECN 改版报废）**：  
   仍在频繁改版的定制单机、定制 PCBA、非标结构件，表 1 的 `design_freeze_status` 务必如实填 `PENDING_ECN`——模型会自动锁定其为零库存（`ZERO_STOCK_ETO`），绝不在未冻结层囤货。
3. **非正态脉冲防坑红线（`wave_error_std_qty` 填法）**：  
   商业星座常按月/季集中交付（如每月发一箭 6 星）。表 3A 的 `wave_error_std_qty` **严禁拿每天 `0,0,...,6,0` 的日流水去算日标准差**！必须填**“单个主发射波次周期（如每 30 天或每 90 天）内，实际交付量与滚动计划的偏差标准差（单位：套/波次）”**。
4. **DPA 固定批次抽检与按件筛选良率分离红线**：  
   入厂筛选的按比例报废（如 95% 通过）填在表 2 的 `screening_yield`；每采购一批固定拆检破坏的 DPA 样本量（如每批固定拆 3 颗）单独填在表 1 的 `fixed_dpa_sample_qty`，绝不混算。
5. **保质期双通道区分红线（`SCRAP` vs `RETEST`）**：  
   宇航胶水、特种电芯这类到期必须扔的填 `SCRAP`；宇航电子元器件满 2 年花钱复验即可延寿的填 `RETEST`，并如实填写复验周期、复验费与**装星最大出厂年限（`max_date_code_years`，如 5 年）**。
6. **全表自然日与财务口径统一红线**：  
   全部提前期、`CTT`、波次周期、保质期统一按**自然日（Calendar Days）**填报；表 1 物料直接成本仅填**直接变动现金流出**（不含固定设备折旧与固定人工分摊），而情景 B2 新增隔离试验设备的年折旧/外协保底费单独填入表 6 的 `isolation_annual_capex_opex_B2`。

---

## 三、核心新增/升级字段速查字典

### 表 1：`01_items_master.csv`（相对通用基线的关键航天扩展列）

| 字段名 | 中文含义 | 格式 / 枚举 / 单位 | 在模型中的精确作用 |
| :--- | :--- | :--- | :--- |
| `business_track` | 所属业务轨道 | `BATCH_CONSTELLATION` / `CUSTOM_HIGH_REL` / `SHARED_PLATFORM` | 区分情景 A（剔除纯定制专有件）与情景 B1/B2 范围 |
| `quality_grade` | 质量/抗辐射等级 | `SPACE_RADHARD` / `MIL_HIGH_REL` / `COTS_SCREENED` / `MECH_STD` | 质量审计标签与呆滞/采购特征分类 |
| `qualification_group` | 认证兼容组 | 文本编码 | **防火墙主键**：校验是否跨等级误混 |
| `design_freeze_status` | 技术状态冻结标志 | `FROZEN` / `PENDING_ECN` | `PENDING_ECN` 自动强制进入轨道 3（零库存） |
| `regime_override` | 三轨模式人工覆盖 | `AUTO` / `FLOW_FDU` / `DISCRETE_RESERVE` / `ZERO_STOCK_ETO` | 默认 `AUTO` 自动分流，支持专家按经验强制指定 |
| `discrete_wave_protect_count` | 离散储备保护波次数 | 整数（如 `1` 或 `2`） | 仅轨道 2 生效：自动核定 $Q_i^{\text{res}}$ 的波次倍数 |
| `discrete_reserve_qty_override` | 离散储备人工件数 | 整数（选填） | 人工直接指定 $Q_i^{\text{res}}$，优先级高于自动核定 |
| `unit_screening_var_cost` | 单件变动筛选费 | 元 / 基础单位 | 累加进底层原料直接材料现金 $c_i^{\text{DM}}$ |
| `obsolescence_risk_rate` | 年度 ECN 呆滞率 | 小数（如 `0.02`~`0.40`） | 计入年化综合持有费率 $h_i = c^{\text{DM}}(r_{\text{WACC}} + r^{\text{obs}}) + c^{\text{retest}}$ |
| `fixed_dpa_sample_qty` | 固定 DPA 抽检件数 | 基础单位 / 批 | 独立计入离散储备批量与年度 DPA 成本 |
| `dpa_test_fee_per_lot` | 单批 DPA 检测费 | 元 / 批 | 计入年度质量检测成本账单 |
| `expiry_action` | 效期到期处置方式 | `NONE` / `SCRAP` / `RETEST` | 决定走硬报废库龄红线还是复验延寿 + Date Code 上限 |
| `retest_cycle_days` / `retest_cost_per_unit` | 复验周期 / 单件复验费 | 自然日 / 元 | 折算单件年化复验费 $c_i^{\text{retest,yr}}$ 计入 $h_i$ |
| `max_date_code_years` | 装星最大出厂年限 | 年（如 `5`；无限制填 `99`） | 可复验器件跨层累计库龄的绝对天花板 |

### 表 3A：`03a_fg_plan_and_economics.csv`（需求计划 + 商业财务联算）

| 字段名 | 中文含义 | 单位 | 填报说明 |
| :--- | :--- | :--- | :--- |
| `horizon_days` / `planned_horizon_qty` | 前瞻视界 / 计划总量 | 自然日 / 套 | 视界须 $\ge \max(\text{DLT},\; \text{主波次周期})$ |
| `wave_cycle_days` / `typical_wave_qty` | 主发射波次周期 / 单波次套数 | 自然日 / 套 | 如每月发 6 颗填 `30` / `6`；半年定制 2 颗填 `180` / `2` |
| `plan_fulfillment_gamma` | 历史计划兑现校准系数 $\gamma_k$ | 小数（如 `0.85`） | 历史实际交付 / 滚动计划，防计划画大饼 |
| `wave_error_std_qty` | **主波次计划兑现误差标准差** | 套 / 波次 | **防脉冲陷阱**：只统计波次交付量偏差，不按日流水算 |
| `eol_days_remaining` | 距版本换代/停产剩余天数 | 自然日（无填 `9999`） | 用于触发换代收尾清库校验 |
| `ctt_days` / `target_confidence_alpha` | 交期窗口 / 目标置信度 | 自然日 / 小数 | 支持分级设置（如批产 `0.90`、高可靠定制 `0.95`） |
| `unit_selling_price` / `unit_gross_margin` | 单套售价 / 单套账面毛利 | **万元 / 套** | 直接支撑单位亿元营收库存对比与定制增量净 ROI |

### 表 4A：`04a_leadtime_bimodal_params.csv`（提前期四段拆解 + 双峰返工）

| 字段名 | 中文含义 | 单位 | 填报说明 |
| :--- | :--- | :--- | :--- |
| `admin_license_lt_p50` | 商务招采/进出口许可天数 | 自然日 | 进口宇航芯片常含 15–45 天许可证审批期 |
| `mfg_or_sup_lt_p50` / `p90` | 制造/采购中位与 90% 分位天数 | 自然日 | 仅填净加工/采购周期（不含缺料等待），自动拟合右偏分布 |
| `dpa_screening_lt_p50` | 入厂二次筛选/DPA 周期 | 自然日 | 如宇航芯片 25–40 天，COTS 筛选 7–14 天 |
| `batch_reject_or_rework_prob` | 整批拒收 / 试验返工概率 | 0~1 小数 | 如批产 AIT 返工 `0.05`，定制首件 AIT 返工 `0.30` |
| `jump_extra_lt_min_days` / `max_days` | 拒收/返工额外跳跃天数区间 | 自然日 | 触发后叠加的阶梯延误（如返工 `+20~35 天`，芯片重采 `+90~150 天`） |

### 表 6：`06_ait_drum_resources.csv`（AIT 瓶颈设备与三情景产能配置）

| 字段名 | 中文含义 | 单位 | 填报说明 |
| :--- | :--- | :--- | :--- |
| `batch_capacity_units` / `custom_capacity_units` | 批产/定制单次同测拼罐容量 | 台 / 次 | 如热真空罐批产可同烤 `4` 台、定制因试验大纲独立通常独占 `1` 台 |
| `batch_run_days_mean` / `std` / `fpy` | 批产单次试验均值/标准差/一次通过率 | 自然日 / 小数 | 刻画“快车”节拍特征 |
| `custom_run_days_mean` / `std` / `fpy` | 定制单次试验均值/标准差/一次通过率 | 自然日 / 小数 | 刻画“慢车 + 高返工”特征 |
| `mixed_preempt_factor` | 混线返工插队放大系数 | $\ge 1.0$ | 情景 B1 中定制星返工优先抢罐对批产排队的冲击放大 |
| `units_count_scen_A / B1 / B2_batch / B2_custom` | 三情景设备配置台数 | 台（可小数代表外协折算） | 驱动 Kingman 负荷率与 365 天 DES 队列仿真 |
| `isolation_annual_capex_opex_B2` | **情景 B2 隔离新增设备年折旧+外协年费** | **万元 / 年** | 与情景 B1 的“混线复杂度税”直接对账 |

---

## 四、给咨询顾问的现场搜集落地技巧（如何一周内拿到可用数据）

商业航天企业的数据往往分散在 PLM、ERP、科研生产调度表与总师脑子里，切忌一次性追求 100% 精细度导致项目卡死：
1. **首周抓“80/20 代表性样板产品”**：先锁定公司最核心的 **2–3 个主力产品大类**（例如：商业星座批产星务机 + 星敏感器 + 1 款代表性高可靠定制星务机），把核心 3–5 层关键 BOM（重点覆盖**价值前 80% + 交期最长的 20% 核心宇航/COTS 器件 + 必经热真空/振动台单机**）填进模板；
2. **表 4A 优先于表 4B**：航天历史工单常混杂大量“等项目经费审批/等总体定指标”的脏数据，第一轮用采购主管与 AIT 试验室主任共同访谈标定的**表 4A（中位 + 90% 分位 + 返工概率）**往往比未经清洗的 ERP 日志更准；
3. **表 3C（相关性）与表 7（黑天鹅压测）放在高管访谈定**：由顾问引导 CEO、营销副总和供应链总监在 30 分钟内共同确认“主力星座延期几个月算真实风险、宇航芯片最坏拉长到几个月”，这样跑出来的结果管理层天然高度认可。
