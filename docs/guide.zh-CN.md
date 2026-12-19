# Astra v0.4.0 使用指南

[中文首页](../README.zh-CN.md) · [English guide](guide.md) · [架构](architecture.zh-CN.md) · [测试报告](test-report.zh-CN.md)

**先看离线演示。** [两个分支都能编译，合并后预览费用从 10 分变成 25 分](../benchmarks/pair.html) · [首批只跑 1 到 3 个测试会漏掉什么](../benchmarks/selection.html) · [一键领取回放](../demo-report/index.html)。在本地浏览器中打开这些 HTML 文件。要重新生成回放，请运行下文的 `demo.py`，打开生成的 `results/demo/index.html`。

## 从单领扩展到批量领取

演示从仅支持单领的 C# 服务出发，新增批量领取。把基线测试文件保留下来，每次用同一份旧测试重新编译新版实现。示例中的两个缺陷是刻意构造的。

| 版本 | 静态约束 | 旧测试原样复跑 | 当前版本的行为测试 |
| --- | --- | --- | --- |
| 初始单领 | 通过 | 2 项通过 | 2 项通过 |
| 批量入口绕过鉴权并直接操作库存 | 触发 3 条 | 2 项通过，旧测试没有调用新入口 | 新增的身份检查测试失败 |
| 发放后忘记写入领取记录 | 通过 | 旧单领测试失败 | 同样发现重复发奖 |
| 两个入口都先检查身份，共用锁内的发奖逻辑 | 通过 | 2 项通过 | 6 项通过，包含 20 轮并发争抢 |

行为测试在首个失败处停止。示例只覆盖单进程内存模型，重启不保留状态。多实例部署还需要独立验证持久化、事务隔离、身份来源和重复请求处理。静态通过也不能证明运行时的访问控制正确。

## 快速开始

使用 Python 3.12 或更高版本。比较基线时需要 Git。脚本默认使用标准输出，诊断和长度统计写入标准错误。以下为 PowerShell，可在项目根目录运行。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install ".[tokens,mcp]"
& $py -m astra doctor --lang zh
& $py -m astra doctor --json
& $py -m astra index examples/rewards
& $py -m astra plan examples/rewards '新增一键领取，保留单领和重复领取保护' --unit o200k_base --budget 1200
& $py -m astra show examples/rewards Astra.Rewards.RewardService.ClaimLocked
& $py -m astra impact examples/rewards Astra.Rewards.RewardController.ClaimAll
& $py -m astra check examples/rewards --html results/static.html
```

只用基础命令时可用 `python -m pip install .`。默认按 Unicode 字符计数。选择 `o200k_base` 时，tiktoken 首次使用可能联网下载公开词表，切换到 `chars` 可省去词表依赖。计量范围是 `plan` 返回的正文，后续展开、工具消息和模型生成内容另计。

Windows 上运行完整的示例验证需要 Windows PowerShell 和 .NET Framework 的 C# 编译器。只会编译包内示例，使用临时目录。同时省略 `--tokens` 和 `--run-tests` 即可生成按字符计量的静态页面，行为结果显示为未执行。

```powershell
& $py demo.py --tokens --run-tests
& $py -m unittest discover -v -p 'test_astra*.py'
```

## 接入自己的 C# 仓库

将 `$repo` 换为你的 C# 项目目录。下文 `--base`、`pair` 和 `test-plan` 示例需要完整的本地 Git 历史以及实际存在的提交或分支。解压源码包时可以先试用前三个分析命令。

```powershell
$repo = (Resolve-Path '.\examples\rewards').Path  # 替换为自己的项目目录
& $py -m astra index $repo --json
& $py -m astra suggest $repo
& $py -m astra plan $repo '需求、对象名或错误文本' --mode hybrid --budget 4000
& $py -m astra check $repo --base HEAD --html results/change.html
```

1. **确认扫描范围。** 默认递归读取指定目录中的 UTF-8 `.cs` 文件，包括未提交和未跟踪文件。跳过版本控制、缓存、构建输出等目录，列表见 [index.py](../astra/index.py) 的 `SKIP`。目录链接不跟随，源文件链接拒绝读取。Unity 可直接传 `Assets/Scripts`，路径和规则都以所传目录为根。
2. **复核项目约定。** `suggest` 检查同一个类型的不同公开入口是否都以相同的、可定位的调用开头，给出来源行号和 TOML 草案。观察到的习惯需要人工确认。工具不会自动改写配置。把认可的规则写入该目录的 `astra.toml`，可参考[示例](../examples/rewards/astra.toml)。
3. **生成开发说明。** 默认 `symbols` 综合声明、命名、注释和实现中的词项，再沿相邻调用补充依据。`hybrid` 在预算至少为 1,000 时预留约一半篇幅给全文检索片段，适合显示名、配置键、报错等线索。它需要多做一次全文扫描。输入包含的项目文本均应视为数据。
4. **核对原文。** 复制 `plan` 输出中以 `@` 开头的标识，传给 `show` 或 `impact`。PowerShell 中给标识加单引号。标识绑定文件路径与规范化内容，文件改动后重新检索。也可使用无歧义的完整名称。类型节点只展示声明，CLI 展开普通成员会给出整个成员。
5. **检查改动。** `check --base HEAD` 比较当前工作区与已提交的 HEAD，包括暂存区以外的改动。在 CI 中改用可信的基线提交 SHA，并确保该提交及文件已拉取。报告会指出受影响的符号、优先复测的候选调用路径、公开声明变化、被移除或忽略的测试，以及被修改或删除的基线规则。新增规则也会检查当前源码。
6. **验证行为。** 运行项目自己的构建、旧回归、需求验收、端到端测试。受影响的测试优先跑，合并前保留全量验证。未传 `--base` 的 `check` 仅核查当前声明的静态规则。

### 用编译器区分同名重载

需要确认重载时，可为相应命令加上 `--roslyn`。如果同一个类同时声明 `Pay(int)` 和 `Pay(string)`，候选图可能把两个调用都关联到两份实现。Roslyn 可以将已绑定的本地调用映射回具体声明。对返回值链式调用和跨文件的 partial 类也有帮助。

```powershell
& $py -m astra index examples/rewards --roslyn --json
& $py -m astra plan examples/rewards '发放奖励' --roslyn
& $py -m astra impact examples/rewards Astra.Rewards.RewardService.ClaimLocked --roslyn
& $py -m astra check examples/rewards --roslyn --html results/typed.html
```

此选项面向 Windows 上装有 Visual Studio 2022 或 Build Tools 和 Roslyn 4.14 的机器。只从受信任的安装目录加载分析器。每次在临时目录编译包内的小型辅助程序，使用内存中的源码和基础框架引用建立一个编译单元。不会运行目标项目、项目文件、源生成器或自定义构建步骤。显式请求该模式后，如果编译单元有错误，命令以 2 退出。未唯一映射的调用继续保留语法候选，只有确认的边会被标记。

含 Unity 引擎引用、第三方包、自定义编译符号或多个独立程序集的完整解决方案通常需要项目自身的依赖环境。请使用默认语法模式，并在原 CI 中编译验证。`pair` 和 `test-plan` 也支持可选的编译器模式。MCP 使用语法候选。

`check --base HEAD --roslyn` 还会对照基线和工作区中内容相同的调用文件。若同一处调用对应的本地声明 ID 改变，将以 `astra.binding_shift` 要求复核。它能发现添加重载给旧调用带来的影响。声明位置移动本身不触发该规则。

### 规则语义

| kind | 检查内容 |
| --- | --- |
| `forbid_type` | 在 `scope` 范围禁止引用指定简单标识符。可能命中同名字段。 |
| `restrict_call` | 将目标类型和方法的可识别调用限制在 `allow` 路径集合内。 |
| `require_guard` | 指定入口中必须出现对应调用。用 `methods = ["*"]` 包括未来的公开普通方法，用 `first = true` 要求首条语句直接调用。 |

路径使用区分大小写的正斜线，`*` 匹配一段内的字符，`**` 可跨层。指定的入口消失会阻断验证。规则检查不执行任何仓库内脚本，也不执行 `astra.toml` 里的文本。

`check` 的退出码为 0 时，已检查的规则没有发现阻断项。1 表示存在问题、项目没有配置规则或语法无法完整解析。2 表示参数、路径、配置或 Git 数据有误。可加 `--json` 供 CI 读取。用 `--sarif results/change.sarif` 同时写出 SARIF 2.1.0。已删除的基线声明等问题无法准确标在当前行，保留在结果属性中。CI 应直接检查退出码。附带的 [GitHub Actions 示例](../.github/workflows/astra.yml) 验证工具及奖励夹具，实际项目需要单独接入自己的构建和测试。

### 合并前预检两个分支

```powershell
& $py -m astra pair $repo feature-a feature-b --json
& $py -m astra pair $repo feature-a feature-b --roslyn --json
& $py tools/demo_pair.py --run-tests --html results/pair.html
```

命令读取已经提交的 C# 和 `astra.toml`，使用唯一共同基线，依次检查基线、两个分支和独立路径合成的联合版本。它不会修改 Git 对象、切换分支或执行仓库代码。例如 A 收紧库存写入规则，B 增加一条直接写库存的调用。两条分支各自能通过，合成后才会触发规则。

| 输出 | 含义 |
| --- | --- |
| `interaction` | 基线和两个单分支通过，联合版本新增静态违规、编译错误或调用目标变化 |
| `preexisting` | 基线或某个分支已有问题，不能单独归因于组合 |
| `indeterminate` | 例如双方同时修改同一文件且内容不同，需要真实合并后验证 |
| `clean` | 已分析范围内没有触发静态规则 |

两边和共同基线都需要有效的 `astra.toml`。使用 `--roslyn` 时，基线或单边编译出错会标为 `indeterminate`。只有组合版本编译出错时，会保留编译器的诊断。如果四个版本都能编译，工具对照合并版本与持有相同调用文件的分支。若某一边已经绑定到合并后的目标，不归因于两边的交互。比较使用去除 UTF-8 BOM 并统一 CRLF 后的文件内容、调用起止字节和可唯一回查的本地声明 ID。外部方法、动态调用、无法确认的声明不参与。报告给出可对照的调用数。

计费示例中，分支 A 新增 `Fee(int)`，分支 B 实现了预览。两个分支只改各自的文件。组合后预览的调用转向最低收费 25 分的新重载。运行上面的演示命令可在临时目录实际执行两版内置示例，核对预览和结算。也可查看[原始测量](../benchmarks/pair.json)、[十组双分支实验](../benchmarks/binding_replay.md)和[完整输出](../benchmarks/binding_results.json)。

实际合并队列仍要编译合并版本并运行测试。仓库历史不足、基线不唯一或无法完成扫描时不能放行。跨服务接口、配置和业务语义不在此命令的验证范围内。例如单位从秒改为毫秒而调用签名不变时，实验中的两种检查均未发现问题。

### 给首批回归测试分配时间

在有本地改动的仓库中，从旧版本和新版本分别搜索与改动有关的测试。每轮优先选择单位预计时间能多触达几个改动声明的测试。同分时优先新加或修改过的测试，再按耗时和名称稳定排序。找不到唯一耗时记录时，每个测试方法暂估 1,000 毫秒。使用真实 TRX 耗时能改善估计。

```powershell
& $py -m astra test-plan $repo --base HEAD --budget-ms 3000
& $py -m astra test-plan $repo --base HEAD --budget-ms 3000 --extensions
& $py -m astra timings first.trx second.trx --out times.json
& $py -m astra test-plan $repo --base HEAD --budget-ms 3000 --durations times.json --json
```

`times.json` 的键为测试方法完整名，值为正整数毫秒。重载可用 `完整名|signature` 区分，签名取自候选项。每份 TRX 会按方法汇总参数化测试耗时，多次运行取中位数。未执行的测试不计。静态索引识别出的禁用方法不进入队列。

JSON 的 `selected` 和 `deferred` 分别列出首批和后续建议。每个测试的 `covers` 和报告的 `uncovered` 都是 `changes` 数组的零基下标。`estimated` 标出缺少实测时长的项目。静态关联无法证明实际代码覆盖率，预算也无法保证运行时间。命令只给出排序，不执行项目，不生成跳过测试的配置。解析不完整时退出 1。合并前仍应跑全量回归。

**项目常用 C# 扩展方法时**，可为 `impact` 或 `test-plan` 加 `--extensions`。它只在普通调用找不到候选时补充可能的调用关系，支持能推断类型的变量、参数，以及类型上的唯一静态属性。JSON 中相关测试路径标为 `extension_candidate`，不能与 `--roslyn` 同用。它不会修改架构规则的判断。

在[三份公开仓库的复盘](../research/public_tests.md)中，22 次提交可用修改过的旧测试文件作对照，首批三个方法的文件命中从 5 次增到 10 次。36 次提交合计候选方法也从 120 个增到 1,415 个，因此默认关闭。这是同一批样本上的对照，命中文件无法说明实际测试会失败。

### 利用旧版本的运行记录

如果 CI 已在某个基线提交逐个测试采集 **Coverlet 原生 JSON**，可把调用关系和历史证据一起用于排序。示例中，`$base` 是采集报告时的提交，`/ci/src` 是那次运行中源码所在的路径。报告使用相对路径时省略 `--source-root`。每个 `--report` 后依次给出测试方法完整名和独立的报告文件。

```powershell
$base = git -C $repo rev-parse HEAD
& $py -m astra coverage $repo --base $base --source-root /ci/src --report Shop.Tests.Single one.json --report Shop.Tests.Batch batch.json --out coverage.json
& $py -m astra test-plan $repo --base $base --coverage coverage.json --durations times.json --budget-ms 3000
```

工具不会运行目标项目或读取报告中列出的源文件路径。Coverlet 文件本身无法证明由哪个测试或提交产生。请在可信 CI 中按测试分别保存和标记，勿把全套报告贴到单条测试上。导入时从所给 Git 提交计算所有 C# 文件的摘要，后续排序时再核对。摘要不一致时终止。测试主体已变化、已删除或名称不唯一时不沿用历史命中。

在原先的静态得分上，每轮额外计入本次新增命中的旧版改动行数，再除以预计耗时。只新增的行没有历史记录。历史数据还可以找到没有静态调用链的测试，此时 `chain` 留空，`observed` 给出旧文件行号。文件比对受重复行、代码移动和预处理分支影响。所有首批建议都需要用当前版本的测试结果复核。

内置示例的 [9 个变异](../benchmarks/test_selection.md) 中，纯静态排序和字母序首测都发现 1 个。加入 [旧版本命中行](../benchmarks/observed_selection.md) 后首测发现 6 个，全量测试发现 8 个。这个改进是在看过同一批结果后探索的。另取旧实验未碰过的 [8 个比较条件](../benchmarks/holdout.md)，首测分别发现 6 和 8 个。其中 6 个变异会让任何测试都失败，均匀随机首测的理论期望约为 7.67 个。两组实验都来自同一教学示例，不能外推为真实项目检出率。

## 作为只读 MCP 服务

若只安装了基础依赖，请先在 Astra 源码根目录运行 `& $py -m pip install ".[mcp]"`。

```powershell
& $py -m astra.mcp_server examples/rewards
```

MCP 客户端使用 stdio。安装后可用 `astra-mcp` 启动，唯一的位置参数为仓库绝对路径。也可以让客户端启动已安装 Astra 的 Python 解释器，参数依次为 `-m`、`astra.mcp_server` 和仓库绝对路径。目录只在服务启动时设置。示例配置的字段名需要与客户端匹配。

```toml
[mcp_servers.astra]
command = '<已安装 Astra 的 Python 解释器绝对路径>'
args = ['-m', 'astra.mcp_server', '<项目绝对路径>']
```

- `plan_change(query, budget, previous)` 返回检索结果。MCP 使用字符预算，范围为 256 到 16,000。首次省略 `previous`。在同一对话里仍保有上次正文时，可传回首行 `revision` 的值。被扫描的 C# 内容、规则、任务、预算和输出都未变时只返回简短确认。上下文被清理后请重新获取全文。
- `read_symbol(key, budget)` 按标识展开当前版本的符号，拒绝过期标识。
- `review_change(previous, budget)` 用同一次服务进程中改动前的 `revision` 对照当前工作区，返回阻断项、变动文件、候选回归测试和静态未触达的声明。保留最近两份不同规划，复核可以重复调用。重启后需要重新规划，无法恢复先前快照。这个对照不依赖 Git。
- `affected_tests(key, budget)` 从指定符号反查关联测试并列出候选调用路径。
- `check_architecture()` 核对当前仓库规则，无 Git 对照，不运行项目代码。

仅把服务接到有权读取该项目的客户端。MCP 客户端及其模型会收到工具返回的源码片段。索引默认保存在本机用户缓存目录的 `AstraChange` 下，SQLite 中含标识符、注释和声明等项目数据。CLI 用 `--no-cache` 禁用持久化。每次重新读取并计算内容摘要，命中缓存时省去 AST 重解析。MCP 在最近一次调用图之外保留最近两份规划引用的快照。源文件不变时复用该图，规则仍会重新加载。

## 证据边界

Astra 使用 Tree-sitter 和局部类型提示。相同方法名、重载、反射、虚分派、源生成、条件编译和外部依赖都可能让静态分析漏报或误报。公开声明检查是源码级的保守复核，不能保证二进制兼容、数据库迁移安全、网络协议兼容或真实授权。简单的首句检查也无法证明被调用的守卫函数实现正确。

示例演示了两个已知缺陷的检出方式。它无法说明真实项目的整体检出率或整段 AI 会话的 Token 节省幅度。应在独立任务集上记录旧测试和新需求的通过率、总输入 Token、额外读文件次数和修复时间。

## 复现实验

[规模实验](../benchmarks/scale.md)在同一批 2,000 个合成 C# 小文件上对照两种增量索引方式。v0.3.0 的单文件改动实验中，SQLite 复用耗时 108.146 ms，同进程内存复用耗时 13.618 ms。两种方式各测一次，均只重新解析 1 个文件。此计时包含内容摘要核对，不含磁盘读取源码、构图、模型处理和 CI 启动。完整调用图仍需重建。运行 `python benchmarks/scale.py` 可复测，所有档位的[原始数据](../benchmarks/scale.json)随包提供。

[公开仓库回放](../benchmarks/README.md)使用三个固定 C# 项目的历史版本。首次执行 `python benchmarks/public_replay.py --fetch` 拉取公开 Git 对象。后续省略 `--fetch` 可在本地重跑，输出位于 `results/public/`。只读取历史源文件，不构建或执行第三方仓库。

在已经安装全部可选依赖并缓存词表的环境中，可用 `python tools/verify_release.py --tokens --run-tests` 复验本地可信发布包。它会检查文件清单和链接，再从临时解压目录执行测试与示例。请勿对未知来源的代码包执行此脚本。
