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
- **受管发布库的应装集合取 `managed_wsl_order`，不取 claude 标志**：发布库是发布器的产物，装的是全部受管手册；`~/.claude/skills` 才按 claude 标志决定哪些链接给 Claude Code。所以 `playwright-browser-control`（claude 标志为假）在发布库里是正常在场，不算多装。`managed_wsl_order` 里写了 `skills` 中没有的名字，按声明损坏处理（退出码 2）。
- `ai_platform_known_exceptions` 记录已知例外（目录键、技能名、`extra`/`missing`/`differs`、理由）；对账时照列但不算漂移。当前是 Windows Codex 里多装的 `linux-computer-control`、`research-data-ops`。条目只允许 `target`、`skill`、`kind`、`reason`（延期另有 `release_when`、`installed_tree_sha256`）；出现 `expires`、`deadline`、`due`、`until` 一类到期日键或任何未知键，同一（目录, 手册, kind）重复登记，都按声明损坏处理（退出码 2）。

#### 对账的比对口径

- **应装版本 = 源仓 HEAD 已提交的、被 git 跟踪的文件**，不是工作树里的任何东西（通过 `git ls-tree` + `git cat-file --batch` 在内存读取，不落盘）。已装目录整树哈希等于 HEAD 版本 → 一致；不等于 → **真实漂移，不论源仓脏不脏**（源仓该手册同时有未提交改动时，详情里补一句提示，不改判定）。被 `.gitignore` 忽略的文件（如 `.venv`）、未跟踪文件不在 HEAD 里，不参与比对。
- **声明文件也按 HEAD 读**：默认读源仓 HEAD 里已提交的 `platforms.json`，不读工作树文件，所以没提交的声明改动（例如临时加一条已知例外）不能替漂移开脱。工作树版本与 HEAD 不同时，首屏和 JSON（`source.manifest_dirty: true`）写明“platforms.json 有未提交改动，本次按已提交版本核对”，`--strict` 才算漂移；工作树文件被删也算有未提交改动。HEAD 里没有 `platforms.json`（从未提交）→ 退回读工作树文件并按基线回退处理（原因 `manifest_untracked`）。显式 `--manifest <路径>` 照原样读该文件，JSON 里 `manifest.source` 是 `explicit`，`manifest_dirty` 为空，不算部分核对。JSON 的 `manifest.source` 取值：`head`、`worktree`、`explicit`。
- **哪些地方按 HEAD、哪些按工作树**：手册内容、声明文件按 HEAD；工作树只用于三件带标注的事——①“有未提交改动”的提示名单（`git status`，只是信息；`git status` 失败时写“无法确定源仓工作树是否有未提交改动”，不当作“干净”，也不影响退出码）；②区分“新手册”与“源仓里根本没有这个目录”；③git 不可用时的回退（见下）。
- “待提交发布”是信息行（`--strict` 才算漂移）：①已装 == HEAD，但源仓工作树该手册有未提交改动（此时它仍计入“一致”）；②**新手册**（`new_skill_uncommitted`）：必须同时满足 `git ls-tree -r HEAD -- <名>` 没有任何输出、`git log -1 HEAD -- <名>` 也没有输出（该路径在 HEAD 历史里从未出现过）、且目录在工作树里存在，才不要求已装；信息行写出已装目录哈希前 16 位（没装则写“未装”）。其余“HEAD 呈空”的情形**不是**新手册，按 HEAD 侧内容正常比对，已装有内容就判漂移（退出码 1），详情写明原因：HEAD 里该手册是符号链接或子模块、曾提交过但已被移出跟踪（`git rm --cached`）、只剩被排除的缓存文件；已装也不存在则照常报缺装。
- **基线回退不冒充“一致”**：git 不在 `PATH`（`git_not_found`）、git 超过 120 秒（`git_timeout`）、git 报错含属主不符或 `safe.directory` 被拒（`git_error`）、源仓不是 git 仓库（`not_a_repository`）、源仓不是所在仓库的顶层目录（`not_repo_toplevel`，用 `git rev-parse --show-toplevel` 的真实路径核对）、还没有任何提交（`unborn_head`）、声明文件从未提交（`manifest_untracked`）——任何一种使手册或声明改读工作树时，JSON 的 `coverage` 为 `partial`，`partial_reasons` 与 `unverified` 都加 `baseline_worktree:<原因>`，首屏加粗写“本次基线不是源仓已提交版本”。**有真实漂移仍是退出码 1；没有漂移时是退出码 2（无法证明一致），不是 0。**
- **git 环境净化**：对账起的每个 git 子进程，环境里先删掉所有名字以 `GIT_` 开头的变量（`GIT_DIR`、`GIT_WORK_TREE`、`GIT_INDEX_FILE`、`GIT_OBJECT_DIRECTORY`、`GIT_NAMESPACE`、`GIT_COMMON_DIR` 等都会把 git 指到别的仓库），只设 `GIT_OPTIONAL_LOCKS=0` 与 `GIT_TERMINAL_PROMPT=0`；这样从 git 钩子或带 `GIT_DIR` 的工具里启动也读不到别的仓库。
- 工具只读：每次 git 调用都带 `--no-optional-locks` 并设 `GIT_OPTIONAL_LOCKS=0`，不会创建、也不会碰 `.git/index.lock`；别的会话正持有锁时照常工作。
- **整树哈希排除什么**：目录 `__pycache__`、`.pytest_cache`、`.git`，文件后缀 `.pyc`、`.pyo`——常量在 `scripts/host_platform.py`，发布器与对账工具共用，所以与发布器一致。`node_modules`、`.ruff_cache`、`.mypy_cache` 等**不排除**，已装目录里多出这些会报不一致。跟随符号链接；成环、**文件数与目录数合计**超过上限（10 万）或深度超过 40 层、读不到的文件、特殊文件（管道等）算“无法完整读取”，按漂移处理，且读不到的文件在两侧都读不到也不算相同。目录也计入预算，所以“只有目录、没有文件”的菱形链接结构（每层两个链接指向下一层）同样会很快结束并报漂移，不会挂住。哈希公式：对排序后的 `相对路径<TAB>文件sha256` 各行用换行连接再取 sha256。
- 已知局限（不处理，只记录）：①自建出处标记识别偏窄——已装的旧拷贝若 SKILL.md 没有 `metadata.x-custom-skill: true`，会被归入“非自建”，不触发多装；②哈希不看文件权限位，也不看空目录；③仓里有 `.gitattributes` 做换行转换（例如 `* text eol=crlf`）时，HEAD 里存的字节与已装副本字节不同，会一直判不一致；④树内符号链接在 HEAD 里存的是“链接目标文本”，已装侧是跟随链接后的内容，会判不一致（发布器本就禁止树内链接，实际不会出现）；⑤git 子进程的输出没有大小上限，只有 120 秒的时间上限；⑥手册目录**内部**含子模块（HEAD 里 `名/子目录` 是 160000 commit）时这一项被静默忽略：已装里没有该目录不报漂移，已装里有同样的检出内容反而判不一致（发布器不会这样发布，实际风险很小）；⑦`refs/replace`（`git replace`）会改变 `ls-tree`/`cat-file` 读到的内容，工具没有屏蔽（可选加固：每次 git 调用加 `--no-replace-objects`；真实源仓当前没有替换引用）；⑧git 超时按手册累加：某个子命令一直卡住时每本手册各等满一次 120 秒（每周核对用的命令行工具有自己的超时，会先截断）；⑨`--strict` 下，工作树的 `platforms.json` 只是换行符不同（例如 CRLF）也会判“有未提交改动”；⑩`--no-content` 不调用 git，声明读工作树里的文件（`manifest.source` 为 `worktree`，本来就是部分核对）。以上⑥–⑩来自第二次独立窄复核（建议项，没有必须修），不处理，只记录。

#### 延期发布

主人已决定某本在某个目录里暂不更新时，在 `ai_platform_known_exceptions` 里写一条 `{"target": 目录键, "skill": 手册名, "kind": "deferred", "reason": 为什么延期、谁定的, "release_when": 解除条件, "installed_tree_sha256": 登记时已装目录的完整树哈希}`。

- `release_when` 写成事件（例如“12 月通报做完后，经主人同意，随 xf- 开头的消防类手册一并发布到 Windows”），**不设到期日**，不按日期追问；带到期日键的登记会被拒绝。
- 哈希钉住：取当前已装哈希的办法是跑一次对账看“延期发布”一节（前 16 位）或 `--json` 里 `deferred[].current_tree_sha256`（完整值）。规则：已装哈希 == 登记的哈希 → 延期生效、不算漂移；已装哈希 == HEAD 版本 → “这条延期登记已过期，可以删除”（不算漂移）；**两者都不等 → 真实漂移**（“延期登记之后已装目录又变了”）。缺这个字段、格式不是 64 位小写十六进制，按声明损坏处理。
- 只容许“内容与源仓不一致”这一种：缺装、多装、没有 SKILL.md 照常算漂移；只对写明的那个目录和手册生效。
- 对账每次都在“延期发布”一节列出全部登记、原因、解除条件和三个哈希；`--ai-platform` 过滤时仍列出全部登记并注明“已按平台过滤显示”。`--json` 的 `deferred[].state`：`active` 仍是钉住的落后版本、`expired` 已与 HEAD 一致、`changed_since_pin`、`unchecked`、`not_installed`、`broken_install`、`not_expected`、`filtered_out`。
- 发布完成或看到 `expired` 后，**人工删掉那条登记**；工具不自动删。当前登记：Windows Codex 的 `xfrhtx-cli`、`xf-report-filler`（12 月通报期间消防业务手册不动）。

#### 命令与退出码

- 只读列表：`python3 -B scripts/skill_platforms.py --ai-platform claude` 列出该平台应装的手册（并分出缺省推导与显式声明）。
- 只读对账：`python3 -I -B scripts/reconcile_ai_platforms.py [--json] [--ai-platform 名] [--strict] [--no-content]`；`--windows-home`、`--wsl-home`、`--manifest`、`--source` 可显式指定位置。对每个 AI 平台的每个安装目录报：声明应装没装、装了没声明（只算 frontmatter 带 `metadata.x-custom-skill` 的自建项，非自建单列）、内容不一致、悬空链接、延期发布、已知例外。工具不写任何目录，也不发布、不安装。
- **退出码**（工具实现为 `1 if 有漂移 else (2 if 无法核实 else 0)`）：

| 退出码 | 含义 |
|---|---|
| `0` | 没有真实漂移，且整张核对都有依据（基线是源仓已提交版本） |
| `1` | 有真实漂移：缺装、多装、内容不一致、声明项的悬空或无法读取、应有目录不存在或读不了、OpenCode 前提不成立、**声明自检不过**（例如 claude 写在没有 `managed_wsl` 的条目上）、`--strict` 下的待提交发布与未提交的 `platforms.json`。同时有漂移和未核实时报 1 |
| `2` | 无法给出可信结论：`platforms.json` 损坏或**登记格式写错**（含延期登记缺字段、kind 写错、到期日键、未知键）；读不到源仓；OpenCode 的前提读不到配置而“未核实”且没有别的漂移；**基线不是已提交版本**（`baseline_worktree:*`）且没有别的漂移；程序内部出错 |

“声明自检不过”是声明内容和现实规则矛盾，算漂移 1；“登记格式写错”是文件本身不合格式，算无法对账 2。同时有漂移和未核实时报 1。
- **部分核对**：`--no-content`、Windows 本机运行（WSL 目录被跳过）、`--ai-platform` 过滤三种情况下，文本第一屏和 JSON 都标出（`coverage` 为 `partial`，`partial_reasons` 列原因），退出码规则不变（无漂移仍可 0），所以只看退出码的每周任务不要带这三个选项；默认的 `complete` 才是全量。基线回退（`baseline_worktree:*`）也标 `partial`，但无漂移时退出码是 2。WSL 经 `/mnt/c` 读 Windows 目录；Windows 没有源仓副本时只能 `--no-content`。
