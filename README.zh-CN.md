# Astra Change

[![Astra 验证](https://github.com/xingguanglang/astra-change/actions/workflows/astra.yml/badge.svg)](https://github.com/xingguanglang/astra-change/actions/workflows/astra.yml)
**v0.4.0** · Python 3.12+ · [MIT](LICENSE) · [English](README.md)

> **研究分支** · [三个客户端各改一个文件，Git 无冲突，合在一起却失败](https://github.com/xingguanglang/astra-change/blob/research/verify-preview/research/interaction.zh-CN.md)。从本分支源码运行 `python -I -S tools/demo_team_verify.py`。新命令 `team verify` 和 `team probe` 尚未进入 v0.4.0 下载包。

Astra 是本地运行的 C# 代码分析工具，提供命令行和只读 MCP 服务。改代码前，输入任务和字符预算，找出可复用的方法、调用关系、项目规则和相关测试。改完后，对照 Git 基线检查公开接口和旧测试的变化，安排首批回归测试。

[使用指南](docs/guide.zh-CN.md) · [架构](docs/architecture.zh-CN.md) · [测试报告](docs/test-report.zh-CN.md) · [参与贡献](CONTRIBUTING.md)

**想让多个 AI 同时改代码？** [下载独立版 Astra Team](https://github.com/xingguanglang/astra-change/releases/download/v0.4.0/astra-team.pyz)，或用完整版的 `astra team`。支持任意语言的 Git 仓库。[查看三个工作树、合并预览和只读 MCP 接入教程](docs/team.zh-CN.md)。

### 三客户端实测

Claude Code、Codex 和 Antigravity 在 Windows 上同时修改了这个项目。同一文件中三个函数的修改成功合并。同一行改成三个不同值时，工具阻止了合并。统一改法后，三个工作树重新同步，历史里仍能找到原来的提案。[查看三轮实测记录和限制](docs/live-trial.zh-CN.md)，或运行 `python tools/replay_clients.py`，离线回放三方的真实改动。

0.4 版新增 `team connect`，为当前工作树生成 MCP 接入配置。给 `team sync --apply --expect` 传入预览返回的完整提交编号，复核期间有人提交了新改动，工具会拒绝应用与预览不同的结果。

## 从一键领取开始

已有的奖励服务支持单领。现在要增加 `ClaimAll`，怎样找到防止重复发奖的逻辑？改动它会影响哪些测试？

在 Python 3.12 或更高版本的虚拟环境中运行以下命令。安装完成后，基础示例可在本机运行，无需 .NET SDK、模型密钥或外部服务。

```sh
git clone https://github.com/xingguanglang/astra-change.git
cd astra-change
python -m pip install .
python -m astra plan examples/rewards "ClaimAll ClaimLocked" --budget 2400
python -m astra impact examples/rewards Astra.Rewards.RewardService.ClaimLocked
python -m astra check examples/rewards --json
```

开发说明会列出单领和批量领取共用的 [`ClaimLocked`](examples/rewards/Services/RewardService.cs)。`impact` 会给出通往 **6 个候选测试方法** 的调用路径。`check` 会读取 [3 条项目规则](examples/rewards/astra.toml)，返回 `"violations": []`。这些命令只分析源码，尚未执行测试。

运行 `python -m astra doctor --lang zh` 可检查本机环境。部分命令行提示、源码注释和报告使用中文。

## 一次审查能发现什么

[仓库自带的演示](demo.py) 在一个单进程、内存存储的 C# 服务里刻意引入了两种缺陷。[实测记录](demo-report/evidence.json) 展示了静态规则和行为测试各自能发现的问题。

| 改动 | 静态审查 | 行为测试 |
| --- | --- | --- |
| 批量入口绕过鉴权，直接写入库存 | 触发 3 条规则 | 2 个旧测试都通过，新增的鉴权测试失败 |
| 发奖后漏记领取状态 | 未触发规则 | 原有的单领测试失败 |
| 两个入口都先鉴权，在同一把锁内共用发奖逻辑 | 未触发规则 | 6 个测试全部通过，包含并发争抢 |

[双分支计费示例](tools/demo_pair.py) 展示了另一类问题。一条分支新增计费重载，另一条分支增加预览。两边都能编译，合并后预览费用却从 10 分变为 25 分，实际结算仍是 10 分。`pair --roslyn` 能定位调用目标改变的那一行。[查看对照记录](benchmarks/pair.json)。

## 三个客户端同时改一个文件

运行 `python tools/demo_team.py`，用三个脚本客户端和真实 Git 工作树回放两轮并行修改。分别修改不同函数时可以自动合并，同时给同一行写入不同值时，集成分支会停在上次成功的提交。脚本不调用模型。

实际协作时，在可信 Git 仓库中运行 `python -m astra team start . shipping`。让 Codex、Claude Code、Antigravity 分别打开输出中的三个目录，各自在自己的工作树中提交，再用 `python -m astra team sync . shipping` 预览。[查看协作步骤](docs/team.zh-CN.md) · [查看演示记录](docs/team-demo.json)

## 接入自己的 C# 仓库

- 用 `plan` **定位代码**，把其中的 `@id` 交给 `show` 展开原文，或交给 `impact` 反查调用者和测试。
- 用 `suggest` **提取候选规则**，人工确认后写入配置。`check --base` 可检查公开声明变化、旧测试被删除或禁用、基线规则被修改等情况。
- 用 `test-plan` **安排回归顺序**，按时间预算推荐首批测试。可导入 VSTest TRX 耗时和按测试分别采集的 Coverlet JSON。合并前仍应跑完整回归。

### CI

在 CI 环境中安装 Astra，把 `astra.toml` 放到分析根目录，并拉取可信基线提交。在 Bash 中将该提交的哈希写入 `BASE_SHA`，从分析根目录执行以下命令。

```sh
python -m astra check . --base "$BASE_SHA" --html results/review.html --sarif results/review.sarif
```

用退出码决定是否放行。`0` 表示未发现阻断项，`1` 表示发现问题、缺少规则或解析不完整，`2` 表示检查未能完成。无法可靠映射到当前行的告警仍会保留在 SARIF 中。[仓库工作流](.github/workflows/astra.yml) 验证 Astra 本身和随附示例。

### MCP

在 Astra 源码根目录运行 `python -m pip install ".[mcp]"`。让客户端通过 stdio 启动 `astra-mcp`，参数为 C# 项目的绝对路径。服务提供任务规划、源码查看、测试影响分析和改动复核。客户端会收到源码片段，请只连接有权读取项目的客户端。[配置和版本对照](docs/guide.zh-CN.md#作为只读-mcp-服务)。

## 适用边界

扩展方法、虚分派、生成代码和反射都可能让语法调用图漏报或误报。在 [36 个公开提交的回放](research/public_tests.md) 中，22 个提交修改了旧测试文件。默认模式推荐的前三个方法在 **5 个提交** 中命中了至少一个这样的文件。启用 `--extensions` 后命中 **10 个提交**，但全部 36 个提交的累计候选方法数也从 120 增至 1,415。命中文件无法说明测试是否会失败。

可选的 Roslyn 分析需要 Windows，以及带 Roslyn 4.14 的 Visual Studio 2022 或 Build Tools。它使用基础框架引用分析可独立编译的源码集合。真实解决方案仍需在原环境中构建和测试。

本地 SQLite 缓存包含从源码提取的数据。分析命令加 `--no-cache` 可避免持久化索引。`plan` 的预算仅覆盖本次返回的正文。
