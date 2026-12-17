---
name: windows-mcp-on-demand
description: 按需用 Windows-MCP 截图、读取界面元素、操作已授权的 Windows 窗口；WSL 可经 SSH 复用。与 Cua Driver 互补；网页内容用浏览器 Skill。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
---

# Windows-MCP 按需控制

> 本 Skill 现为 [native-gui-control](../native-gui-control/SKILL.md) 的后端模块：新任务先读统一入口选择 Cua 或 Windows-MCP；此处保留 Windows-MCP 自身的安装、令牌、调用与收尾细节。目录名与 `scripts/server.py` 路径被 Windows 计划任务绑定，不可更名或移动。

本机 Windows 12070 专用。Windows 使用 scripts/client.py；WSL 使用 scripts/wsl_client.py，经已配置的 windows-host-codex 调用相同 Windows 客户端。无需常驻 MCP 注册或重启应用。

开始前读 [操作与部署](references/operations.md)，核当前实际安装、任务、令牌就绪和目标窗口控制者。用户未录入令牌时停在本人录入步骤，不生成、代填或输出秘密。

按已授权范围调用 status → start → tools，确认鉴权、回环监听及工具集合。Snapshot 读取新鲜元素，Screenshot 输出本地文件路径、摘要和媒体类型；不要把图片编码回传。call 的参数来自 UTF-8 JSON 文件。任何运行或界面未知结果先回读，不能自动重放输入。

Windows 原生操作按当前任务和真实效果，在 Cua Driver 与 Windows-MCP 之间选择，按需互补、不设固定总排名。能保持原前台、鼠标和输入焦点不变时优先 Cua 后台路径，其余按能力和实测选择；不能把截图成功解释为后台隔离。先核显示布局和唯一自建/授权窗口，能用副屏则用，前台操作后恢复鼠标和焦点。结束时关闭精确自建未保存测试窗口、stop 并回读端口和自有进程退出；保留用户窗口和其他控制者。

PowerShell、FileSystem、Registry、Process、Scrape 在服务端排除且客户端拒绝。Notification/Clipboard/App 等其余工具仍受任务授权限制；发现工具不产生发送、登录或操作其他应用的授权。

2026-10-23已实测Windows本机及WSL经SSH同一客户端的鉴权、15工具、截图、界面读取、中文记事本、不保存关闭和启停收尾；鼠标/焦点最终恢复，原用户窗口保留。此结论仅覆盖本次场景，不代表后台键鼠隔离或任意应用通过。App的近似标题与缓存窗口风险、原失败及独立读证范围见操作文档；后续以03-05唯一交接及回报为准。

## 适用与边界（原说明）

> 按需使用 Windows-MCP 截图、读取界面元素并操作已授权的 Windows 窗口；Windows 本机调用或 WSL 经 SSH 复用同一客户端。根据任务与实测选择，与 Cua Driver 按需互补；网页内容流程继续用浏览器 Skill。
