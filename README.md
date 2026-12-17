# custom-skills

Personal Codex skills maintained by dmdmwshr for Linux/WSL and Windows.

This repository is the source of truth for self-built skills. Windows installation is managed through CC Switch; this WSL host uses the native publisher in `scripts/`. Official and third-party skills remain with their own installed managers.

## Included skills

分类以 platforms.json 为准（“WSL 受管”指 managed_wsl_order，其余为 Windows 专用，由 CC Switch 安装）。

- **跨主机/协作入口（WSL 受管）**：agent-collaboration（多代理协作、Orca 派工与机器人办理）、windows-from-wsl、claude-session-ops、native-gui-control、windows-mcp-on-demand（native-gui-control 的活动底层之一）、linux-computer-control、playwright-browser-control（浏览器默认是官方 ego-browser；本项为显式指定的备用入口）
- **Codex 管理（跨平台，WSL 受管）**：codex-project-task-handoff、codex-project-manager、codex-archive-retrospective、codex-local-state-diagnostics、personal-memory-on-demand、markitdown-local、feishu-operations
- **业务运维（WSL 受管）**：research-data-ops（macro-strategy + 已退役 OKXnew 只读参考）、server-traffic-sync
- **路由前门（Windows）**：cloud-docs（金山 / WPS 365 / 飞书）、notion-workflows、cloudflare-platform、github-flow、security-review。其后端 Skill 的 CC 条目按设计保持“未启用”，只作文件读取，不是废弃
- **视频**：video-intake（唯一核心）；video-download、bilinote-video-note 为兼容桩，仍被机器人路径和提示引用
- **文档与资料（Windows）**：wps-office（内置 CLI 28 命令与编辑需求评估；Windows 原生运行/会员权益分层验收）、drawio-local（官方 draw.io Desktop CLI）、docling-local、mineru-local、zerox-local、obsidian-notes、summarize-link-note、wechat-mp-tools、wx-cli、pyweixin-rpa、xfrhtx-cli
- **本机环境（Windows）**：cc-switch、flclash-proxy-toggle、browser-tamer、localvault-credentials、serena-local、windows-task-scheduler、wsl-backup-audit、wsl-system-lifecycle、comfyui-on-demand、comfyui-production-manager、applio-rvc-manager、meifu-resumable-download
- **消防业务（Windows）**：xf-expert-review、xf-information-file-manager、xf-product-news-html（产品信息网投稿正文排版）、xf-product-case-registry（来源采集、字段校验、本地核验归档统一入口）、xf-product-standards、xf-report-filler（飞书结构化统计快照）

- **Orca bot 自带技能（试点）**：`bot-skills/<bot 短名>/<技能名>/`，发布到对应 bot 家目录的 `skills/`，不走 Codex/CC Switch；说明与命令见 `bot-skills/README.md`，发布器 `scripts/publish_bot_skills.py`。当前只有总调度（dispatch）4 项。

## Windows management notes

- The source of truth is this WSL repository (`/srv/workspaces/02-software/02-25-custom-skills`). The older Windows checkout at `C:\Users\12070\.cc-switch\skills\自建skills` is not a development tree (it carries unrelated uncommitted differences and the Slack agent's legacy compat path); Windows releases use a clean release checkout with the CC Switch sync script.
- Installed copies under `C:\Users\12070\.cc-switch\skills\<skill-name>` are cc-switch sync output. Do not edit those copies directly.
- Add or update self-built skills in this repository first, then commit and push to `dmdmwshr/custom-skills`.
- After pushing, sync or refresh through cc-switch so the installed root is regenerated from the repository source.
- Each self-built skill should carry `x-custom-skill: true` and `x-source-repo: dmdmwshr/custom-skills` metadata in `SKILL.md`.
- Do not restore or run the old `skill-updater` workflow.

## WSL 原生发布

WSL 源仓按本机公共路径配置定位，与 Windows 工作树分离。技能修改默认在同一任务完成源文件验证、精确提交及推送，再用 `python3 scripts/publish_wsl_skills.py` 预演、`--apply` 安装、`--verify` 回读，并运行 `python3 scripts/verify_wsl_skills.py` 验证新进程发现；`--skill <name>` 可重复指定以限定本次对象。受管名单以 platforms.json 为准；安装目录为当前用户活动 CODEX_HOME 下的 skills，版本与哈希记录归本机 host-baseline/skill-releases。Windows 的 CC Switch 管理方式保持其本机职责，WSL 不依赖其数据库、进程或安装副本。

## 双系统适配

维护规则见仓库根 `AGENTS.md`。通用流程共用入口，平台路径、工具及发布方式按目标主机分支；Windows 专用技能与业务依赖技能不自动安装到 WSL。源仓兼容性审查、安装发现和实际业务验收分别记录。两侧使用独立工作树，不共享 Codex 活动状态。

正式安装门禁：源仓 main 清洁、上游 origin/main、HEAD 等于实时远端提交、发布文件全部被跟踪、安装副本匹配既有记录。用户明确限制提交或安装时保留已完成阶段，不绕过门禁。每次更新任务负责闭环，不创建额外定时同步。

## 平台发现与按需加载

platforms.json 是受管平台清单；scripts/skill_platforms.py 提供只读执行主机预检。原生发布器拒绝 Windows 专用技能，不自动安装源仓全部技能。受管范围以清单的 managed_wsl_order 为准，包含独立的 feishu-operations、windows-from-wsl 与 claude-session-ops；后两项在 WSL 执行，分别依赖 Windows 宿主机通道和 Claude 桌面会话工具。声明支持不代表业务实机验收。公共路径读取 /etc/codex-dev/paths.json（若目标机存在）或实际环境；不会从 Linux 共享用户认证到 Windows。

### 按 AI 平台声明（platforms.json schema_version 2）

`execution_platforms` 说的是技能在哪个**系统**运行；新增的可选字段 `ai_platforms` 说的是哪个 **AI 客户端**（`codex`、`claude`、`opencode`、`codebuddy`）应装它。两者不是两套声明：`ai_platforms` 只描述分发，不写时由现有字段推出，已有条目零迁移。

- 缺省推导（顶层 `ai_platform_defaults` 用文字写明，读取方是 `scripts/host_platform.py` 的 `ai_platforms_for(entry)`）：`codex` = `execution_platforms` 含 windows（现存唯一在用的 Codex 在 Windows，WSL 不再装 Codex）；`claude` = `managed_wsl` 为真；`opencode` = 与 `codex` 缺省相同（它借用 Windows Codex 目录，由 opencode 配置的 `skills.paths` 保证，对账工具会核对）；`codebuddy` = 缺省假，暂不是分发目标。
- 只在与推导不一致时写显式列表，且列表就是完整答案、不是追加；例如 `playwright-browser-control` 写 `["codex"]`，对应 `sync-claude-skills.sh` 不把它链接给 Claude（该脚本的 EXCLUDE 暂未改为读本清单）。显式值写错（非列表、未知平台、重复）会被拒绝。受管发布范围仍只由 `managed_wsl_order` 决定，不受 `ai_platforms` 影响。
- `ai_platform_known_exceptions` 记录已知例外（目录键、技能名、`extra`/`missing`/`differs`、理由）；对账时照列但不算漂移。当前是 Windows Codex 里多装的 `linux-computer-control`、`research-data-ops`。
- **延期发布**（`kind: "deferred"`）：主人已决定某本在某个目录里暂不更新时，在 `ai_platform_known_exceptions` 里写一条 `{"target": 目录键, "skill": 手册名, "kind": "deferred", "reason": 为什么延期、谁定的, "release_when": 解除条件}`。`release_when` 写成事件（例如“12 月通报做完后，经主人同意，随 xf- 开头的消防类手册一并发布到 Windows”），**不写到期日**。它只容许“内容与源仓不一致”；缺装、多装、没有 SKILL.md 照常算漂移，只对写明的那个目录生效。对账每次都在“延期发布”一节列出全部登记及其 reason、release_when（`--json` 的 `deferred` 数组带 `state`：`active` 仍落后、`expired` 已与源仓一致、`unchecked` 本次没能比对、`not_installed`、`broken_install`、`not_expected`）。看到 `expired`（“这条延期登记已过期，可以删除”）或发布完成后，人工删掉那条登记；工具不自动删。登记缺 `reason`/`release_when`、kind 写错、目标目录键不存在、手册未声明，都按声明损坏处理，退出码 2。当前登记：Windows Codex 的 `xfrhtx-cli`、`xf-report-filler`（12 月通报期间消防业务手册不动）。
- 只读列表：`python3 -B scripts/skill_platforms.py --ai-platform claude` 列出该平台应装的手册（并分出缺省推导与显式声明）。
- 只读对账：`python3 -B scripts/reconcile_ai_platforms.py [--json] [--ai-platform 名] [--strict]`。对每个 AI 平台的每个安装目录报：声明应装没装、装了没声明（只算 frontmatter 带 `metadata.x-custom-skill` 的自建项，非自建单列）、内容不一致（整目录树 sha256，以源仓工作树为准）、悬空链接、已知例外。源仓对应技能有未提交改动时，差异记为“待提交发布”，不算漂移（`--strict` 才算）。退出码 0 无真实漂移，1 有漂移（含应有目录不存在），2 无法对账（声明文件损坏、读不到源仓）。WSL 经 `/mnt/c` 读 Windows 目录；Windows 本机运行时读不到 WSL 目录会跳过，源仓不可达时加 `--no-content` 只核对在场与悬空、不比对内容；`--windows-home`、`--wsl-home`、`--manifest`、`--source` 可显式指定位置。工具不写任何目录，也不发布、不安装。
