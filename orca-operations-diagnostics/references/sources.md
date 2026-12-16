# 按版本验证

官方优先：先按[官方来源](official-sources.md)读文档站索引、设置页、命令行参考和发布说明；版本变了先走[版本变更流程](version-change.md)。本页是命令清单层面的按版本验证，补充本机取证。

1. 固定官方 orca-cli 选择的单一可执行文件，核主机、调用身份、命令行版本、运行时版本和本次观察时间。Linux 终端外不要执行同名读屏程序。连接失败记录哪个入口失败，不启动桌面做验证。
2. 在所选主机运行 `python -B scripts/probe.py`，可加 `--full` 保存命令名。用 `--compare 前.json 后.json` 离线比较；加 `--online` 另读官方文档索引（页数与摘要哈希）和最新发布版本，升级前后各存一份就能看出文档站和版本的变化。只查版本、随版指南、索引、固定帮助和状态，不按索引运行命令。没有本地客户端时从已确认的宿主机运行，不能把本机状态当作远端状态。
3. 用 `skills get orca-cli --references` 定位专项参考，编排读 `skills get orchestration`。结合 `agent-context --json`、父命令与精确帮助核对遗漏。对未知写命令不去掉帮助试探。
4. 对照[仓库](https://github.com/stablyai/orca)、[发行记录](https://github.com/stablyai/orca/releases)、对应版本代码、[议题与维护者回复](https://github.com/stablyai/orca/issues)。主分支与已装版分列，再查本机已有回执或隔离实验。
5. 记录问题、版本、权限、对象、证据途径、结论、反例、未验和失效条件。版本、身份、权限、主机或结果变化只复验相关项。冲突时保留两层证据。

[1.4.310 说明](https://github.com/stablyai/orca/releases/tag/v1.4.310)涉及界面换主入口。在一个 Windows 样本中，1.4.309 和 1.4.310 分别列出 437 和 440 项，均能单独查询 bot new-chat 帮助。界面按钮、命令可查、当前身份能执行、执行后会话是否改变要逐项核实。
