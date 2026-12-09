# 商业航天控制系统“双战略方案”供应链量化评估建模规范

> **文档定位**：本规范在通用基线模型 [strategic_inventory_positioning_model.md](./strategic_inventory_positioning_model.md) 与数据采集规范 [data_collection_template.md](./data_collection_template.md) 的基础上，针对**商业航天控制系统（星务计算机 OBC、星敏感器、动量轮/CMG、光纤陀螺、电源/推进驱动模块等）**的真实运行物理规律进行行业级扩展，构建一套客观中立的**混合模式供应链量化评估与解耦寻优模型（Hybrid Stochastic MILP + Queueing Simulation）**。  
> **核心决策问题**：为商业航天控制系统企业客观量化评估以下两条战略发展路线（细分为 **3 组平行沙盘情景**）：
> - **情景 A（偏商业星座脉动批产）**：聚焦高节拍标准化商业星座批产，验证规模效应、平台化红利与单一星座延期风险；
> - **情景 B1（批产 + 高可靠小批定制【混线并重】）**：两类业务共享常规仓库与 AIT 试验资源，用于精准测算**“混线复杂度税”**；
> - **情景 B2（批产 + 高可靠小批定制【双模隔离并重】）**：建立质量等级防火墙、底层冻结通用件池化、定制高层禁囤货、AIT 试验产能物理/外协隔离，评估双轨并重跑赢的临界条件与真实净 ROI。

---

## 1. 方法论边界与血统溯源（去教条声明）

遵循项目可追溯性规范（见 [GEMINI.md](../GEMINI.md) 第 3.2 节），本文档严格界定哪些机制源自 **DDI 官方 DDMRP 标准体系**，哪些属于**面向商业航天与高端装备的量化工程定制扩展**，杜绝“用单一方法论生搬硬套复杂行业”：

| 模型核心机制 | 血统来源 | 适用边界与工程说明 |
| :--- | :--- | :--- |
| **前瞻/混合型日均用量（`FDU`）与退市清库** | **官方 DDMRP 原生支持** | 对应 DDI 官方 *Forward-looking / Blended ADU* 与 *Ramp-down / DAF* 机制，**仅适用于已冻结、多波次消耗的批产通用层** |
| **防波堤解耦递推（$L = u + d$）与 CVaR 尾部风险** | **基线数学规划模型** | 见 [strategic_inventory_positioning_model.md](./strategic_inventory_positioning_model.md)，原生破解深 BOM 并行路径遮挡与“假解耦” |
| **三轨节点分流机制（流式 / 离散储备 / 零库存 ETO）** | **商业航天定制扩展** | 尊重行业共识：**高可靠定制单机与低频超长交期器件严禁套用连续 `ADU/FDU` 补货公式**，自动切入离散战略储备或项目制零库存 |
| **计划兑现率校准系数 $\gamma_k$ 与同箭相关性协方差** | **商业航天定制扩展** | 防止“发射计划画大饼”导致缓冲虚胖，并用协方差矩阵精准区分“跨星座真池化”与“同箭发射伪池化” |
| **年化综合持有费率（资金 + ECN 呆滞 + 复验）** | **商业航天定制扩展** | 统一存量资金与年度损益量纲，将技术改版呆滞风险与宇航器件超期复验成本显性货币化 |
| **特种库容 + 双通道保质期 + AIT 瓶颈排队/双峰返工** | **商业航天定制扩展** | 刻画氮气柜/千级洁净室、硬报废 vs 超期复验、热真空罐（TVAC）混线排队雪崩（Kingman 公式）与试验返工跳跃风险 |

---

## 2. 战略情景架构与全量三轨节点划分

### 2.1 三组平行评估情景定义（$s \in \{\text{A}, \text{B1}, \text{B2}\}$）

| 情景代号 | 业务范围（成品集合） | 物料与质量池策略 | AIT 瓶颈（Drum）配置 | 额外固定投入（年化） |
| :--- | :--- | :--- | :--- | :--- |
| **情景 A** | 仅商业星座批产成品 $V^{\text{FG,batch}}$ | COTS/筛选器件与标准平台模块高度池化 | 批产独享标准节拍热真空罐/振动台 | 基准值 $0$ |
| **情景 B1** | 批产 $V^{\text{FG,batch}}$ + 定制 $V^{\text{FG,custom}}$ | 严守质量等级防火墙（宇航级与 COTS 不混池）；机械/标准底板按实际通用率共享 | **混线共享同一批 AIT 试验设备**（定制慢车 + 高返工插队冲击批产排队） | 基准值 $0$（隐性代价体现在混线复杂度税） |
| **情景 B2** | 批产 $V^{\text{FG,batch}}$ + 定制 $V^{\text{FG,custom}}$ | 同 B1，且可做“平台通用率提升”灵敏度测试 | **绿道/蓝道硬隔离**：批产独享节拍罐，定制走独立新增或外协试验线 | 显性计入隔离设备年折旧/外协保底年费 $\Delta C_{\text{AIT}}^{\text{iso}}$ |

### 2.2 物料节点的“三轨分类规则”（预处理自动判定）

设全量集成 BOM 有向无环图为 $G = (V, E)$。为彻底杜绝“宇航级与工业级误混”，**质量等级不兼容的物料必须拥有独立节点编码 $i$**（仅当质量部门明确批准“同兼容组或高等级向下兼容”时，才允许共享节点）。优化前，按物理属性、技术冻结状态与需求形态将全量节点 $V$ 划分为 3 个互不相交的轨道：

1. **轨道 1 — 前瞻流量缓冲候选集 $V^{\text{flow}}$（`FLOW_FDU`）**：
   - 同时满足：① 物理可存储（`is_eligible_buffer = 1`）；② 技术状态已冻结（`design_freeze = FROZEN`）；③ 非定制 `ETO` 成品；④ 在前瞻视界 $H_i$ 内的聚合毛需求满足流式门槛（如 $Q_i^{\text{plan}}(H_i) \ge Q_{\min}^{\text{flow}}$ 且覆盖 $\ge 2$ 个发射波次）。
   - *典型物料*：商业星座 COTS 通用器件、标准连接器、已冻结通用星务基板/标准飞轮组件。
2. **轨道 2 — 离散整数战略储备候选集 $V^{\text{res}}$（`DISCRETE_RESERVE`）**：
   - 同时满足：① 物理可存储；② 技术已冻结；③ 非定制 `ETO` 成品；④ **不满足流式门槛（需求极低频/脉冲）**，但单层交期超长（如 $\ge 180$ 天）或属单源/出口管制战略件。
   - *典型物料*：宇航抗辐射 FPGA、进口精密陶瓷轴承、特种陀螺光纤环。
   - *处理机制*：弃用连续 `FDU` 红黄绿公式，改为按**离散整数可用储备量变量** $Q_i^{\text{res}} \in \mathbb{Z}_{\ge 0}$（联动覆盖尾部补货周期 $\hat{d}_i$ 与基准保护波次）决策是否建立战略储备池。
3. **轨道 3 — 严格零库存集 $V^{\text{eto}}$（`ZERO_STOCK_ETO`）**：
   - 满足任一条件：① 物理不可落地（`is_eligible_buffer = 0`）；② 技术未冻结（`design_freeze = PENDING_ECN`，防 ECN 改版报废）；③ 高可靠定制成品单机与非标专用定制件。
   - *处理机制*：强制 $x_i = 0$，绝不囤积实物库存，仅沿 BOM 传递实际穿透提前期。

记全部可设库候选集为 $V^{\text{elig}} = V^{\text{flow}} \cup V^{\text{res}}$，必设保护点集合为 $V^{\text{crit}} \subseteq V^{\text{elig}}$（含人工战略必保点 + 表 6 瓶颈产线采用 `PROTECT_DIRECT_INPUTS` 策略时自动沿 BOM 反查出的直接喂料可存子件）。

---

## 3. 前置数据计算与物理引擎（Pre-processing）

### 3.1 质量隔离 BOM 展开与有效毛单耗
- 对任意 BOM 父子边 $(i, j) \in E$（子件 $i \to$ 父件 $j$），有效毛单耗系数为：
  $$r_{ij} = \frac{q_{ij} \cdot (1 + \text{scrap}_{ij})}{y_{ij}^{\text{screen}}}$$
  其中 $q_{ij}$ 为净单耗，$\text{scrap}_{ij} \ge 0$ 为标准装配工艺损耗率，$y_{ij}^{\text{screen}} \in (0, 1]$ 为入厂二次筛选/老炼一次通过率。
  > **边界红线**：按采购批次入厂固定拆检破坏的 DPA 样本数（$n_i^{\text{DPA}}$ 件/批）属于**阶梯批次损耗**，严禁按比例混入 $r_{ij}$；其在模型中拆分为两部分独立核算：① 入库净可用批量须扣除 $n_i^{\text{DPA}}$（要求采购起订量 $\text{MOQ}_i > n_i^{\text{DPA}}$）；② 年度批次抽检实物损耗与检测费（$F_i^{\text{DPA}} + n_i^{\text{DPA}} c_i^{\text{DM}}$）计入第 3.3 / 4.2 节的年化批次检验成本增量项 $\Delta C_i^{\text{DPA,yr}} x_i$。
- 按逆拓扑序计算物料 $i$ 对质量兼容成品 $k$ 的总展开系数 $\phi_{ik}$（基础单位/套）：
  $$\phi_{kk} = 1, \qquad \phi_{ik} = \sum_{j \in \mathcal{S}(i)} r_{ij} \phi_{jk}$$

### 3.2 聚合前瞻日均用量（`FDU`）与真假风险池化
全系统统一以**自然日（Calendar Day）**为时间单位。对每个最终成品 $k \in V^{\text{FG}}$，取前瞻滚动视界 $H_k$ 个自然日（需满足视界覆盖红线 $H_k \ge \max(\text{DLT}_k,\; T_k^{\text{wave}})$，且超出版本停产日 $T_k^{\text{eol}}$ 的计划量截断为 $0$），记视界内滚动交付/发射计划总量为 $Q_k^{\text{plan}}(H_k)$：

1. **成品有效前瞻日均需求 $\text{FDU}_k^{\text{FG}}$（支持 3 种可配置校准模式）**：
   - 模式 1（纯前瞻基准）：$\text{FDU}_k^{\text{raw}} = \dfrac{Q_k^{\text{plan}}(H_k)}{H_k}$
   - 模式 2（**计划兑现率校准，商业航天主力推荐**）：$\text{FDU}_k^{\text{FG}} = \gamma_k \cdot \text{FDU}_k^{\text{raw}}$（$\gamma_k$ 为历史计划兑现校准系数，防“发射计划画大饼”导致缓冲虚胖）
   - 模式 3（混合闭环，对应 DDI 官方 Blended ADU）：$\text{FDU}_k^{\text{FG}} = (1 - \theta)\text{ADU}_k^{\text{past}} + \theta \text{FDU}_k^{\text{raw}}$
2. **物料级聚合 `FDU`、因子协方差半正定保护与相关性风险池化**：
   $$\text{FDU}_i = \sum_{k \in V^{\text{FG}}_{\text{compat}}(i)} \phi_{ik} \cdot \text{FDU}_k^{\text{FG}}$$
   为防止 200–300 个成品规模下人工两两填报相关性矩阵出现非半正定（Non-PSD）导致开方异常，优先采用基于“同发火箭 / 同客户星座 / 同试验批次”因子 $f \in \mathcal{F}_{\text{dem}}$ 的因子协方差结构 $\Sigma_{kk'}^{\text{FDU}} = \sum_{f \in \mathcal{F}_{\text{dem}}} \beta_{kf}\beta_{k'f} + \mathbb{I}(k=k')\sigma_{k,\text{idio}}^2$；若直接读取表 3C 的手工相关系数矩阵 $\hat{\rho}_{kk'}$，预处理必须先对 $\widehat{\Sigma}_{kk'} = \hat{\rho}_{kk'} \sigma_k^{\text{FDU}} \sigma_{k'}^{\text{FDU}}$ 执行最近半正定特征值截断投影 $\Sigma^{\text{FDU}} \leftarrow U \max(\Lambda, 0) U^\top$，再计算：
   $$\sigma_i^{\text{FDU}} = \sqrt{\sum_{k \in V^{\text{FG}}_{\text{compat}}(i)} \sum_{k' \in V^{\text{FG}}_{\text{compat}}(i)} \phi_{ik} \phi_{ik'} \Sigma_{kk'}^{\text{FDU}}}, \qquad \text{CV}_i^{\text{FDU}} = \frac{\sigma_i^{\text{FDU}}}{\text{FDU}_i}$$
   - **真假池化机理**：若成品 $k, k'$ 绑在同一发火箭或同一客户星座上（同停同开），相关性接近 $1$，几乎不产生池化折扣；若跨不同商业星座，相关性较低，$\text{CV}_i^{\text{FDU}}$ 显著下降并映射为更低的 DDMRP 变异性系数 $v_i$（`VF`）。
   > **非正态声明与脉冲防坑红线**：
   > 1. **不假设正态分布**：上述方差与协方差叠加公式对任意有限方差分布（偏态、负二项、脉冲、经验分布）均严格成立；且 $\text{CV}_i^{\text{FDU}}$ 仅用于映射 DDMRP 变异性分档系数 $v_i$，绝不乘以正态分位数 $z$（如 $1.65\sigma$）直接核定库存；提前期与排队风险侧同样完全采用非正态抽样与无分布依赖的 CVaR 尾部均值。
   > 2. **严禁按原始日脉冲序列计算 $\sigma_k^{\text{FDU}}$，并补齐单波次领料峰值下界**：商业星座常按月/季“一箭多星”集中发运（日流水呈 `0, 0, ..., 18, 0`）。$\sigma_k^{\text{FDU}}$ **必须按主发射波次周期（或月度/补货周期 `DLT`）的滚动计划兑现误差**折算至日均口径统计；同时预计算节点 $i$ 的单波次最大同步齐套领料量 $q_i^{\text{wave}}$（套/基础单位），在第 4.3(4) 节中防止 $\hat{d}_i < T_i^{\text{wave}}$ 时缓冲区被单次波次领料直接击穿。

### 3.3 统一财务量纲：直接材料现金、驻留折算复验费与年化持有成本
1. **单位直接材料变动现金 $c_i^{\text{DM}}$（元/基础单位）**：
   - 底层外购件 $i \in V^{\text{RAW}}$：$c_i^{\text{DM}} = p_i + c_i^{\text{screen,var}}$（直接采购单价 + 单位变动筛选测试费）；
   - 自制半成品/成品 $j \notin V^{\text{RAW}}$：$c_j^{\text{DM}} = c_j^{\text{ext}} + \sum_{i \in \mathcal{P}(j)} r_{ij} c_i^{\text{DM}}$（仅含本层直接变动外协现金支出，严格剔除固定折旧与固定人工分摊）。
2. **基础年化持有费率 $h_i^{\text{base}}$ 与驻留超限复验费率 $c_i^{\text{retest,yr}}$（元 / 基础单位·年）**：
   - **基础年化持有费率**（适用于全部在库库存 $\text{AOH}_i$）：
     $$h_i^{\text{base}} = c_i^{\text{DM}} \cdot \bigl(r_{\text{WACC}} + r_i^{\text{obs}}\bigr)$$
     其中 $r_{\text{WACC}}$ 为企业加权资金成本率（如 `8%/年`），$r_i^{\text{obs}}$ 为技术状态改版与呆滞贬值风险率（如冻结通用 COTS 取 `2%`、标准宇航器件取 `4%`、中高层定制组件取 `25%–50%`）。
   - **按 `FIFO` 驻留周期触发的年化复验费率**：
     单件超期年化复验均摊费定义为 $c_i^{\text{retest,yr}} = \text{单次复验费} / (T_i^{\text{retest}}/365)$（非复验件为 `0`）。在先进先出（`FIFO`）周转下，若缓冲库存周转天数短于安全免复验周期 $\kappa_{\text{safe}} T_i^{\text{retest}}$（$\kappa_{\text{safe}} \in (0, 1]$，默认取 `0.85` 留出需求波动裕度），实物在到期前已正常消耗出库，不会产生复验支出；因此 $c_i^{\text{retest,yr}}$ **仅对超出安全周转阈值的慢周转库存部分** $e_i^{\text{retest}} = \bigl[\text{AOH}_i - \kappa_{\text{safe}} \text{FDU}_i T_i^{\text{retest}} x_i\bigr]^+$ 计提（详见第 4.2 与 4.3(4) 节）。
3. **年化批次 `DPA` 抽检增量成本 $\Delta C_i^{\text{DPA,yr}}$（元/年）**：
   对存在固定批次拆检（$n_i^{\text{DPA}} > 0$）的候选节点 $i \in V^{\text{elig}}$，设单批检测与破坏样本成本为 $C_i^{\text{lot,DPA}} = F_i^{\text{DPA}} + n_i^{\text{DPA}} c_i^{\text{DM}}$，按设库模式下的基准净补货批量 $\bar{Q}_{i,1}^{\text{net}}$ 与不设库按波次采购净批量 $\bar{Q}_{i,0}^{\text{net}}$ 预计算年度批检成本差额 $\Delta C_i^{\text{DPA,yr}} = 365 \cdot \text{FDU}_i C_i^{\text{lot,DPA}} \bigl(1/\bar{Q}_{i,1}^{\text{net}} - 1/\bar{Q}_{i,0}^{\text{net}}\bigr)$（对离散储备首建批次亦可按计划视界年化折算）。

### 3.4 平行宇宙情景生成引擎：双峰返工跳跃 + Kingman 混线排队物理模型
为刻画情景 A、B1、B2 之间最本质的供应链动力学差异，在生成 $\Omega$ 个联合随机场景 $\omega \in \mathcal{W}$（概率权重 $\pi_\omega$）时，对每类节点的单层提前期 $t_i^{(\omega)}(s)$ 采用以下物理分解：

1. **外购长周期器件（含整批 DPA/筛选拒收跳跃与同供应商联动）**：
   $$t_i^{(\omega)} = t_i^{\text{admin},(\omega)} + t_i^{\text{sup},(\omega)} + t_i^{\text{screen},(\omega)} + \mathbb{I}_i^{\text{rej},(\omega)} \cdot \Delta t_i^{\text{rej},(\omega)}$$
   - 同一 `supplier_or_line_group` 内的物料通过共享随机冲击因子（或高斯 Copula）保持延迟正相关；
   - $\mathbb{I}_i^{\text{rej},(\omega)} \sim \text{Bernoulli}(p_i^{\text{rej}})$ 表示整批筛选/DPA 拒收事件，一旦触发，交期阶梯跳跃增加 $\Delta t_i^{\text{rej},(\omega)}$ 天（双峰长尾）。

2. **自制与 AIT 瓶颈工序（含试验失败返工跳跃 + `G/G^b/c` 凑批与多台并行排队模型）**：
   对经过瓶颈设备 $r \in \mathcal{R}$（如热真空罐 TVAC、振动台、光学暗室）且归属业务类型 $m(i) \in \{B, C\}$（批产 $B$ / 定制 $C$）的自制节点 $i \in V_r^{\text{proc}}$：
   $$t_i^{(\omega)}(s) = t_i^{\text{proc},(\omega)} + W_{r,m(i)}^{\text{batch},(\omega)}(s) + W_{q,r}^{\text{chamber},(\omega)}(s) + \mathbb{I}_i^{\text{rework},(\omega)} \cdot \Delta t_i^{\text{rework},(\omega)}$$
   - **一次通过率与返工跳跃**：$\mathbb{I}_i^{\text{rework},(\omega)} \sim \text{Bernoulli}(1 - \text{FPY}_i)$。一旦试验失败，触发故障归零、拆机返修与重新排罐复测（如批产 $\text{FPY} \approx 95\%$，高可靠定制首件 $\text{FPY} \approx 70\%$，返工跳跃 $+20\sim 35$ 天）。
   - **拆分“单罐拼批凑批等待”与“多台并行排队拥堵”（`G/G^b/c` 近似引擎）**：
     严格区分设备并行台数 $c_r(s)$ 与单次开罐有效拼批容量 $\bar{b}_{r,m} = \theta_{r,m} b_{r,m}$（$\theta_{r,m} \in (0, 1]$ 为平均满罐率系数，定制独占单罐时 $\bar{b}_{r,C} = 1$）。记计入返工重入后的单件到达率为 $\tilde{\lambda}_{r,m}(s) = \lambda_{r,m}(s) / \text{FPY}_{r,m}$（台/天），折算为**开罐炉次到达率** $\Lambda_{r,m}(s) = \tilde{\lambda}_{r,m}(s) / \bar{b}_{r,m}$（炉/天），总炉次到达率 $\Lambda_r(s) = \Lambda_{r,B}(s) + \Lambda_{r,C}(s)$，炉次占比 $\tilde{w}_m = \Lambda_{r,m}(s) / \Lambda_r(s)$，则单台设备实际时间负荷率为：
     $$\rho_r(s) = \frac{\Lambda_{r,B}(s)\bar{S}_{r,B} + \Lambda_{r,C}(s)\bar{S}_{r,C}}{c_r(s)}$$
     1. **凑批等待时间均值**（批产件等待同型号凑满开罐阈值的时间，定制独占罐为 $0$）：
        $$\mathbb{E}\bigl[W_{r,m}^{\text{batch}}(s)\bigr] = \frac{\bar{b}_{r,m} - 1}{2 \tilde{\lambda}_{r,m}(s)}$$
     2. **多台罐门口排队等待均值**（采用 Sakasegawa `G/G/c` 多服务台扩展公式，当 $c_r(s)=1$ 时精确退化为标准单台 Kingman 公式）：
        $$\bar{S}_r(s) = \tilde{w}_B \bar{S}_{r,B} + \tilde{w}_C \bar{S}_{r,C}, \qquad \text{Var}(S_r(s)) = \tilde{w}_B(\sigma_B^2 + \bar{S}_{r,B}^2) + \tilde{w}_C(\sigma_C^2 + \bar{S}_{r,C}^2) - \bar{S}_r(s)^2$$
        $$\mathbb{E}\bigl[W_{q,r}^{\text{chamber}}(s)\bigr] = \psi_r^{\text{preempt}}(s) \cdot \left(\frac{\rho_r(s)^{\sqrt{2(c_r(s)+1)} - 1}}{c_r(s)\bigl(1 - \rho_r(s)\bigr)}\right) \cdot \left(\frac{c_{a,r}^2(s) + c_{s,r}^2(s)}{2}\right) \cdot \bar{S}_r(s)$$
        其中 $c_{s,r}^2(s) = \text{Var}(S_r(s)) / \bar{S}_r(s)^2$，$\psi_r^{\text{preempt}}(s) \ge 1$ 为定制返工高优先级插队修正系数。随后分别以两项期望值为均值按 Gamma/对数正态分布抽取场景级等待时长（后续可通过第 5 节的 365 天 `DES` 反向迭代校准替换）。
     > **物理校验红线**：若混线导致 $\rho_r(\text{B1}) \ge 0.96$（系统进入排队发散区），预处理引擎直接触发**产能过载报警**，并在报告中标记“B1 混线方案物理不可行，必须扩容或转 B2 隔离”。

3. **紧致 Big-$M$ 预计算**：
   在每个场景 $\omega$ 下按拓扑序计算无缓冲累计提前期上界 $M_i^{(\omega)} = t_i^{(\omega)} + \max_{p \in \mathcal{P}(i)} M_p^{(\omega)}$，及跨场景最大值 $\overline{M}_i = \max_{\omega} M_i^{(\omega)}$。

---

## 4. 完整混合整数线性规划模型（Hybrid SMILP）

针对选定的战略情景 $s \in \{\text{A}, \text{B1}, \text{B2}\}$，求解如下纯线性/凸风险混合整数规划问题：

### 4.1 决策变量汇总

| 变量符号 | 域与单位 | 物理含义 |
| :--- | :--- | :--- |
| $x_i$ | $\{0, 1\}$ | 节点 $i \in V$ 是否建立解耦库存缓冲（`1`=设库，`0`=不设库） |
| $u_i^{(\omega)}, d_i^{(\omega)}$ | $\ge 0$（天） | 场景 $\omega$ 下节点 $i$ 向下游透传的未保护提前期 / 自身缓冲需扛的补货提前期 |
| $\hat{d}_i, w_i$ | $\ge 0$（天） | 节点 $i$ 的置信度设计解耦提前期（Design `DLT`）及 `LTF` 折算有效提前期 |
| $\text{RZ}_i, \text{GZ}_i$ | $\ge 0$（基础单位） | 流量轨道节点（$V^{\text{flow}}$）的红区与净可用绿区缓冲量（高值整套模块可设整数变量） |
| $Q_i^{\text{res}}$ | $\mathbb{Z}_{\ge 0}$（基础单位） | 离散储备轨道节点（$V^{\text{res}}$）的整数可用战略储备量（随 $\hat{d}_i$ 动态联动） |
| $\text{AOH}_i, \text{PEAK\_OH}_i$ | $\ge 0$（基础单位） | 节点 $i$ 的稳态平均在手库存与库容/效期核算峰值在手库存 |
| $e_i^{\text{retest}}$ | $\ge 0$（基础单位） | 可复验节点（$V^{\text{retest}}$）超出 `FIFO` 安全免复验周转期的慢周转库存量 |
| $\zeta_i^{\text{buf}}, \eta_i^{(\omega)}$ | $\mathbb{R},\; \ge 0$（天） | 候选缓冲节点（$V^{\text{elig}}$）设计 `DLT` 的 CVaR 尾部均值辅助变量 |
| $\zeta_k^{\text{mto}}, \xi_k^{(\omega)}, s_k^{\text{late}}$ | $\mathbb{R},\; \ge 0,\; \ge 0$（天） | 成品发射窗口/`CTT` 达标 CVaR 辅助变量与超期诊断缺口 |
| $s_z^{\text{cap}}$ | $\ge 0$（库容单位） | 特种库区 $z \in \mathcal{Z}$ 的超容诊断/外租扩建缺口 |
| $s_i^{\text{sl}}$ | $\ge 0$（基础单位） | 必保节点与保质期冲突时的超龄诊断缺口（正常最优解应为 `0`） |
| $s_r^{\text{drum}}$ | $\ge 0$（天） | 瓶颈设备 $r$ 采用时间封顶策略时的喂料超期诊断缺口 |

### 4.2 目标函数（最小化全口径年化总经济成本，元/年）

$$\min\; Z(s) = \underbrace{\sum_{i \in V^{\text{elig}}} \Bigl(h_i^{\text{base}} \cdot \text{AOH}_i + c_i^{\text{retest,yr}} \cdot e_i^{\text{retest}} + \Delta C_i^{\text{DPA,yr}} x_i\Bigr)}_{\text{年化资金+ECN呆滞+驻留超限复验+批次DPA增量成本}} + \underbrace{\sum_{i \in V^{\text{elig}}} \lambda_i^{\text{yr}} x_i}_{\text{年化缓冲点运维门槛费}} + \underbrace{\sum_{z \in \mathcal{Z}} \kappa_z^{\text{yr}} s_z^{\text{cap}}}_{\text{特种库区超容外租/扩建年费}} + \underbrace{\sum_{k \in V^{\text{MTO/ETO}}} \rho_k^{\text{late}} s_k^{\text{late}}}_{\text{发射窗口/CTT违约诊断惩罚}} + \underbrace{\sum_{i \in V^{\text{elig}}} \rho_i^{\text{sl}} s_i^{\text{sl}} + \sum_{r \in \mathcal{R}^{\text{cap}}} \rho_r^{\text{drum}} s_r^{\text{drum}}}_{\text{保质期与瓶颈喂料冲突诊断项}} + \varepsilon \sum_{i \in V} \sum_{\omega \in \mathcal{W}} \pi_\omega u_i^{(\omega)}$$

> **说明**：情景 B2 的固定隔离设备投资年折旧/外协保底费 $\Delta C_{\text{AIT}}^{\text{iso}}$ 在优化内部为常数，直接叠加至第 6 节的跨情景总账对比中。

### 4.3 约束体系（6 大核心约束模块）

#### （1）三轨战略边界与必保约束
$$x_i = 0, \quad \forall i \in V^{\text{eto}} \qquad\text{（未冻结ECN / 不可落地 / 定制ETO成品强制零库存）}$$
$$x_i = 1, \quad \forall i \in V^{\text{crit}} \cup V^{\text{MTS}} \qquad\text{（瓶颈硬喂料必保点、战略单源必保点与MTS成品）}$$
$$\sum_{i \in V^{\text{elig}}} x_i \le K_{\max} \qquad\text{（可选：全厂最大缓冲点运维总数预算）}$$

#### （2）场景化防波堤解耦与 BOM 路径递推约束（$\forall \omega \in \mathcal{W}$）
$$u_i^{(\omega)} + d_i^{(\omega)} \ge t_i^{(\omega)}(s), \qquad \forall i \in V$$
$$u_j^{(\omega)} + d_j^{(\omega)} \ge t_j^{(\omega)}(s) + u_i^{(\omega)}, \qquad \forall (i, j) \in E$$
$$u_i^{(\omega)} \le M_i^{(\omega)}(1 - x_i), \qquad d_i^{(\omega)} \le M_i^{(\omega)} x_i, \qquad \forall i \in V$$

#### （3）CVaR 尾部风险聚合：设计 `DLT`、发射窗口（`CTT`）与瓶颈喂料时间封顶
- **缓冲设计 `DLT`（针对全部可设库候选节点 $i \in V^{\text{elig}} = V^{\text{flow}} \cup V^{\text{res}}$，按目标置信水平 $\alpha_i$ 取最差 $1-\alpha_i$ 尾部均值）**：
  $$\hat{d}_i \ge \zeta_i^{\text{buf}} + \frac{1}{1 - \alpha_i} \sum_{\omega \in \mathcal{W}} \pi_\omega \eta_i^{(\omega)}, \qquad \eta_i^{(\omega)} \ge d_i^{(\omega)} - \zeta_i^{\text{buf}}, \qquad \eta_i^{(\omega)} \ge 0, \qquad \hat{d}_i \le \overline{M}_i x_i$$
- **发射窗口 / `CTT` 承诺达标约束（针对 $k \in V^{\text{MTO/ETO}}$，支持批产 $\alpha_k = 0.90$、高可靠定制 $\alpha_k = 0.95$ 分级设定）**：
  $$\zeta_k^{\text{mto}} + \frac{1}{1 - \alpha_k} \sum_{\omega \in \mathcal{W}} \pi_\omega \xi_k^{(\omega)} \le \text{CTT}_k + s_k^{\text{late}}, \qquad \xi_k^{(\omega)} \ge u_k^{(\omega)} - \zeta_k^{\text{mto}}, \qquad \xi_k^{(\omega)} \ge 0$$
- **瓶颈投料时间封顶约束（当表 6 某瓶颈 $r \in \mathcal{R}^{\text{cap}}$ 采用 `CAP_FEEDING_LT` 策略时，对所有直接喂料子件 $i \in \mathcal{F}(r)$）**：
  $$\zeta_{r,i}^{\text{feed}} + \frac{1}{1 - \alpha_r} \sum_{\omega \in \mathcal{W}} \pi_\omega \psi_{r,i}^{(\omega)} \le \text{LT}_r^{\text{feed,max}} + s_r^{\text{drum}}, \qquad \psi_{r,i}^{(\omega)} \ge u_i^{(\omega)} - \zeta_{r,i}^{\text{feed}}, \qquad \psi_{r,i}^{(\omega)} \ge 0$$

#### （4）双轨差异化缓冲尺寸、单波次防击穿与驻留复验约束
- **轨道 1（前瞻流量缓冲节点 $i \in V^{\text{flow}}$）**：
  $$w_i = \ell_i \hat{d}_i \quad \text{（固定分档模式，或切换基线文档 4.5.4 之 SOS2 分段折线）}$$
  $$\text{RZ}_i \ge \text{FDU}_i \cdot (1 + v_i) \cdot w_i$$
  $$\text{GZ}_i \ge \max\bigl\{(\text{MOQ}_i - n_i^{\text{DPA}})^+,\; \text{FDU}_i \cdot \text{OC}_i\bigr\} \cdot x_i, \qquad \text{GZ}_i \ge \text{FDU}_i \cdot w_i \quad \text{（每次实际下单毛批量为 }\text{GZ}_i + n_i^{\text{DPA}}x_i\text{）}$$
  $$\text{RZ}_i + \text{FDU}_i \hat{d}_i + \text{GZ}_i \ge q_i^{\text{wave}} \cdot x_i \quad \text{（当 }\hat{d}_i < T_i^{\text{wave}}\text{ 时防止单波次集中齐套领料击穿缓冲）}$$
  $$\text{AOH}_i = \text{RZ}_i + 0.5 \cdot \text{GZ}_i, \qquad \text{PEAK\_OH}_i = \text{RZ}_i + \text{GZ}_i$$
- **轨道 2（离散整数战略储备节点 $i \in V^{\text{res}}$）**：
  整数可用储备变量 $Q_i^{\text{res}} \in \mathbb{Z}_{\ge 0}$ 同时受人工/起订量保底与内生尾部补货周期 $\hat{d}_i$ 联动约束（每次触发补货的实际采购毛批量为 $Q_i^{\text{res}} + n_i^{\text{DPA}} x_i$）：
  $$Q_i^{\text{res}} \ge \max\bigl\{(\text{MOQ}_i - n_i^{\text{DPA}})^+,\; N_i^{\text{wave\_protect}} \cdot q_i^{\text{wave}}\bigr\} \cdot x_i$$
  $$Q_i^{\text{res}} \ge \frac{q_i^{\text{wave}}}{T_i^{\text{wave}}} \cdot \hat{d}_i, \qquad Q_i^{\text{res}} \le \overline{Q}_i^{\text{res}} x_i$$
  $$\text{AOH}_i = Q_i^{\text{res}}, \qquad \text{PEAK\_OH}_i = Q_i^{\text{res}}, \qquad \text{RZ}_i = Q_i^{\text{res}}, \qquad \text{GZ}_i = 0$$
- **轨道 3（零库存节点 $i \in V^{\text{eto}}$）**：$\text{AOH}_i = \text{PEAK\_OH}_i = \text{RZ}_i = \text{GZ}_i = 0$。
- **驻留超限复验计提约束（针对所有可设库节点 $i \in V^{\text{elig}}$）**：
  $$e_i^{\text{retest}} \ge \text{AOH}_i - \kappa_{\text{safe}} \cdot \text{FDU}_i \cdot T_i^{\text{retest}} \cdot x_i, \qquad e_i^{\text{retest}} \ge 0$$
  *(快周转流量件满足 $\text{AOH}_i \le \kappa_{\text{safe}} \text{FDU}_i T_i^{\text{retest}}$ 时 $e_i^{\text{retest}} = 0$，不误计复验费；极低频离散储备件因 $\text{FDU}_i$ 极小，慢周转余量自动计提年化复验费。)*

#### （5）特种库区峰值库容约束（氮气柜 / 千级洁净室 / 防磁库 / 线边 WIP）
$$\sum_{i \in V_z} a_i^{\text{cap}} \cdot \text{PEAK\_OH}_i \le \text{Cap}_z^{\text{total}} \cdot \text{util}_z^{\max} + s_z^{\text{cap}}, \qquad \forall z \in \mathcal{Z}$$
*(若某库区配置 `sizing_basis = TOG`，则左侧 $\text{PEAK\_OH}_i$ 替换为 $\text{RZ}_i + \text{FDU}_i \hat{d}_i + \text{GZ}_i$。)*

#### （6）双通道保质期与装星出厂年限约束
- **硬报废物料（$i \in V^{\text{flow}} \cap V^{\text{scrap}}$，如特种宇航胶、电芯、推进剂）**：
  设可用最大库龄 $T_i^{\text{usable}} = (\text{SL}_i - \text{SL}_i^{\min}) \cdot \beta_i^{\text{FIFO}}$，约束峰值覆盖量不超龄：
  $$\text{PEAK\_OH}_i \le \text{FDU}_i \cdot T_i^{\text{usable}} \cdot x_i + s_i^{\text{sl}}$$
- **超期可复验延寿物料（$i \in V^{\text{retest}}$，如宇航级电子器件）**：
  不受短复验周期一刀切限制（复验费已计入 $h_i$），仅卡死**装星最大出厂年限（Date Code 上限 $T_i^{\text{dc,max}}$）**：
  $$\text{PEAK\_OH}_i \le \text{FDU}_i \cdot T_i^{\text{dc,max}} \cdot x_i + s_i^{\text{sl}} \quad (\forall i \in V^{\text{flow}} \cap V^{\text{retest}})$$
  *(离散储备件 $i \in V^{\text{res}}$ 在预处理阶段即核验 $Q_i^{\text{res}}$ 预计周转期是否超出硬报废或 Date Code 上限，超限则标红阻断或报警。)*

---

## 5. 两阶段求解加速与“`SMILP ↔ DES`”反向校准双闭环架构

针对 200–300 成品 / 几千料号 / 商业航天长尾双峰场景的求解效率与产能耦合精度要求，采用带外层反向校准的三段式工程流水线：

1. **阶段一：主问题筛选 + 内层场景切平面迭代（Scenario Cutting-Plane）**
   - 在外层第 $t$ 轮迭代（初始 $t=0$ 时采用第 3.4 节 `G/G^b/c` 解析排队估计生成场景排队时长 $W_{q,r,m}^{(\omega),(0)}$），先用 $\Omega_1 = 30 \sim 50$ 个代表性分层抽样场景由 Gurobi / HiGHS 快速求出候选解耦方案 $x^{(t)}$；
   - 固定 $x^{(t)}$，在 $\Omega_2 = 1,000$ 个蒙特卡洛场景上执行毫秒级前向 DAG 扫描，抓取触发“假解耦”或“发射窗口违约”的 Top-$K$ 最恶劣场景加入主问题重算，内层迭代 2–4 轮得到本轮均衡解 $(x^{(t)}, \text{TOR}^{(t)}, \text{TOG}^{(t)})$。
2. **阶段二：365 天 AIT 离散事件仿真（`DES`）与外层阻尼反向校准闭环**
   - 将本轮方案 $(x^{(t)}, \text{TOR}^{(t)}, \text{TOG}^{(t)})$ 输入逐日推进的 365 天 AIT 瓶颈队列仿真器（显式模拟上游缓冲解耦后的真实到达波动率 $c_{a,r}^2(x^{(t)})$、热真空罐拼罐凑批超时规则、连续多日不可中断锁定、定制故障返工高优插队），提取设备 $r$ 的实测等待时间分布与 90% 分位数 $Q_{0.90,r}^{\text{DES},(t)}$；
   - **收敛判据与阻尼回写**：若所有瓶颈设备均满足 $\bigl|Q_{0.90,r}^{\text{DES},(t)} - Q_{0.90,r}^{\text{model},(t)}\bigr| \le \delta_{\text{tol}}$（如绝对偏差 $\le 1.5$ 天或相对偏差 $\le 10\%$），或达到最大外层迭代上限 $T_{\text{outer}} = 3$，则锁定最终方案；否则按阻尼系数 $\beta_{\text{damp}} \in [0.5, 0.7]$ 用 `DES` 经验排队分位抽样更新场景等待时长：
     $$W_{q,r,m}^{(\omega),(t+1)} = (1 - \beta_{\text{damp}}) W_{q,r,m}^{(\omega),(t)} + \beta_{\text{damp}} \widehat{W}_{q,r,m}^{\text{DES},(\omega),(t)}$$
     并返回阶段一重解 `SMILP`，消除解析排队近似偏差与缓冲改动带来的到达率波动耦合误差。
3. **阶段三：独立样本外蒙特卡洛盲测（$\Omega_{\text{test}} = 2,000$ 场景）**
   - 在外层闭环收敛后，使用完全未参与优化与校准的独立测试场景集（结合收敛后的 `DES` 排队分布），统计真实资金占用、批产准时齐套率、定制星发射窗口达标率、假解耦率（`FDR`）、各特种库区峰值满仓率与效期裕度。

---

## 6. 高管决策成绩单与双黑天鹅压力测试体系

为确保不同营收体量的**情景 A（偏批产）**与**情景 B1/B2（批产+定制并重）**能够“苹果比苹果”公平决策，模型最终必须并排输出以下 **5 张高管决策账单**：

| 成绩单 | 核心输出指标 | 支撑的战略决策结论 |
| :--- | :--- | :--- |
| **表 1：效率归一化财务账** | 库存营运资金总额（万元）、**每亿元营收占用库存现金（万元/亿）**、库存周转天数（DIO）、年化全口径供应链成本（资金+呆滞+复验+库容+隔离设备折旧）占营收比 | 剔除营收体量差异，公平比较各方案的资本与供应链效率 |
| **表 2：混线复杂度税拆解账** | `情景 B1 − 情景 B2` 的库存年化持有差额 + 违约惩罚差额 + 批产排队时长增幅 + 假解耦率增幅，与隔离新增固定年费 $\Delta C_{\text{AIT}}^{\text{iso}}$ 直接对比 | 精准回答：**共享热真空罐/振动台到底白交了多少“复杂度税”？值不值得花钱买新设备做物理隔离？** |
| **表 3：定制业务增量真实 ROI** | $\text{定制净贡献} = \text{定制账面毛利增量} - \text{定制引发的全口径供应链增量总成本}$ | 戳穿“表面高毛利、算完呆滞与混线税反亏”的假象，或算出双轨盈利的临界毛利率 |
| **表 4：交付与物理红线诊断** | 批产脉动准时齐套率、定制发射窗口达标率、不可行 SKU 缺口清单（$s_k^{\text{late}} > 0$）、特种库区满仓率（氮气柜/洁净室）与保质期告警清单 | 提前暴露必须靠工艺提速、压降 MOQ 或扩建库容才能解决的物理死结 |
| **表 5：双黑天鹅极端压测账** | **压测 1（专测情景 A 命门）**：主力星座推迟发射 6 个月后的现金滞压量与呆滞损失；<br>**压测 2（专测情景 B 命门）**：宇航抗辐射芯片交期翻倍至 18 个月 + 定制星热真空连续 2 次返工时的批产准时率崩塌幅度 | 量化两套路线在行业极端黑天鹅下的现金流抗压与交付韧性边界 |

---

## 7. 即将进入的 Python 模块化工程蓝图

本规范的每一节均与后续代码模块一一映射，确保 100% 可复现、可测试（支持 **Gurobi 12 / CPLEX 22 / SciPy HiGHS** 自动择优或切换）：

```text
src/
├── schema.py            # 表1-表7数据加载与强类型校验（含质量防火墙、循环BOM、单位红线校验）
├── preprocess.py        # 三轨自动分流、BOM展开、FDU(3模式)与协方差风险池化、直接材料与年化持有费率
├── queue_scenarios.py   # Kingman混线排队引擎 + 同源相关性/双峰返工联合情景生成器
├── milp_solver.py       # Hybrid SMILP 核心建模器（Gurobi / HiGHS双后端）+ 两阶段切平面迭代加速
├── validator_des.py     # 2,000场景独立样本外盲测 + 365天AIT热真空罐微型离散事件排队校验
├── strategy_eval.py     # 情景 A / B1 / B2 编排器、5张高管决策账单、双黑天鹅压测与帕累托图表导出
└── demo_aerospace.py    # 商业航天控制系统（星务机/星敏/动量轮）高仿真沙盘数据生成器与一键运行入口
```
