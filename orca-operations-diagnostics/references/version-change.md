# 版本变更流程（读发布说明，复核基线）

为什么：Orca 几乎每天一个补丁版，发布说明里常直接写着与我们架构相关的变化（例：1.4.311 的“Codex 聊天到上限自动切换账号”“换 bot 的智能体保留 Home Chat”）。2026-12-16 复盘发现，之前没有任何机制读它。现在：基线文件 `docs/orca-baseline.json`（03-05 项目）记“上次复核过的版本”，心跳预检每 20 分钟只比对本机 `orca --version`（本地、不联网）；装机版本与基线不一致 → 发现 `ORCA_VERSION_CHANGED:<版本>` → 起会话按本流程复核。

## 触发

- 心跳预检出 `ORCA_VERSION_CHANGED:<版本>`；
- 主人说 Orca 升级了、更新了，或要看更新说明；
- 设计新的自建机制前问“官方有没有”（只做第 4、5 步）。

Orca 的更新行为是 Check（人确认安装）；本流程不自动更新 Orca，也不替主人点更新。版本降级同样走本流程。

## 步骤（一次做完，不要一步一停）

1. **确认事实**：`python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/orca_version_watch.py status`，写下装机版本、基线版本。
2. **读发布说明摘要**：`python3 -B …/orca_version_watch.py digest`（默认取基线之后到最新；可加 `--from X --to Y`）。输出每版的标题、“New in this release”要点，以及与账号、bot、自动化、编排、命令行、插件钩子、策略遥测、设置有关的条目（已去掉贡献者名字和链接）。需要原文时到 `https://github.com/stablyai/orca/releases/tag/v<版本>`。
3. **检查文档页与设置键有没有变**：`orca_version_watch.py docs status`（页面 `changed` / `new` / `removed`）和 `settings status`（设置键 `new` / `removed`）。有变化的页先读（raw 页，先 grep 关键词再读相关段），再 `docs mark` 或 `docs accept-changed`；新设置键逐个判断是否与协作有关，分类后 `settings accept`；`unreachable` 记未知，不当已读。再跑 `upstream status`：观察项（#61117 等）有动静按[官方来源](official-sources.md)“官方修复观察”处理。
4. **逐条判断影响**（只看相关条目，不全量重做）：
   - 新设置或新命令 → 增量更新 `docs/orca-capability-baseline.md` 的“控制途径矩阵”相应行；用 `scripts/probe.py --full` 在升级前后各存一份，`--compare` 看新增/移除的命令，并核 `orca agent-context --json` 命令数；
   - 行为变化影响现有机制（预检、心跳、自动化、派工回执、账号与额度、插件钩子）→ 在事项 68 记评论；会改变设计假设的，对应改 `collab-scenarios.md` 或相关技能；
   - 新错误码或新参数 → 更新本技能对应 references（如 `dispatch_inactive`）；
   - 官方出现了与我们自建机制等价的能力 → 记一条“可简化/退役候选”，**不自行删除**，交主人定；
   - 需要主人定的（账号、外发、计费、授权）→ 设 Needs you，写一句话和选项。
5. **官方有没有**：对每个新想法都核对 `references/official-sources.md` 里的页面，再下“官方有 / 无 / 未知”的结论。
6. **收尾**（顺序不能反）：提交本次改动的文件（只提交本次文件）→ `python3 -B …/orca_version_watch.py mark-reviewed <装机版本> --note '一句话'` → 提交 `docs/orca-baseline.json`（`docs mark`、`settings accept` 也写这个文件，一并提交）。复核没做完不要 mark-reviewed，否则发现会被提前消掉。
7. **报告**：结论先行；区分已核实（本机回读）、官方文档所述、推断、未验证；列出“要不要改我们的设计”的条目和需要主人定的单选。

## 反例与边界

- 摘要里没有的不等于没变：摘要按范围和关键词筛，遗漏时回到发布说明原文；官方文档站可能比软件慢（设置页没写嵌套深度）。
- 只读：流程不改 Orca 设置、不选择账号、不动凭据。联网只读官方公开接口，只带通用客户端名。
- 联网失败（`releases_unreachable`）：记未知，保持发现不消，下一轮再试；不要因读不到就 mark-reviewed。
- 基线文件损坏或缺失（`ORCA_BASELINE_UNREADABLE`）：从 git 取回上一版核对后恢复，不凭记忆重写版本号。
