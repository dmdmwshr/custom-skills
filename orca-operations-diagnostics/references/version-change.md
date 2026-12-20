# 版本与文档变化

## 本机 03-05，事项 83（原 70 已归并）

Windows 根 `D:/ws/03-env/03-05-codex-env-win`，已运行 WSL 用 `/mnt/d/ws/03-env/03-05-codex-env-win`。先读 `docs/orca-objects.md` 的对象表、19 页清单及取证方法。2026-12-20 只读核实 CLI 与运行端均 1.4.315，`agent-context --json` 442 项。索引实取 75 页，其中 56 相同、19 变化。历史 full 75 不代表新版整页已审。设置 303 → 308，新增 experimentalSlackQuestionCards、keepScreenOn、mobileEmulatorAndroidClipboardSync、nativeChatBackgroundCompaction、nativeChatProviders。数字随版本重查。

- 只复用自动化 `656de45c-d275-42fb-8e45-be26a31ccf77`，每日北京时间 08:52，事项 83 由原架构聊天 `178a084a-c786-4b36-aee9-b9606a940cc2` 主责。12 月 20 日主责按自动化最高 Sol 的新令，沿原 ID 和总调度 Bot 从固定聊天改为 Codex Sol medium 新回合，结果回原事项评论。已读原生 show、活动链接和提示词，runs 当时为空，实跑和送达另核。预检外层 180 秒、内部采集 120 秒。无变化跳过，有变化或采集失败只报告。旧心跳和它的看门已停，独立议题观察另查。不要恢复、另建、改绑或手动触发。
- 用 `automations show` 和 `runs --id` 对原记录 [分段核对](automations.md)。Windows 根下 `python -B -X utf8 scripts/orca_prechecks/orca_version_watch_precheck.py --pending` 查票，`--observe` 只读复核。版本与完整快照决定指纹，版本降级及同版再变也检查。相同变化待证 24 小时再查，缺证才换票补报。
- 只在有确认授权且对应独立回复完成后用 `--notified <票号> --receipt <运行 UUID>`。脚本回读原生自动化、目标、运行、预检输出和完整回复，拒绝旧票、错配、在途、共享或截断回复。定时只报告，禁止自行签收，满 24 小时由预检另行回查。送达不证明人已读，也不清审阅标记。

新回合第一行严格为 `ORCA83 run=<运行UUID> ticket=<ticket> snapshot=<facts.snapshot> version=<facts.installed>`，下一行写变化、影响、未验和下一步。仅按任务书在原事项评论一次，回读再用逐字相同的正文回复。缺完整票据只报原因与补查入口。预检核运行与执行聊天、原 Bot、原事项 uid 和活动链接、派发与回复之间的同源评论、配置强度和真实 usage 模型。用量未知、实际回复缺证均保留待核。实际推理强度不能从保存配置推出。旧固定聊天证据不能代替新回合。详见 03-05 `docs/orca-objects.md`。

## 升级、主动查新或评估原生替代

1. 在 Windows 项目根用 `python -B -X utf8 scripts/orca_version_watch.py` 依次附 `status`、`digest --from 1.4.310 --to 1.4.315`（按实际范围替换）、`docs status`、`settings status`、`upstream status`。摘要仅覆盖最近 30 个发布且会筛选，逐版查 [发布原文](https://github.com/stablyai/orca/releases)、相同标签源码、[索引](https://orca.dev/docs/llms.txt) 的 raw 页和本机帮助。新机制先查[官方来源](official-sources.md)。读不到、缺页、基线损坏或两次索引不同记未知，保留原基线和断点，不能据此删除页面。
2. 311 至 315 重点依次为聊天触限与换代理保留主聊天、跨机文件夹及重启投递、逐终端换号与模型专项额度、后台压缩计量与实际启动代理、Bot 本机分组与取消投递、SSH 预检期限和重连。按页核默认、配置、实际运行影响，回读 `agent-context` 和 `probe.py --full`，可用 `--compare` 比对旧快照。仅预演 `orca skills update --all --dry-run`。本次 orca-cli、orca-computer-use、orchestration 都为 keep。受管技能另核源提交、适用端、安装哈希和新进程发现，当前会话另验。
3. 交原事项报告实证、官方说明、未知和处理建议。只报告的任务到此结束。无更新、账号、计费、重启、外发或删除授权时不做相应动作。
4. **另有审阅写入授权时**，主责读完对应原文后用刚取得的完整 snapshot，逐页 `docs mark KEY full --reviewed SNAPSHOT --note 依据`，阅读程度按实选 full、part 或 skim。新增页先标记。全部变化核清后才 `docs accept-changed --reviewed SNAPSHOT --note 依据`。设置另分类 `settings accept`。完成版本复核并提交相关改动后才 `mark-reviewed <装机版本> --note 依据`。各入口共用基线事务锁，旧值冲突重新核对，遗留锁先查写者和半写现场。逐次审差异，复跑状态和只读预检，单独提交 `docs/orca-baseline.json` 的已审差异。
