# DDMRP 战略库存定位（解耦点寻优）数学规划模型

> **文档说明**：本文档基于 [Strategic Inventory Positioning.pdf](./mrp/Strategic%20Inventory%20Positioning.pdf)（*Orlicky's Material Requirements Planning, 3rd Ed.*, Chapter 23）的理论框架，针对**多品类、深层级 BOM、供需与提前期不确定**的制造供应链场景，构建一套可直接交由现代数学规划求解器（如 HiGHS、Gurobi、COPT、CPLEX）求解的**随机/概率混合整数线性规划模型（Stochastic / Chance-Constrained MILP）**。

---

## 1. 业务背景与问题界定

### 1.1 目标场景特征
- **成品规模**：200–300 个最终成品 SKU，归属于约 20 个产品大类（Product Families），同时包含备库型（`MTS`）与按单生产型（`MTO`）成品。
- **BOM 纵深**：6–10 层（中位数 7 层），展开后涵盖数千级中间自制半成品与底层采购原材料。
- **跨品复用**：底层原材料与中层标准半成品均存在约 20%–40% 的跨成品/跨大类共用率。
- **核心痛点**：
  1. **并行近关键路径遮挡**：深 BOM 下多条分支提前期接近，传统单点贪心评估（逐个测试净压缩）看到的单点收益趋近于零，无法识别组合解耦点。
  2. **纵向层级权衡复杂**：高层半成品解耦对交期压缩更显著，但单位直接材料成本高、最小生产批量（`MOQ`）大、需求风险池化（Risk Pooling）效应弱于底层通用件。
  3. **提前期（`MLT/PLT`）随机波动导致“假解耦”**：静态确定性 `MLT` 失真时，名义关键路径设缓冲后，真实瓶颈极易漂移至未设防分支，造成库存资金上升却未能真正压缩交期。

### 1.2 优化目标定位
寻求**工程意义上的满意均衡解（`ASR Equilibrium`）**：在满足 `MTO` 客户容忍时间（`CTT`）高分位可靠承诺与关键工序保护的前提下，综合权衡**全链路平均在手库存直接材料现金占用**与**解耦点运维复杂度**，实现总成本最小化。

---

## 2. 从 DDMRP 原文方法到数学模型的映射

| 原文要素（Chapter 23） | 数学模型中的对应结构 | 关键改进说明 |
| :--- | :--- | :--- |
| **矩阵 BOM（Matrix BOM）** | 统一物料有向无环图 $G = (V, E)$ | 天然表达任意层级的父子配比、跨大类共用件与多级嵌套关系 |
| **主动同步补货提前期（`ASRLT` / `DLT`）** | 节点补货路径变量 $L_i$、穿透提前期 $u_i$ 与缓冲提前期 $d_i$ | 利用 $L_i = u_i + d_i$ 精确线性化，原生支持多并行分支同时截断 |
| **客户容忍时间与市场潜在提前期** | `MTO` 成品分位数/CVaR 交期硬约束（或阶梯收益项） | 明确区分 `MTS`（成品已备库，追求降本）与 `MTO`（受限于 `CTT`） |
| **库存杠杆与波动汇集** | 跨成品聚合后的日均用量 $\text{ADU}_i$ 与聚合变异系数 $\text{CV}_i$ | 复用度越高，$\text{CV}_i$ 越低，自动映射更低的变异性系数 $v_i$（`VF`） |
| **直接材料成本口径** | 递归累计直接材料单价 $c_i^{\text{DM}}$ | 剥离固定制造费用分摊，真实反映库存增减对应的净现金流影响 |
| **关键作业保护与物理约束** | 候选集过滤 $V^{\text{elig}}$ 与必设保护集 $V^{\text{crit}}$ | 剔除不可存储中间态，支持瓶颈（Drum）前强制缓冲 |
| **`ASR Equilibrium` 与去冗余** | 单缓冲点管理门槛成本 $\lambda_i x_i$ | 收益不足以覆盖门槛或不在任何关键路径上的缓冲会被自动置零 |

---

## 3. 前置数据清洗与统计预计算（Pre-processing）

为保证模型保持**线性/凸结构**且避免“垃圾进、垃圾出”，以下参数在进入优化引擎前通过图算法与统计模块一次性预计算完成。

### 3.1 BOM 有向无环图构建与净展开系数
设 $G = (V, E)$ 为全量集成 BOM 有向无环图（DAG）：
- 边 $(i, j) \in E$ 的方向定义为**物流方向**（由上游子件 $i$ 指向直接下游父件 $j$），配比系数为 $r_{ij} > 0$（生产 1 件父件 $j$ 所需子件 $i$ 的数量，含标准工艺损耗率）。
- 记 $\mathcal{P}(j) = \{i \in V \mid (i, j) \in E\}$ 为节点 $j$ 的直接子件集合，$\mathcal{S}(i) = \{j \in V \mid (i, j) \in E\}$ 为节点 $i$ 的直接父件集合。
- 节点集合划分为：
  - $V^{\text{FG}} = V^{\text{MTS}} \cup V^{\text{MTO}}$：最终成品集合（$V^{\text{MTS}} \cap V^{\text{MTO}} = \emptyset$）；
  - $V^{\text{INT}}$：中间自制半成品集合；
  - $V^{\text{RAW}} = \{i \in V \mid \mathcal{P}(i) = \emptyset\}$：底层采购件/原材料集合。
- 按逆拓扑序递推计算任意节点 $i \in V$ 对最终成品 $k \in V^{\text{FG}}$ 的**总展开系数** $\phi_{ik}$（单位：件/件）：
  $$\phi_{kk} = 1, \qquad \phi_{ik} = \sum_{j \in \mathcal{S}(i)} r_{ij} \phi_{jk}, \quad \forall i \in V \setminus \{k\}$$

### 3.2 需求聚合、因子协方差与风险池化（Risk Pooling）参数预计算
设最终成品 $k \in V^{\text{FG}}$ 的日需求均值为 $\mu_k$（件/天），日需求标准差为 $\sigma_k$（件/天）。在 200–300 个成品规模下，人工两两标定相关系数极易产生非半正定（Non-PSD）矩阵并导致参数量膨胀，推荐采用**共享驱动因子协方差结构**（如共享项目波次、共享产线节拍或同一终端客户群因子 $f \in \mathcal{F}_{\text{dem}}$）：

$$\Sigma_{kk'} = \sum_{f \in \mathcal{F}_{\text{dem}}} \beta_{kf} \beta_{k'f} + \mathbb{I}(k = k') \sigma_{k,\text{idio}}^2$$

其中 $\beta_{kf}$ 为成品 $k$ 对共享因子 $f$ 的波动载荷，$\sigma_{k,\text{idio}}^2 \ge 0$ 为特质波动方差（该结构天然保证协方差矩阵 $\Sigma \succeq 0$ 半正定；若从外部直接读取手工标定的相关性矩阵，则须先执行最近半正定投影 $\Sigma \leftarrow U \max(\Lambda, 0) U^\top$）。由此，任意节点 $i \in V$ 的平均日用量 $\text{ADU}_i$（件/天）、聚合日需求标准差 $\sigma_i$（件/天）与需求变异系数 $\text{CV}_i$（无量纲）分别为：

$$\text{ADU}_i = \sum_{k \in V^{\text{FG}}} \phi_{ik} \mu_k$$

$$\sigma_i = \sqrt{\sum_{k \in V^{\text{FG}}} \sum_{k' \in V^{\text{FG}}} \phi_{ik} \phi_{ik'} \Sigma_{kk'}}, \qquad \text{CV}_i = \frac{\sigma_i}{\text{ADU}_i}$$

> **工程性质**：当底层原料或标准半成品被多个低相关成品共用时，$\text{CV}_i$ 显著低于单一成品的变异系数；而同项目绑定交付（$\Sigma_{kk'}$ 高正相关）则不会产生虚假的池化折减。按 DDMRP 缓冲剖面规则将 $\text{CV}_i$（结合供应可靠性）映射为节点的**变异性系数（Variability Factor）** $v_i \in (0, 1]$，即可在不引入非线性项的前提下刻画**跨品风险池化收益**。

### 3.3 直接材料变动现金与年化持有费率预计算
遵循原文现金流评估准则并统一存量资金与年度损益量纲，按拓扑序自底向上计算各节点直接材料单位成本 $c_i^{\text{DM}}$（元/件）及单件年化综合持有费率 $h_i$（元 / 件·年）：
- 对底层采购件 $i \in V^{\text{RAW}}$：$c_i^{\text{DM}} = p_i$（采购净价或标准直接采购单价）；
- 对自制半成品或成品 $j \in V \setminus V^{\text{RAW}}$：
  $$c_j^{\text{DM}} = c_j^{\text{ext}} + \sum_{i \in \mathcal{P}(j)} r_{ij} c_i^{\text{DM}}$$
  其中 $c_j^{\text{ext}} \ge 0$ 仅包含本工序发生的外协加工等**直接变动现金支出**，不计入固定折旧与固定人工分摊。
- **单件年化综合持有费率** $h_i$（元 / 件·年）：
  $$h_i = c_i^{\text{DM}} \cdot \bigl(r_{\text{WACC}} + r_i^{\text{obs}}\bigr)$$
  其中 $r_{\text{WACC}}$ 为企业加权资金成本率（年化），$r_i^{\text{obs}} \ge 0$ 为节点 $i$ 的年度工程变更（`ECN`）呆滞贬值与仓储损耗风险率（通常中高层定制半成品的 $r_i^{\text{obs}}$ 高于底层通用原材料）。

### 3.4 离散提前期（`MLT / PLT`）清洗与联合概率抽样
> **关键边界条件**：从 ERP/MES 历史工单提取自制件制造提前期（`MLT`）时，**必须剥离因上游子件齐套缺料导致的异常停工等待时间**（因为上游设缓冲本身就是为了消除缺料等待），仅保留正常的工序加工、换线、质检、转运及产能负荷排队波动。

为避免“6–10 层逐层取高分位再直接相加”造成的严重保守偏差（分位数膨胀），采用**基于场景集的联合抽样（Scenario Generation）**：
- 从清洗后的历史经验分布或拟合参数分布（如对数正态分布、Gamma 分布，保留共享产线或同一供应商的交期相关性）中抽取 $\Omega$ 个等权重（或带权重 $\pi_\omega$，$\sum_{\omega=1}^{\Omega} \pi_\omega = 1$）联合场景 $\omega \in \mathcal{W} = \{1, 2, \dots, \Omega\}$。
- 记场景 $\omega$ 下节点 $i$ 的单层离散提前期实现值为 $t_i^{(\omega)} > 0$（单位：天）。
- 对每个场景 $\omega$，按拓扑序预计算节点 $i$ 在完全无缓冲状态下的累计提前期上界（用于紧致 Big-$M$ 线性化，严禁使用任意大常数）：
  $$M_i^{(\omega)} = t_i^{(\omega)} + \max_{p \in \mathcal{P}(i)} M_p^{(\omega)} \quad \text{（若 } \mathcal{P}(i)=\emptyset \text{ 则 } M_i^{(\omega)} = t_i^{(\omega)}\text{）}, \qquad \overline{M}_i = \max_{\omega \in \mathcal{W}} M_i^{(\omega)}$$

---

## 4. 完整数学规划模型（SMILP）

### 4.1 集合与索引（Sets & Indices）

| 符号 | 含义说明 |
| :--- | :--- |
| $V$ | 全量 BOM 物料节点集合，索引 $i, j \in V$ |
| $E \subseteq V \times V$ | BOM 直接父子有向边集合，$(i, j) \in E$ 表示子件 $i$ 直接装入父件 $j$ |
| $V^{\text{MTS}} \subseteq V^{\text{FG}}$ | 备库型（Make-to-Stock）最终成品集合 |
| $V^{\text{MTO}} \subseteq V^{\text{FG}}$ | 按单型（Make-to-Order）最终成品集合 |
| $V^{\text{elig}} \subseteq V$ | 具备物理存储条件、允许设置库存缓冲的候选节点集合 |
| $V^{\text{crit}} \subseteq V^{\text{elig}}$ | 工艺控制点/瓶颈工序（Drum）前强制要求设置缓冲的节点集合 |
| $\mathcal{W} = \{1, \dots, \Omega\}$ | 提前期随机实现场景集合，索引 $\omega \in \mathcal{W}$ |
| $\mathcal{B} = \{1, \dots, B\}$ | 提前期系数（`LTF`）分段线性凹函数拟合区间集合，索引 $b \in \mathcal{B}$ |

### 4.2 输入参数与单位字典（Parameters & Units）

| 参数符号 | 含义说明 | 单位 |
| :--- | :--- | :--- |
| $\text{ADU}_i$ | 节点 $i$ 的平均日用量（已按 BOM 展开聚合） | 件/天 |
| $c_i^{\text{DM}}$ | 节点 $i$ 的单位直接材料变动成本（用于核算营运资金存量） | 元/件 |
| $h_i$ | 节点 $i$ 的单件年化综合持有费率（含 `WACC` 与呆滞贬值风险率） | 元/(件·年) |
| $v_i$ | 节点 $i$ 的变异性系数（`VF`，由聚合 $\text{CV}_i$ 与供应波动性确定） | 无量纲 |
| $\ell_i$ | 节点 $i$ 的基准提前期系数（`LTF`，固定分档模式下使用；分段模式见 4.5.4） | 无量纲 |
| $\text{MOQ}_i$ | 节点 $i$ 的最小生产批量或最小采购起订量 | 件 |
| $\text{OC}_i$ | 节点 $i$ 的期望最小订货/排产周期（Order Cycle） | 天 |
| $q_i^{\text{spike}}$ | 节点 $i$ 在集中波次齐套/脉冲提货场景下的单次最大同步领用峰值（无脉冲时取 `0`） | 件 |
| $\text{CTT}_k$ | `MTO` 成品 $k \in V^{\text{MTO}}$ 的客户容忍时间（Customer Tolerance Time） | 天 |
| $\alpha \in (0.5, 1)$ | 提前期保护与交期承诺的目标置信水平（如 `0.85` 或 `0.90`） | 无量纲 |
| $t_i^{(\omega)}$ | 场景 $\omega$ 下节点 $i$ 的单层离散制造或采购提前期 | 天 |
| $\pi_\omega$ | 场景 $\omega$ 的发生概率（等权抽样下 $\pi_\omega = 1/\Omega$） | 无量纲 |
| $M_i^{(\omega)}, \overline{M}_i$ | 场景 $\omega$ 下及跨场景最大的节点无缓冲累计提前期紧上界 | 天 |
| $\lambda_i \ge 0$ | 节点 $i$ 设立单个缓冲区的年化运维门槛成本（反映运维复杂度与 `ASR` 无差异阈值） | 元/年 |
| $K_{\max}$ | 全系统允许设立的最大库存解耦点总数上限（可选治理约束） | 个 |
| $\rho_k^{\text{late}}$ | `MTO` 成品 $k$ 超出 $\text{CTT}_k$ 的单位天数软约束年化惩罚权重（用于诊断不可行交期） | 元/(天·年) |

### 4.3 决策变量（Decision Variables）

1. **核心二进制战略定位变量**：
   - $x_i \in \{0, 1\},\; \forall i \in V$：若在节点 $i$ 设置解耦库存缓冲区，则 $x_i = 1$；否则 $x_i = 0$。

2. **场景级路径提前期分解变量（针对每个节点 $i \in V$ 与场景 $\omega \in \mathcal{W}$）**：
   - $u_i^{(\omega)} \ge 0$（单位：天）：场景 $\omega$ 下节点 $i$ **向下游父件传递的未解耦穿透提前期**（若 $x_i = 1$，则被缓冲区完全吸收，$u_i^{(\omega)} = 0$）。
   - $d_i^{(\omega)} \ge 0$（单位：天）：场景 $\omega$ 下节点 $i$ **作为缓冲区自身需承受的解耦补货提前期**（若 $x_i = 0$，则不建缓冲，$d_i^{(\omega)} = 0$）。
   > 注：节点 $i$ 在场景 $\omega$ 下的真实 `ASRLT / DLT` 即为 $L_i^{(\omega)} = u_i^{(\omega)} + d_i^{(\omega)}$。

3. **规划期缓冲设计与风险度量变量**：
   - $\hat{d}_i \ge 0,\; \forall i \in V$（单位：天）：节点 $i$ 在置信水平 $\alpha$ 下用于核定缓冲区大小的**设计解耦提前期（Design `DLT`）**。
   - $w_i \ge 0,\; \forall i \in V$（单位：天）：节点 $i$ 经提前期系数（`LTF`）折算后的有效提前期乘数（$w_i = \hat{d}_i \cdot \ell_i(\hat{d}_i)$）。
   - $\text{RZ}_i \ge 0,\; \forall i \in V$（单位：件）：节点 $i$ 的红区库存总量（`TOR`）。
   - $\text{GZ}_i \ge 0,\; \forall i \in V$（单位：件）：节点 $i$ 的绿区库存总量。
   - $\text{AOH}_i \ge 0,\; \forall i \in V$（单位：件）：节点 $i$ 的稳态平均在手库存量（Average On-Hand）。
   - $\zeta_i^{\text{buf}} \in \mathbb{R},\; \eta_i^{(\omega)} \ge 0$（单位：天）：用于计算缓冲设计 `DLT` 尾部分位数（CVaR）的辅助连续变量。
   - $\zeta_k^{\text{mto}} \in \mathbb{R},\; \xi_k^{(\omega)} \ge 0,\; s_k^{\text{late}} \ge 0$（单位：天）：用于校验 `MTO` 成品 $k \in V^{\text{MTO}}$ 交期高分位达标的辅助变量与交期超期松弛变量。

---

### 4.4 目标函数（Objective Function）

统一以**年化经济成本（元/年）**为量纲，最小化**全链路平均在手库存年化持有总成本（资金占用 + 呆滞风险）**、**缓冲点年化治理门槛成本**与**`MTO` 交期不可行诊断惩罚**之和：

$$\min \quad Z = \underbrace{\sum_{i \in V} h_i \cdot \text{AOH}_i}_{\text{全链路年化库存持有成本（元/年）}} + \underbrace{\sum_{i \in V} \lambda_i x_i}_{\text{解耦点年化运维与均衡门槛（元/年）}} + \underbrace{\sum_{k \in V^{\text{MTO}}} \rho_k^{\text{late}} s_k^{\text{late}}}_{\text{MTO 交期缺口诊断项}} + \varepsilon \sum_{i \in V} \sum_{\omega \in \mathcal{W}} \pi_\omega u_i^{(\omega)}$$

> **说明**：
> - 当客户交期在物理上可满足时，取充分大的 $\rho_k^{\text{late}}$ 可迫使 $s_k^{\text{late}} = 0$（即严格满足 `CTT`）；当个别 `MTO` 成品即使全链路设缓冲仍因单层加工时间过长而超过 `CTT` 时，$s_k^{\text{late}} > 0$ 能防止求解器直接报错无解，并精准定位需改 `MTS` 或需工艺提速的具体 SKU。
> - 末项 $\varepsilon > 0$ 为极小正则项（如 $\varepsilon = 10^{-4}$），用于消除非关键路径上未缓冲节点 $u_i^{(\omega)}$ 的数值松弛，使所有节点的 $u_i^{(\omega)}$ 自动紧贴其真实最长路径值。

---

### 4.5 约束条件（Constraints）

#### 4.5.1 战略定位边界与策略约束
```text
（1）不可物理存储或工艺连续节点禁止设缓冲
（2）关键瓶颈（Drum）前必设保护点强制激活
（3）MTS 成品默认在成品端设缓冲；MTO 成品禁止在成品端备库
（4）可选：全系统最大缓冲节点总数预算约束
```

$$x_i = 0, \qquad \forall i \in V \setminus V^{\text{elig}}$$

$$x_i = 1, \qquad \forall i \in V^{\text{crit}}$$

$$x_k = 1, \qquad \forall k \in V^{\text{MTS}}$$

$$x_k = 0, \qquad \forall k \in V^{\text{MTO}}$$

$$\sum_{i \in V^{\text{elig}}} x_i \le K_{\max}$$

---

#### 4.5.2 场景化 `DLT`（`ASRLT`）递推与精确解耦线性化约束
对每一个随机提前期场景 $\omega \in \mathcal{W}$：

1. **自身离散提前期基准约束**（涵盖底层采购件及所有子件均已设缓冲的父件）：
   $$u_i^{(\omega)} + d_i^{(\omega)} \ge t_i^{(\omega)}, \qquad \forall i \in V,\; \forall \omega \in \mathcal{W}$$

2. **BOM 父子最长无保护路径递推约束**（同时覆盖所有并行分支）：
   $$u_j^{(\omega)} + d_j^{(\omega)} \ge t_j^{(\omega)} + u_i^{(\omega)}, \qquad \forall (i, j) \in E,\; \forall \omega \in \mathcal{W}$$

3. **缓冲吸收与穿透互斥约束**（紧致节点级 Big-$M$）：
   $$u_i^{(\omega)} \le M_i^{(\omega)} (1 - x_i), \qquad \forall i \in V,\; \forall \omega \in \mathcal{W}$$
   $$d_i^{(\omega)} \le M_i^{(\omega)} x_i, \qquad \forall i \in V,\; \forall \omega \in \mathcal{W}$$

> **数学机理校验**：
> - 若节点 $i$ **设缓冲**（$x_i = 1$）：由上式立即得 $u_i^{(\omega)} = 0$（向上游路径在此彻底截断，下游父件不再感知 $i$ 及其上游的提前期），同时 $d_i^{(\omega)} \ge \max_{p \in \mathcal{P}(i)} \bigl(t_i^{(\omega)} + u_p^{(\omega)}\bigr)$ 准确记录场景 $\omega$ 下补足节点 $i$ 缓冲区所需的真实 `DLT`。
> - 若节点 $i$ **不设缓冲**（$x_i = 0$）：立即得 $d_i^{(\omega)} = 0$（不产生任何缓冲库存），同时 $u_i^{(\omega)} \ge \max_{p \in \mathcal{P}(i)} \bigl(t_i^{(\omega)} + u_p^{(\omega)}\bigr)$ 将未保护累计提前期原原本本向下游父件穿透。
> - 若某父件有两条长度相近的并行分支 $i_1, i_2$，只有当两者（或其上游关键节点）协同满足截断条件使 $\max(u_{i_1}^{(\omega)}, u_{i_2}^{(\omega)})$ 下降时，父件的 $u_j^{(\omega)} + d_j^{(\omega)}$ 才会真正下降——**彻底消除单点贪心测试的“近关键路径遮挡”盲区**。

---

#### 4.5.3 提前期概率分布聚合：防“假解耦”与抗分位数膨胀约束
在每个场景 $\omega$ 内，多层级串联提前期先完成真实随机变量求和与并行取大（$u_i^{(\omega)}, d_i^{(\omega)}$），再跨场景提取高分位风险度量。以下给出两种标准建模选项（工程上**首选选项 A**，保持纯线性凸结构且无需额外整数变量）：

##### 选项 A：条件风险价值（CVaR / 尾部期望）线性约束（推荐主力形式）
- **缓冲节点的设计 `DLT` 核定**（对所有 $i \in V^{\text{elig}}$，取置信水平 $\alpha$ 下的尾部均值作为稳健设计提前期 $\hat{d}_i$）：
  $$\hat{d}_i \ge \zeta_i^{\text{buf}} + \frac{1}{1 - \alpha} \sum_{\omega \in \mathcal{W}} \pi_\omega \eta_i^{(\omega)}, \qquad \forall i \in V^{\text{elig}}$$
  $$\eta_i^{(\omega)} \ge d_i^{(\omega)} - \zeta_i^{\text{buf}}, \qquad \eta_i^{(\omega)} \ge 0, \qquad \forall i \in V^{\text{elig}},\; \forall \omega \in \mathcal{W}$$
  $$\hat{d}_i \le \overline{M}_i x_i, \qquad \forall i \in V$$

- **`MTO` 成品客户容忍时间（`CTT`）可靠度约束**（对所有 $k \in V^{\text{MTO}}$）：
  $$\zeta_k^{\text{mto}} + \frac{1}{1 - \alpha} \sum_{\omega \in \mathcal{W}} \pi_\omega \xi_k^{(\omega)} \le \text{CTT}_k + s_k^{\text{late}}, \qquad \forall k \in V^{\text{MTO}}$$
  $$\xi_k^{(\omega)} \ge u_k^{(\omega)} - \zeta_k^{\text{mto}}, \qquad \xi_k^{(\omega)} \ge 0, \qquad \forall k \in V^{\text{MTO}},\; \forall \omega \in \mathcal{W}$$

##### 选项 B：精确分位数机会约束（Exact $\alpha$-Quantile / VaR 形式，可选）
若业务要求严格按联合准时率 $\mathbb{P}\bigl(u_k^{(\omega)} \le \text{CTT}_k,\; \forall k \in V^{\text{MTO}}\bigr) \ge \alpha$ 考核，引入场景违约指示变量 $z_\omega \in \{0, 1\}$（仅增加 $\Omega$ 个 0-1 变量，如 $\Omega = 100$）：

$$u_k^{(\omega)} - \text{CTT}_k - s_k^{\text{late}} \le M_k^{(\omega)} z_\omega, \qquad \forall k \in V^{\text{MTO}},\; \forall \omega \in \mathcal{W}$$

$$\hat{d}_i \ge d_i^{(\omega)} - M_i^{(\omega)} z_\omega, \qquad \forall i \in V^{\text{elig}},\; \forall \omega \in \mathcal{W}$$

$$\sum_{\omega \in \mathcal{W}} \pi_\omega z_\omega \le 1 - \alpha$$

---

#### 4.5.4 DDMRP 缓冲区尺寸（红/黄/绿区）与平均在手库存约束
按照 DDMRP 标准缓冲计算方程（Chapter 24），将设计解耦提前期 $\hat{d}_i$ 映射为红区（`RZ`）、绿区（`GZ`）与稳态平均在手库存（`AOH`）：

1. **有效提前期乘数 $w_i = f_i(\hat{d}_i) = \hat{d}_i \cdot \ell_i(\hat{d}_i)$ 的建模**：
   - **模式一：固定类别系数线性模式**（按物料层级或属性预设常数 $\ell_i$，零额外辅助变量，推荐快速求解）：
     $$w_i = \ell_i \hat{d}_i, \qquad \forall i \in V$$
   - **模式二：DDMRP 分档 `LTF` 精确分段线性模式（SOS2）**（当 `LTF` 随 $\hat{d}_i$ 增大呈阶梯递减——如短提前期取高 `LTF`、长提前期取低 `LTF` 时，为消除分档边界跳变导致的“提前期变长红区反而缩小”畸变，在区间 $[0, \overline{M}_i]$ 上取连续折线断点 $0 = \tau_{i,0} < \tau_{i,1} < \dots < \tau_{i,B} = \overline{M}_i$ 及对应有效提前期值 $F_{i,b} = \tau_{i,b} \ell(\tau_{i,b})$，引入非负权重 $\theta_{i,b} \ge 0$ 构成 **SOS2（第二类特殊有序集）**）：
     $$\sum_{b=0}^{B} \theta_{i,b} = x_i, \qquad \hat{d}_i = \sum_{b=0}^{B} \tau_{i,b} \theta_{i,b}, \qquad w_i = \sum_{b=0}^{B} F_{i,b} \theta_{i,b}, \qquad \{\theta_{i,b}\}_{b=0}^{B} \in \text{SOS2}, \quad \forall i \in V^{\text{elig}}$$
     $$w_i = 0, \qquad \forall i \in V \setminus V^{\text{elig}}$$

2. **红区库存（Red Zone = Red Base + Red Safety）**：
   $$\text{RZ}_i \ge \text{ADU}_i \cdot (1 + v_i) \cdot w_i, \qquad \forall i \in V$$

3. **绿区库存（Green Zone = $\max\{\text{MOQ}, \text{OC 批量}, \text{DLT 比例批量}\}$）**：
   $$\text{GZ}_i \ge \max\{\text{MOQ}_i,\; \text{ADU}_i \cdot \text{OC}_i\} \cdot x_i, \qquad \forall i \in V$$
   $$\text{GZ}_i \ge \text{ADU}_i \cdot w_i, \qquad \forall i \in V$$

4. **黄区库存与单波次脉冲领料保护（Order Spike Lower Bound）**：
   $$\text{YZ}_i = \text{ADU}_i \cdot \hat{d}_i, \qquad \text{TOR}_i = \text{RZ}_i, \qquad \text{TOY}_i = \text{RZ}_i + \text{YZ}_i, \qquad \text{TOG}_i = \text{RZ}_i + \text{YZ}_i + \text{GZ}_i$$
   当下游存在按波次集中齐套领料（单波次同步领用峰值 $q_i^{\text{spike}} > 0$）且节点设计解耦提前期 $\hat{d}_i$ 短于波次间隔时，平滑后的 $\text{ADU}_i \hat{d}_i$ 可能低于单次波次领料量，需补充绿区顶（`TOG`）防击穿下界：
   $$\text{RZ}_i + \text{ADU}_i \hat{d}_i + \text{GZ}_i \ge q_i^{\text{spike}} \cdot x_i, \qquad \forall i \in V$$

5. **稳态平均在手库存（Average On-Hand）**：
   $$\text{AOH}_i = \text{RZ}_i + \frac{1}{2} \text{GZ}_i, \qquad \forall i \in V$$

> **验证边界条件**：当 $x_i = 0$ 时，由 $\hat{d}_i \le \overline{M}_i x_i$ 得 $\hat{d}_i = 0$，红区、绿区与脉冲保护下界全部归零，在最小化目标驱动下 $\text{RZ}_i = \text{GZ}_i = \text{AOH}_i = 0$，未设缓冲节点不产生虚假库存成本；当 $x_i = 1$ 时，若中层半成品存在较大的换产批量 $\text{MOQ}_i$ 或较高的呆滞率 $r_i^{\text{obs}}$，$\frac{1}{2} \text{MOQ}_i h_i$ 会自动计入年化持有成本，反映中层备库的批量与呆滞代价。

---

## 5. 模型关键性质与大规模求解策略

### 5.1 自动去冗余性质（等价于 Figure 23-15 的 Un-buffer 分支）
在任意最优解 $x^*$ 中，对于任意非强制候选节点 $i \in V^{\text{elig}} \setminus (V^{\text{MTS}} \cup V^{\text{crit}})$：
- 若节点 $i$ 在所有场景 $\omega \in \mathcal{W}$ 下均不位于任何下游缓冲节点或 `MTO` 成品的有效关键路径上，则将 $x_i$ 由 $1$ 改为 $0$ 不会增大任何下游节点的 $\hat{d}_j$，也不会恶化任何 `MTO` 交期约束，但能严格减少年化成本 $h_i \text{AOH}_i + \lambda_i > 0$。
- 因此，**最优解天然满足无冗余缓冲条件**，无需事后手工遍历 Matrix BOM 执行 Un-buffer。

### 5.2 面向“200–300 成品、20 大类、6–10 层 BOM”的计算规模与分解策略
以典型规模 $|V| = 3,000$ 个料号、$|E| = 8,000$ 条 BOM 边、$\Omega = 80$ 个抽样场景估算（采用选项 A 的 CVaR 线性公式）：
- **0-1 整数变量数**：仅 $|V^{\text{elig}}| \le 3,000$ 个（与场景数 $\Omega$ **无关**！）；
- **连续变量数**：约 $2|V|\Omega \approx 4.8 \times 10^5$ 个；
- **线性约束数**：约 $(|E| + 3|V|)\Omega \approx 1.36 \times 10^6$ 条稀疏线性不等式。

**工程求解两阶段加速方案**：
1. **连通分量预分解**：构建无向投影图，无跨类共用件的独立产品大类自动拆分为独立子模型并行求解。
2. **两阶段 Benders / 场景筛选法（针对跨 20 大类耦合图）**：
   - **第一阶段（主筛选）**：先用较精简的代表性场景集（如 $\Omega_1 = 25 \sim 30$ 个聚类场景或均值+高分位压力场景）在数十秒内求出全局候选解耦方案；
   - **第二阶段（样本外压力校验与切平面迭代）**：固定候选 $x$，在 $\Omega_2 = 1,000$ 个蒙特卡洛全量场景上做前向 DAG 扫描（单次仅需毫秒级），识别触发“假解耦”或 `MTO` 违约的极端场景并动态加入主问题（Scenario Generation / Cutting-Plane），通常 2–4 轮即可收敛至高稳健工程均衡解。

---

## 6. 模型输出与样本外验证指标体系（Validation KPIs）

根据项目规范（见 [GEMINI.md](../GEMINI.md) 第 3.2 节），模型求解完成后，必须使用独立于优化训练场景的蒙特卡洛测试集（例如 $\Omega_{\text{test}} = 2,000$ 次独立抽样）输出以下四项核心校验指标：

1. **存量库存资金节约额与年化综合持有净收益**：
   $$\Delta \text{Cash} = \sum_{i \in V} c_i^{\text{DM}} \bigl(\text{AOH}_i^{\text{base}} - \text{AOH}_i^{\text{opt}}\bigr) \quad \text{（元）}, \qquad \Delta Z_{\text{yr}} = \sum_{i \in V} h_i \bigl(\text{AOH}_i^{\text{base}} - \text{AOH}_i^{\text{opt}}\bigr) \quad \text{（元/年）}$$
2. **`MTO` 成品准时交期承诺达成率（Service Reliability）**：
   $$R_k^{\text{MTO}} = \frac{1}{\Omega_{\text{test}}} \sum_{\omega=1}^{\Omega_{\text{test}}} \mathbb{I}\bigl(u_k^{(\omega)} \le \text{CTT}_k\bigr), \qquad \forall k \in V^{\text{MTO}}$$
3. **缓冲区“假解耦”发生率（False Decoupling Rate）**：
   统计在测试场景中，因未缓冲并行分支实际提前期反超名义关键路径，导致下游节点实际补货提前期 $d_j^{(\omega)}$ 超出设计值 $\hat{d}_j$ 的频率与超调幅度：
   $$\text{FDR}_j = \frac{1}{\Omega_{\text{test}}} \sum_{\omega=1}^{\Omega_{\text{test}}} \mathbb{I}\bigl(d_j^{(\omega)} > \hat{d}_j\bigr)$$
4. **投资边际曲线（帕累托前沿）**：
   通过扫描门槛参数 $\lambda$（或最大缓冲点数 $K_{\max}$），绘出“**缓冲节点数量 — 全链路直接材料库存资金 — `MTO` 交期达成率**”三维权衡曲线，辅助业务团队锁定最终落地的工程满意均衡点。
