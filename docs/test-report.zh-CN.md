# Astra Change v0.4.0 测试报告

[English](test-report.md) · [按模块统计的测试记录](verification.json) · [持续集成记录](https://github.com/xingguanglang/astra-change/actions/workflows/astra.yml)

## 发布验证

**193 项测试全部通过**，没有失败、错误或跳过。Windows 本机使用 Python 3.12.4，用时 392.429 秒。测试还覆盖了禁用第三方包后独立协作插件的运行，以及通过标准输入输出连接只读 MCP 协作服务。

Windows 发布机测试覆盖 CLI、真实 MCP 标准输入输出连接、临时 Git 仓库、Roslyn 辅助程序、历史记录导入和报告生成。[原始记录](verification.json)包含 UTC 开始时间、Python 版本、用时、测试输入摘要和每个模块的通过数量。持续集成在各操作系统上分别生成记录。缺少可选编译器时，相关测试可能跳过。

## v0.3.0 真实客户端实测

[三个真实 CLI 客户端](live-trial.zh-CN.md)并行修改这个项目，共三轮。9 次正式调用均通过 MCP 读取会话并改动了目标文件。首次合并和冲突恢复后的版本各通过了该提交中的 179 项测试。0.4 版可离线回放这些差异，回放不调用模型。

## 三个客户端能否同时修改一个文件

[并发回放](team-demo.json)用三个脚本线程模拟三个客户端，操作真实 Git 工作树。线程先等待三方读完原文件，全部写完后再分别提交。没有调用模型服务，也没有执行这份 C# 代码。

| 场景 | 实测结果 |
| --- | --- |
| 三方编辑 `DeliveryFees.cs` 的三个不同方法 | 重叠提示包含三方。预览不移动集成分支，实际合并保留 120、300、25 三个值。 |
| 三方同时给同一行写入不同值 | Git 报告冲突。集成分支停在上次成功的版本，三份提案全部保留。 |
| 成功合并后三方各自拉取 | 三个工作树全部快进。原工作区及其 HEAD 均未改变。 |

还验证了集成时分支发生变化、集成分支已被检出、二进制冲突、删除冲突、工作树处于分离状态和未提交改动等情况。MCP 只读测试对比请求前后的仓库文件。文本合并成功后，仍应在推进主分支前编译并测试集成版本。

## 合并没有文本冲突，行为还会改变吗

[手续费示例](../benchmarks/pair.json)中，四个版本均可编译。一个分支新增 `Fee(int)`，另一个增加传入整数的预览入口。合并后 `Checkout.cs` 第 10 行的目标从 `Fee(long)` 变为 `Fee(int)`。运行内置程序后，预览手续费从 10 分变为 25 分，实际结算仍为 10 分。

[十组双分支实验](../benchmarks/binding_results.json)均符合预先设定的输出。与普通规则相比，Roslyn 多识别三处调用目标变化和一次合并后才出现的编译错误。**两种模式都漏掉了签名不变的单位变化。** 十个预期包含反例和已知盲点，不能解读成缺陷检出率达到 100%。

[奖励示例](../demo-report/evidence.json)中，两项冻结的旧测试没有覆盖新入口绕过鉴权的问题，三条静态规则和新增测试发现了它。忘记记录已领取状态时，静态检查通过，原有测试失败。修正后的版本通过了六项当前测试和两项旧测试。并发测试在单个进程内争抢 20 轮。

## 哪些测试值得优先运行

每个测试方法按相同的预估成本计。名单在运行变异前确定。表中数字表示首批至少有一项测试失败的变异数。

| 变异组 | 首批方法数 | 纯静态 | 静态加历史行记录 | 全量六项 |
| --- | ---: | ---: | ---: | ---: |
| [最初九项](../benchmarks/observed_selection.json) | 1 | 1/9 | 6/9 | 8/9 |
| 同一组 | 2 | 4/9 | 6/9 | 8/9 |
| 同一组 | 3 | 6/9 | 7/9 | 8/9 |
| [另八个未使用的比较条件](../benchmarks/holdout.json) | 1 | 6/8 | 8/8 | 8/8 |

第一组沿用了推动排序改进的样本。第二组来自同一项目，其中六个变异会让任一测试失败，均匀随机选一项平均也能发现约 7.67 个。第一组的零编号变异连全量测试也没有检出。此处未测量 CI 实际节省时间。

## 公开项目回放与性能

- [代码检索](../benchmarks/summary.json)使用 GuardClauses、Humanizer 和 FluentValidation 共 36 个提交标题。前五个文件命中 24 次，关键词检索命中 23 次。在 4,000 字符上限内，展示内容涉及真实修改旧行的次数为 14 和 12。11,951 个文件版本中有 24 个解析不完整，来自 Humanizer 中两个反复出现的文件。未执行第三方项目代码。
- [默认调用图](../research/public_tests.json)与[扩展候选](../research/extension_tests.json)保留父版本测试。22 个修改过旧测试的提交中，前三个推荐方法分别有 5 次和 10 次命中对应测试文件。36 次提交合计候选从 120 增至 1,415，新增命中都来自 GuardClauses。文件共同修改无法证明用例会失败。
- [规模测试](../benchmarks/scale.json)使用 2,000 个合成文件，共 17,200 行。单文件改动时只重新解析 1 个，复用 1,999 个。SQLite 路径更新索引耗时 108.146 ms，同进程快照复用 13.618 ms。两种单改各测一次，不含读取源文件、重建调用图、CI 启动或模型调用时间。
- [上下文大小](../demo-report/evidence.json)为 1,062 个 o200k_base Token，基线奖励示例的全部源码为 1,686 个。未计后续读取、消息封装、模型输出和重试。

## 复现

使用 Python 3.12 和 Git。完整语义和行为实验使用 Windows、.NET Framework 编译器和 Visual Studio 2022 Roslyn 4.14。安装依赖、首次获取词表和拉取固定历史对象可能需要联网。

```sh
python -m pip install ".[tokens,mcp]"
python tools/run_checks.py
python tools/demo_team.py
python tools/demo_pair.py --run-tests
python demo.py --tokens --run-tests
python benchmarks/binding_replay.py
python benchmarks/observed_selection.py
python benchmarks/holdout.py
python benchmarks/scale.py
python benchmarks/public_replay.py --fetch
python research/public_tests.py
python research/public_tests.py --extensions
```

[项目首页](../README.zh-CN.md) · [并行协作指南](team.zh-CN.md)
