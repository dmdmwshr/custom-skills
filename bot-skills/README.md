# bot-skills：Orca bot 自带技能（源仓）

Orca 的 bot 可以在自己的家目录 `skills/<名>/SKILL.md` 放技能，代理启动时自己读；Orca 把 `.claude/skills`、`.agents/skills` 链接到这个目录。
源头只在本仓库维护（本目录），已安装副本不直接改；发布用 `scripts/publish_bot_skills.py`。

## 目录
- `targets.json`：bot 短名 → 家目录 skills 路径（WSL 与 Windows 各一）。
- `<短名>/<技能名>/SKILL.md`（可带 `references/`）。frontmatter 保留 `name`、`description` 和 `metadata.x-custom-skill: true`、`metadata.x-source-repo: dmdmwshr/custom-skills`、`metadata.x-bot-skill: <短名>`、`metadata.x-version`。

## 发布
```
python3 scripts/publish_bot_skills.py --bot dispatch            # 预演：列出 new/same/changed/blocked
python3 scripts/publish_bot_skills.py --bot dispatch --apply    # 安装（门禁：main、本路径已提交且已推送、HEAD 等于远端）
python3 scripts/publish_bot_skills.py --bot dispatch --verify   # 回读：目录一致、发布记录一致、Orca 链接指向
```
- 门禁只看本 bot 路径是否干净、已跟踪，HEAD 必须等于远端 main；仓库里别的无关改动不影响。
- 目标里已有的同名技能如果被改过或不是本脚本装的，拒绝覆盖（保留现状）；目标里别的技能目录一律不动，不删除。
- 发布记录在 `${CODEX_WORK_ROOT}/host-baseline/skill-releases/bot-<短名>-<技能>.json`，旧版本复制到本次发布目录可回滚。

## 现有
- `dispatch`（总调度）：dispatch-brief、verify-and-rework、quota-handoff、owner-report-style（2026-12-16 试点）。
