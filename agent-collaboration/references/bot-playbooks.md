# Orca 机器人分阶段办理手册

阶段细则以各项目 `AGENTS.md` 和对应 Skill 为准，本文只规定怎么分层和怎么办理。各业务场景的主责、主用 Skill、验收核对和需避开的定时时段见本机 `D:/ws/03-env/03-05-codex-env-win/docs/orca-bot-playbooks.md`。

## 分层

机器人按业务责任划分。浏览器、表格、飞书、云文档等通用能力是共用 Skill，不单独建机器人。

每条业务细节只写一处，机器人说明、定时任务提示词和阶段定义只写职责与引用。

| 细节类型 | 写在哪里 |
|---|---|
| 授权边界、跨业务规则 | 全局 `AGENTS.md` |
| 资料根、保护对象、本业务的人工决定 | 项目 `AGENTS.md` |
| 字段、步骤、模板 | 业务 Skill |
| 能用代码判定的规则（计数、校验值、状态列、排除编号） | 脚本 |
| 进度、断点、已报告过的疑点 | `PROJECT_HANDOFF.md` 或业务台账 |

## 办理方式（从上往下选，够用即止）

1. 脚本能判定且没有变化：不启动模型。
2. 常规事项由主责 Bot 在原 Item 直接完成，仅在能力缺口时交具体步骤。
3. 有业务写入、对外成果或较高风险：一个代理实施，另一个只读代理验收，报 通过、失败、未覆盖、未知。
4. 步骤多、能独立并行，或中断后需要从某一步续办：才建任务图（`orchestration run-create`、`task-create --deps`）。

开工前写清主人原话、对象、授权边界和验收标准。只要求查看时全程只读。同一批对象只有一个写入者。

定时任务运行时段内，不对同一批对象另起写入。接手 Codex 固定会话正在办的事项，先由主人明确交代。

免费模型（OpenCode 免费入口、CodeBuddy 默认免费模型等）可按任务需要用于消防业务和资料归档场景（主人 2026-12-18：资料读取不设限，不因“敏感”回避或换入口）；它的限制是额度、能力和必须显式写模型，不是资料类型。对第三方外发、真实交易、写生产环境、不可恢复删除仍按专项授权。

## 额度台账

仅对已纳入原额度值守的任务按原约定登记，完成或取消后销账。新协作状态统一归 Orca 原生事项和任务。`status` 查看额度：

```text
python D:/ws/03-env/03-05-codex-env-win/scripts/orca_quota_watch.py register --title "<事项>" --to bot:<主责> --family claude --project "<项目目录>" --note "<断点>"
python D:/ws/03-env/03-05-codex-env-win/scripts/orca_quota_watch.py done --id <编号>
python D:/ws/03-env/03-05-codex-env-win/scripts/orca_quota_watch.py status
```

用 GPT 模型执行的写 `--family gpt`。标题和断点不写个人信息、案卷内容或凭据。
