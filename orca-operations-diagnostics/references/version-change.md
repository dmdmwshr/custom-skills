# 版本与文档变化

## 本机 03-05，事项 83（原 70 已归并）

Windows 根 `D:/ws/03-env/03-05-codex-env-win`，已运行 WSL 用 `/mnt/d/ws/03-env/03-05-codex-env-win`。先读 `docs/orca-capability-baseline.md` 第十四节（最近一次复核：2026-12-25，1.4.322，`agent-context` 455 项，文档 75 页，设置 319 键）和 `docs/orca-objects.md` 的对象表及取证方法。历史阅读程度不代表新版整页已审，数字随版本重查。

- 只复用自动化 `656de45c-d275-42fb-8e45-be26a31ccf77`，每日北京时间 08:52，事项 83 由原架构聊天 `178a084a-c786-4b36-aee9-b9606a940cc2` 主责。2026-12-25 只读回读：实际执行端是 Claude `sonnet` medium、每次新回合、结果回聊天。预检的回执核对仍按 Codex `gpt-6.2-sol` 写死，现有回执无法核过，修复前按“送达待核”处理（见基线第十四节）。预检外层 180 秒、内部采集 120 秒。无变化跳过，有变化或采集失败只报告。旧心跳和它的看门已停，独立议题观察另查。不要恢复、另建、改绑或手动触发。
- 用 `automations show` 和 `runs --id` 对原记录 [分段核对](automations.md)。Windows 根下 `python -B -X utf8 scripts/orca_prechecks/orca_version_watch_precheck.py --pending` 查票，`--observe` 只读复核。版本与完整快照决定指纹，版本降级及同版再变也检查。相同变化待证 24 小时再查，缺证才换票补报。
- 只在有确认授权且对应独立回复完成后用 `--notified <票号> --receipt <运行 UUID>`。脚本回读原生自动化、目标、运行、预检输出和完整回复，拒绝旧票、错配、在途、共享或截断回复。定时只报告，禁止自行签收，满 24 小时由预检另行回查。送达不证明人已读，也不清审阅标记。

新回合第一行严格为 `ORCA83 run=<运行UUID> ticket=<ticket> snapshot=<facts.snapshot> version=<facts.installed>`，下一行写变化、影响、未验和下一步。仅按任务书在原事项评论一次，回读再用逐字相同的正文回复。缺完整票据只报原因与补查入口。预检核运行与执行聊天、原 Bot、原事项 uid 和活动链接、派发与回复之间的同源评论、配置强度和真实 usage 模型。用量未知、实际回复缺证均保留待核。实际推理强度不能从保存配置推出。旧固定聊天证据不能代替新回合。详见 03-05 `docs/orca-objects.md`。

## 升级、主动查新或评估原生替代

1. 在 Windows 项目根用 `python -B -X utf8 scripts/orca_version_watch.py` 依次附 `status`、`digest --from <已审版本> --to <装机版本>`、`docs status`、`settings status`、`upstream status`。摘要仅覆盖最近 30 个发布且会筛选，逐版查 [发布原文](https://github.com/stablyai/orca/releases)、相同标签源码、[索引](https://orca.dev/docs/llms.txt) 的原文页和本机帮助。新机制先查[官方来源](official-sources.md)。读不到、缺页、基线损坏或两次索引不同记未知，保留原基线和断点，不能据此删除页面。
2. 对比两个版本的四样原文：命令清单（源码 `src/shared` 的命令定义或 `agent-context` 快照）、随版指南（`skills get` 及 `--reference`）、官方文档源文件（`docs/site` 按标签做差异）、会话库结构定义（只看新增还是改删）；再按页核默认、配置、实际运行影响，回读 `agent-context` 和 `probe.py --full`，可用 `--compare` 比对旧快照。仅预演 `orca skills update --all --dry-run`。薄壳两端分查：Windows 用 `orca`，WSL 在 WSL 内用 `~/.orca/cli/bin/orca-ide`；1.4.322 两端均为 keep（官方：桌面版只自动更新本机未改过的薄壳，不管 WSL、SSH 和配对主机）。受管技能另核源提交、适用端、安装哈希和新进程发现，当前会话另验。
3. 交原事项报告实证、官方说明、未知和处理建议。只报告的任务到此结束。无更新、账号、计费、重启、外发或删除授权时不做相应动作。
4. **另有审阅写入授权时**，主责读完对应原文后用刚取得的完整 snapshot，逐页 `docs mark KEY full --reviewed SNAPSHOT --note 依据`，阅读程度按实选 full、part 或 skim。新增页先标记。全部变化核清后才 `docs accept-changed --reviewed SNAPSHOT --note 依据`。设置另分类 `settings accept`。完成版本复核并提交相关改动后才 `mark-reviewed <装机版本> --note 依据`。各入口共用基线事务锁，旧值冲突重新核对，遗留锁先查写者和半写现场。逐次审差异，复跑状态和只读预检，单独提交 `docs/orca-baseline.json` 的已审差异。
