---
name: video-intake
description: 用 VideoIntake.exe 下载 B站、抖音等公开视频，恢复采集、提取音频字幕、生成导出视频笔记。适用公开链接和本机媒体；网页、PDF、Office 不用。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
---

# 视频收存与笔记

## 直接下载

用户给出单条链接并要求下载时，用本机视频收存应用的 `collect`。这一步只收存内容。用户需要笔记时用 `collect-note`。

Windows PowerShell 每次从当前用户的持久安装绑定查找程序，旧终端也能跟随升级。

```powershell
$app = [Environment]::GetEnvironmentVariable('VIDEO_INTAKE_EXE', 'User')
if ([string]::IsNullOrWhiteSpace($app)) { $app = $env:VIDEO_INTAKE_EXE }
if ([string]::IsNullOrWhiteSpace($app)) {
    $app = (Get-Command VideoIntake.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty Source)
}
if ([string]::IsNullOrWhiteSpace($app) -or -not (Test-Path -LiteralPath $app -PathType Leaf)) {
    throw '找不到已安装的 VideoIntake.exe，请检查本机安装路径或 VIDEO_INTAKE_EXE。'
}
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
```

用 `& $app --json` 调用下文各命令。把链接作为单个参数传给应用，保存退出值后解析返回的 JSON。

```powershell
$url = '<用户提供的公开链接>'
$reply = & $app --json collect $url
$exitCode = $LASTEXITCODE
$result = $reply | ConvertFrom-Json
```

日常调用省略 `--runtime-root`，与桌面应用共用任务、配置和成果。隔离测试用 `& $app --json --runtime-root $testRoot collect $url --dry-run` 校验链接。看到 `data.executed=false` 表示仅通过预检，此时没有新任务或下载文件。`collect-note` 和 `note-file` 也支持预检。

## 核对下载结果

1. 查看 `success`、`data.status` 和 `data.id`。退出值 0 表示命令成功，1 表示明确失败，2 表示用法错误，3 表示结果未知。应用可能返回已有任务，`data.reused=true` 表示沿用同一任务记录。
2. 用 `jobs get '<任务编号>'` 回读同一任务。`data.status=SUCCESS` 且 `data.outputs_intact=true` 时，从 `data.outputs` 找到 `kind=media` 的视频，并读取文件路径、大小和 SHA-256 校验值。用 `collected get '<成果编号>'` 按 `outputs[].id` 再查文件。核对文件信息与任务记录一致后，交付真实本机路径。只有结果能确认时，才标明本次下载或复用。
3. 遇到执行中、超时、`UNKNOWN` 或输出不完整，先查已有任务。缺少任务编号时用 `jobs list` 按来源和发起时间核对，列表支持 `--limit`，翻页时把 `data.next_cursor` 传给 `--cursor`。结果未确认时保留现场，暂停重提。只有明确失败且已处理失败原因、确认可恢复的任务才用 `jobs resume '<任务编号>'`。校验不通过的文件先核对原件和回执。

## 其他常用操作

| 命令 | 用途 |
| --- | --- |
| `collect-note '<链接>' --screenshots` | 收存内容后生成笔记。需要首帧时加 `--screenshots` |
| `note-file --artifact '<成果编号>'` | 直接用已有成果生成笔记。处理本机文件时用 `--file '<文件路径>'` |
| `jobs export '<任务编号>' --out '<目标.zip>'` | 导出已完成笔记的正文及附件，保留 Markdown 相对链接 |
| `collected list` | 查看采集成果并查找成果编号 |
| `collected import --file '<本机视频>' --source-url '<原链接>'` | 登记已有视频及来源，适用于缺少预览参数的视频号链接 |
| `extract --file '<本机视频>' --audio --out-dir '<目录>'` | 提取音频。下载站点字幕用 `extract --subs --url '<链接>' --out-dir '<目录>'` |
| `resolve '<链接>'` | 在本机识别平台和来源编号 |
| `capabilities` / `--version` | 查看支持的平台和命令，或核对当前安装版本 |

笔记使用应用的模型配置。用 `config show` 查看当前配置。用户明确指定型号时加 `--model '<型号>'`，明确使用轻量模型时加 `--role light`。新笔记先保存在应用任务内，按用户要求导出。写入 Obsidian 前核对目标仓库的目录规范和附件相对链接。

排查登录时，`doctor` 只核对本机登录资料是否存在。以应用侧栏或对应登录页的校验结果判断登录状态。启动后显示「正在校验…」时先等结果，确认登录失效后在应用内恢复。报告只引用状态。

同一台 Windows 的 WSL 可通过互操作调用同一个 exe。把 Windows 绑定的程序路径用 `wslpath -u` 转换，交给应用的本机文件路径用 `wslpath -w` 转换。

已明确下载目录或旧回执格式时，可用同一程序的 `download --url '<链接>' --out-dir '<目录>' --work-root '<任务目录>'`。固定业务与历史回执见[旧版调用与恢复](references/legacy-cli.md)。

## 适用与边界（原说明）

> 在 Windows 调用已安装的 VideoIntake.exe 下载 B 站（哔哩哔哩）、抖音等公开视频，查找或恢复采集任务、核对已有文件、提取音频或字幕、生成和导出视频笔记。适用于公开链接和本机媒体。普通网页、PDF、Office 文档走对应工具。
