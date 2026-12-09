本次审核已完成，结论为**有条件通过**：Spec 规划的全部架构、零依赖约束与 12 条自动化验收项均已落地并实测跑通，但经逐行代码审查与边界压力实测，发现了 **5 项实质性功能缺陷（P1）** 与 **5 项规范偏离/体验瑕疵（P2）**，建议先修复 P1 再正式投入使用。

---

### 一、验证范围与已通过项（实测结果）

- **测试与回归全过**：已在本机运行 `python tests/test_dictionary.py`（11 组用例全过）、`python tests/test_engine.py`（4 组既有计算引擎回归全过）、`python -m src.dict_cli audit-contract`（退出码 `0`）以及两套模板目录的 `audit-data`（均为 `ERROR=0`）。
- **字典完整性核查通过**：[schema/dictionary.json](file:///C:/AI/DDMRP/schema/dictionary.json) 登记了全部 28 个对象、310 个字段、39 个策略参数、14 个受控单位、20 个集中枚举和 10 条跨表规则；经全量脚本扫描，`0` 重复字段 ID、`0` 悬空外键、`0` 悬空血缘 ID，80 个输出账单列中有 71 个建有完整上游溯源链。
- **消费状态诚实无虚标**：核对源码确认 `03b_mission_launch_schedule.csv` 仅被加载过滤而未进入求解/仿真/报表逻辑，开发 Agent 将其与 `04b_leadtime_history_log.csv` 一并如实标为 `reference_only` / `reserved_unused`，符合 Spec 真实性要求。
- **零外部依赖与 OOXML 合法性通过**：[client_aerospace_template.xlsx](file:///C:/AI/DDMRP/output/client_aerospace_template.xlsx)（12 页、16 处下拉校验）与 [client_generic_template.xlsx](file:///C:/AI/DDMRP/output/client_generic_template.xlsx)（11 页、8 处下拉校验）全部 XML 解析合法、共享字符串 `0` 越界；[docs/data_dictionary.html](file:///C:/AI/DDMRP/docs/data_dictionary.html) 零 `http(s)` 外链；前端 `localStorage` 仅用于记住操作人姓名与模板筛选偏好，主数据均走本地后端原子落盘。

---

### 二、P1 缺陷清单（建议立即修复，共 5 项）

| 编号 | 缺陷摘要 | 源码位置 | 实测表现与业务影响 |
| :---: | :--- | :--- | :--- |
| **P1-1** | **把选填字段改为必填时，`nullable` 不联动，导致数据体检漏报空值** | [app.js](file:///C:/AI/DDMRP/src/dict_web/app.js#L545-L563)<br>[dict_models.py](file:///C:/AI/DDMRP/src/dict_models.py#L299-L300)<br>[dict_audit.py](file:///C:/AI/DDMRP/src/dict_audit.py#L253) | 实测对 `aero.01_items_master.is_single_source`（原 `required=False, nullable=True`）执行更新 `{"required": True}` 后，落盘结果为 `required=True, nullable=True`；而体检条件是 `if req and not nullable:`，导致改为必填后空单元格仍不报红灯。 |
| **P1-2** | **网页编辑表 7 策略参数会静默覆写并销毁 `detailed_explanation`** | [app.js](file:///C:/AI/DDMRP/src/dict_web/app.js#L683-L688) | 保存弹窗把短输入框 `pmMeaning` 同时提交给 `business_meaning` 和 `detailed_explanation`。即便只修改默认值，原本的详细口径与防坑说明也会被覆写清空。 |
| **P1-3** | **离线版 `docs/data_dictionary.html` 未渲染 39 项表 7 策略参数与 10 条跨表规则** | [dict_export.py](file:///C:/AI/DDMRP/src/dict_export.py#L646-L810) | 离线 HTML 虽将 `policy_params` 和 `cross_rules` 打包进了内嵌 JSON，但前端 JS 从未渲染它们。客户或管理层打开离线网页点进表 7 时，只能看到 4 个列名，完全看不到 `wacc_annual_rate`、`ltf_mode` 等全部全局策略定义。 |
| **P1-4** | **状态变更违背 `changelog.jsonl` 只追加约束，且非原子重写整份日志** | [dict_store.py](file:///C:/AI/DDMRP/src/dict_store.py#L307-L316) | `change_field_status` 先借 `update_field` 追加 `action="update"`，再读回整份 `changelog.jsonl` 改写最后一行并用非原子的 `write_text` 覆盖整文件。应改为由内部保存函数直接传入 `action="status_change"` 一次性追加写入。 |
| **P1-5** | **批量 CSV 导入两处漏洞：批内重复主键未拦截 + 坏数值触发 500 崩溃** | [dict_store.py](file:///C:/AI/DDMRP/src/dict_store.py#L511-L516)<br>[dict_store.py](file:///C:/AI/DDMRP/src/dict_store.py#L539-L580) | ① 实测同一 CSV 含两条相同新列 `dup_col` 时，`preview_import` 返回 `can_commit=True, create_count=2, error_count=0`，提交会写出重复主键；② 实测 CSV 传入 `min_value="not_a_num"`（或非法 `foreign_key` JSON）时，未捕获 `ValueError`，直接抛未处理异常（HTTP 500）而非返回预览行错误。 |

---

### 三、P2 偏离与体验瑕疵清单（建议一并修补，共 5 项）

1. **单行坏值中断同表其余行的“元 vs 万元”体检**：[dict_audit.py](file:///C:/AI/DDMRP/src/dict_audit.py#L447-L491) 将 `try/except` 放在成品循环外层，若表 3A 第 1 行售价为空或非数字，后续所有成品行的量纲自检都会被静默跳过；应把异常处理下沉到逐行循环内。
2. **两处变更记录语义偏离 Spec**：
   - [dict_store.py](file:///C:/AI/DDMRP/src/dict_store.py#L277) 在调整字段 `object_id` 时未按 Spec 记为 `action="move"`；
   - [dict_models.py](file:///C:/AI/DDMRP/src/dict_models.py#L93-L97) 对 `status` 任意流转（包括 `draft → in-review → active`）都返回 `impacts_code=True`，而 Spec 仅对进入/退出 `deprecated`、`superseded` 标为影响代码。
3. **前端导出与筛选能力小缺口**：
   - [dict_export.py](file:///C:/AI/DDMRP/src/dict_export.py#L822-L856) 已实现 `export_standard_json` 与 `export_fields_csv`，但未接入 `dict_server.py`、`dict_cli.py` 和网页菜单；
   - [index.html](file:///C:/AI/DDMRP/src/dict_web/index.html#L64-L69) 单位筛选下拉框只硬编码了 3 种单位而非从 `DICT.units` 动态生成；
   - [app.js](file:///C:/AI/DDMRP/src/dict_web/app.js#L312-L320) 点击血缘芯片 `jumpToField` 跳转时未重置搜索框/角色/单位/模板范围筛选，当前有筛选条件时会跳到空列表；编辑字段弹窗也缺少 `example_value` 与 `nullable` 控件。
4. **服务端口占用与路径校验健壮性**：[dict_server.py](file:///C:/AI/DDMRP/src/dict_server.py#L334) 在默认端口 `8765` 被占用时直接抛 `OSError`，未实现端口自动递增探测或清晰提示；[dict_server.py](file:///C:/AI/DDMRP/src/dict_server.py#L103) 静态文件越界检查应改用 `Path.is_relative_to()` 替代字符串前缀匹配。
5. **少量字段详细口径过于简略**：310 个字段中有 21 个字段（主要集中在 `03b_mission_launch_schedule` 与备注列）的 `detailed_explanation` 仅为 `"预留字段。"`、`"说明文字。"` 等 4–5 字占位句，可顺手补成带业务场景的完整说明。

---

### 四、可直接发回给开发 Agent 的返修清单

> 请按上述审核结论完成一轮收尾修补，并补齐对应单测后重新运行 `python tests/test_dictionary.py`、`python tests/test_engine.py` 并重新生成 `docs/data_dictionary.html`：
> 1. **修复 P1-1**：字段编辑弹窗增加 `nullable` 控件并在更新 `required` 且未显式传 `nullable` 时自动联动（`required=True` 时收敛 `nullable=False`）。
> 2. **修复 P1-2**：策略参数编辑弹窗独立展示并提交 `business_meaning` 与 `detailed_explanation`，严禁互相覆盖。
> 3. **修复 P1-3**：在 `dict_export.py` 的 `export_offline_html` 中补齐表 7 `policy_params` 展示区与字段详情中的关联 `cross_rules` 展示，并重新导出 `docs/data_dictionary.html`。
> 4. **修复 P1-4**：重构 `DictionaryStore.change_field_status`，通过内部参数一次追加写入 `action="status_change"`，彻底移除对 `changelog.jsonl` 的整文件回读覆盖。
> 5. **修复 P1-5**：在 `preview_import` 中校验同批次重复 `id` / `(object_id, field_name)`，并将 CSV 数值/JSON 解析异常捕获为行级 `errors`（禁止抛 HTTP 500）。
> 6. **顺手完成 P2-1 至 P2-4**：将 `RULE_UNIT_YUAN_VS_WAN_SANITY` 异常捕获移入逐行循环；修正 `action="move"` 与 `status` 的 `impacts_code` 判定；开放标准 JSON/CSV 快照导出与动态单位筛选；修复 `jumpToField` 重置筛选；服务启动支持端口被占时自动顺延并改用 `is_relative_to`。