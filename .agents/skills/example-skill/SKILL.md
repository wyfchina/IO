---
name: example-skill
description: >-
  标准技能目录与编写规范示例（以 DDMRP 缓冲参数核对为例）。
  当用户要求演示、参考或基于示例技能模板创建新的项目级技能时使用此技能。
---

# 示例技能（Example Skill）

本文件演示 Antigravity 标准技能（`SKILL.md`）的结构与写法。编写新技能时，请保留顶部的 YAML Frontmatter（`name` 和 `description`），其中 `name` 必须为小写字母加连字符，`description` 需清晰说明**技能用途**与**何时触发**。

## 执行步骤

1. **运行辅助脚本**
   - 执行 [hello.py](./scripts/hello.py) 检查工作区基础目录与示例输出是否正常。

2. **按需查阅参考资料**
   - 如需了解详细的业务参数口径与目录约定，请阅读 [guide.md](./references/guide.md)。

3. **结果校验**
   - 核对脚本输出与参数单位是否一致，并将最终产物统一写入 `output/` 目录。
