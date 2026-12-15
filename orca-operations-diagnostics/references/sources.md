# 按版本验证

1. 固定官方 orca-cli 选择的单一可执行文件，核主机、调用身份、命令行版本、运行时版本和本次观察时间。Linux 终端外不要执行同名读屏程序。连接失败记录哪个入口失败，不启动桌面做验证。
2. 在所选主机运行 `python -B scripts/probe.py`，可加 `--full` 保存命令名。用 `--compare 前.json 后.json` 离线比较。只查版本、随版指南、索引、固定帮助和状态，不按索引运行命令。没有本地客户端时从已确认的宿主机运行，不能把本机状态当作远端状态。
3. 用 `skills get orca-cli --references` 定位专项参考，编排读 `skills get orchestration`。结合 `agent-context --json`、父命令与精确帮助核对遗漏。对未知写命令不去掉帮助试探。
4. 对照[仓库](https://github.com/stablyai/orca)、[发行记录](https://github.com/stablyai/orca/releases)、对应版本代码、[议题与维护者回复](https://github.com/stablyai/orca/issues)。主分支与已装版分列，再查本机已有回执或隔离实验。
5. 记录问题、版本、权限、对象、证据途径、结论、反例、未验和失效条件。版本、身份、权限、主机或结果变化只复验相关项。冲突时保留两层证据。

[1.4.310 说明](https://github.com/stablyai/orca/releases/tag/v1.4.310)涉及界面换主入口。在一个 Windows 样本中，1.4.309 和 1.4.310 分别列出 437 和 440 项，均能单独查询 bot new-chat 帮助。界面按钮、命令可查、当前身份能执行、执行后会话是否改变要逐项核实。
