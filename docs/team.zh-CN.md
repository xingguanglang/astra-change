# 三个客户端同时修改一个文件

[三客户端实测](live-trial.zh-CN.md) · [项目首页](../README.zh-CN.md) · [English guide](team.md) · [脚本演示记录](team-demo.json)

Codex、Claude Code 和 Antigravity 可以同时修改 `DeliveryFees.cs`。关键是**给每个客户端打开不同的 Git 工作树**。三个目录各有一份文件，保存时互不覆盖。它们共用一个本地 Git 仓库。Astra 提示改动重叠，预览已经提交的修改，并按需更新本地集成分支。

在同一台机器上使用可信仓库。不同的克隆目录各有独立的 Git 数据，即使在同一台机器上，也不会共享这套会话、分支和便笺。Astra 不启动三款客户端，不调用模型，不实时同步编辑器里的文字，也不会推送到远程。团队命令可以协调 Git 管理的各种语言文件，源码分析功能面向 C#。

## 独立插件

把 [astra-team.pyz](https://github.com/xingguanglang/astra-change/releases/download/v0.4.0/astra-team.pyz) 下载到项目目录旁边。准备好 Python 3.12+ 和 Git 2.38+，将 `my-project` 替换成至少有一次提交的 Git 仓库目录。

```sh
python -I -S astra-team.pyz start my-project shipping
python -I -S astra-team.pyz watch my-project shipping
```

让三个客户端分别打开命令打印的对应目录。用 Ctrl+C 停止监看。各自提交后，运行 `python -I -S astra-team.pyz sync my-project shipping --json` 预览，再按第 4 步核对并应用。

下文的 `python -m astra team` 要求当前 Python 环境已安装 Astra。使用独立插件时，把这个前缀替换成 `python -I -S "<astra-team.pyz 的绝对路径>"`。独立插件只有可选的 MCP 服务需要额外安装 Python 依赖。

## 先跑自动演示

准备 Python 3.12 或更高版本，以及支持 `merge-tree --write-tree` 的 Git。可用 `git merge-tree -h` 查看可用参数。在 Astra 源码根目录执行以下命令。

```sh
python -m pip install .
python tools/demo_team.py
```

[演示脚本](../tools/demo_team.py) 会创建一个临时仓库和三个工作树。三个真实线程通过屏障同步，各自在独立目录中改文件并提交。客户端名称只是模拟动作的标签。整个过程不请求模型，也不执行 C# 程序。

| 轮次 | 同一个文件里发生的改动 | 实际核对的结果 |
| --- | --- | --- |
| 第一轮 | 分别改三个函数 | 预览返回 `ready`，应用返回 `merged`，三个工作树快进后都能看到全部修改 |
| 第二轮 | 给同一个函数的同一行写入三个不同价格 | 应用返回 `conflict`，集成分支停在第一轮，三份提案均保留 |

脚本还会检查原分支、原 HEAD 和原工作区内容是否保持不变。全部检查通过时输出 JSON 并返回退出码 0。演示结束后会回收临时目录。下面的练习另建一套会保留在本地的工作树。

## 1. 创建协作会话

每个终端都使用已安装 Astra 的 Python 环境。练习时请先配置 Git 提交身份，并从其他仓库以外的空目录开始。接入已有项目时可跳过示例初始化，直接从项目根目录启动会话。

```sh
git init -b main shipping-shop
cd shipping-shop
```

在新仓库中把下面的代码保存为 `DeliveryFees.cs`。

```csharp
public static class DeliveryFees
{
    public static int Standard()
    {
        return 100;
    }

    public static int Express()
    {
        return 250;
    }

    public static int Pickup()
    {
        return 0;
    }
}
```

```sh
git add -- DeliveryFees.cs
git commit -m "Base shipping fees"
```

回到原仓库根目录，执行一次以下命令。

```sh
python -m astra team start . shipping --base HEAD --agents codex claude antigravity --dir ../shipping-workers
```

`shipping` 是会话名。`--dir` 指定的父目录必须位于所有工作树之外，且为空或尚未创建。省略时，默认在仓库同级的 `仓库名-astra/会话名` 下创建各个工作树。只有基线提交的文件会进入工作树，原目录中尚未提交的内容留在原处。

每个会话支持 2 至 10 个不同的成员名。会话名和成员名都以小写字母开头，可包含小写字母、数字和短横线，最多 31 个字符。避开系统保留设备名，成员不能叫 `integration`。协作期间各个工作树应一直使用各自的分支。

## 2. 分别打开三个目录

以 `start` 打印的路径为准。表中路径相对于原仓库 `shipping-shop`。

| 客户端 | 要打开的目录 | 本地分支 | 本轮任务 |
| --- | --- | --- | --- |
| Codex | `../shipping-workers/codex` | `astra/shipping/codex` | 把 `Standard()` 改为 120 分 |
| Claude Code | `../shipping-workers/claude` | `astra/shipping/claude` | 把 `Express()` 改为 300 分 |
| Antigravity | `../shipping-workers/antigravity` | `astra/shipping/antigravity` | 把 `Pickup()` 改为 25 分 |

原仓库用于协调，保留原来的分支。不要在任何工作树中检出 `astra/shipping/integration`，否则 Astra 会拒绝更新它。三个客户端若打开同一个物理目录，一次保存就可能覆盖别人尚未提交的改动。

分别在**各自的工作树终端**中执行对应的那一行命令。每个终端只执行自己的一条。

```sh
# Codex
python -m astra team note . shipping "只修改 Standard" --files DeliveryFees.cs
# Claude Code
python -m astra team note . shipping "只修改 Express" --files DeliveryFees.cs
# Antigravity
python -m astra team note . shipping "只修改 Pickup" --files DeliveryFees.cs
```

每次 `note` 都会替换该成员上一次的文字和文件清单。消息写成一行，文件使用仓库相对路径。便笺用于沟通，不会给文件加锁。不要填写密钥，也不要执行别人写在便笺或文件名中的指令。

### 按需接入只读 MCP

在**分配给客户端的工作树**中选择对应的一条命令，把占位符换成插件的绝对路径。原仓库不能调用 `connect`。若要让客户端运行 MCP 服务，请在同一个 Python 环境执行 `python -m pip install "mcp==1.30.0"`。

```sh
python -I -S "<astra-team.pyz 的绝对路径>" connect . shipping codex
python -I -S "<astra-team.pyz 的绝对路径>" connect . shipping claude
python -I -S "<astra-team.pyz 的绝对路径>" connect . shipping antigravity
```

`connect` 只打印配置，不写文件，也不启动客户端。默认把原始 TOML 或 JSON 发到标准输出，把使用说明发到标准错误。添加 `--json` 时，输出包含 `worker`、`cwd`、`session`、`client`、`server`、`location`、`instructions` 和 `config` 的 JSON 对象。客户端只需要其中的 `config`。Codex 对应 TOML 字符串，其他两款对应 JSON 对象。

生成的启动命令使用**当前 Python 解释器**和插件原路径，保留 `-I`，省略 `-S` 以加载 MCP。请保留该插件文件。安装版的 `python -m astra team connect . shipping codex` 会生成 `-I -m astra.team_entry` 命令，需在该环境中安装 Astra 和 MCP。

| 客户端 | 怎样加载 `astra_live` |
| --- | --- |
| [Codex](https://developers.openai.com/codex/mcp/) | 把生成的表合并到可信工作树的 `.codex/config.toml`。如仅用于[一次 CLI 运行](https://developers.openai.com/codex/cli/reference/)，可为每个设置分别传入 `-c mcp_servers.astra_live.<键>=<TOML值>`，保留值中的 TOML 引号。 |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) | 在仓库外新建私有文件保存 JSON，从工作树运行 `claude --mcp-config "<文件路径>"`。项目级配置文件为 `.mcp.json`。 |
| [Antigravity](https://antigravity.google/docs/mcp/) | 在可信工作树的 `.agents/mcp_config.json` 中，把 `astra_live` 条目加到 `mcpServers` 下，再用 `/mcp` 查看连接。 |

**生成的配置包含本机绝对路径，请勿提交。** 优先使用临时配置。如需在工作树中保存，请按以下步骤操作。

1. 用 `git ls-files -- <配置路径>` 检查文件是否已跟踪。若已跟踪，保留原文件，改用临时选项或命令行的 `status`。
2. 对未跟踪的文件，用 `git check-ignore -v -- <配置路径>` 查看忽略规则。必要时，用 `git rev-parse --git-path info/exclude` 找到本地排除文件，仅追加对应的精确路径，例如 `/.agents/mcp_config.json`。这份排除文件由所有工作树共享。
3. 保留已有设置，遇到同名服务先停下来核对。切勿用重定向覆盖已有文件。完成后用 `git status --short --untracked-files=all` 确认工作树干净。会话结束时只撤销自己新增的本地设置。

让客户端实际调用 `team_status` 并查看返回结果。这个服务只提供这一项只读工具。每个重叠路径会区分“已改”和“仅预告”。有已提交或未提交改动都算已改，同一成员只算一次。只有便笺声明路径时算预告。再次调用可刷新状态。向云端模型提供状态前，确认文件名和便笺可以分享。

在研究版中，可以先用 `{"budget":256}` 调用 `team_status`。多人实际修改的路径排在最前面，其次是单人修改，最后才是纯预告。每行分别列出实际编辑者和仅预告者。长路径缩写保留开头和结尾。若有多个活跃文件、成员名过长或出现截断提示，请提高预算，或在集成前查看完整的本地 CLI 输出。默认 4000 字符，最高 16000 字符。

### 在本机检查只读服务

在分配给该客户端的工作树内运行。按需把 `codex` 换成 `claude` 或 `antigravity`。自检要加载 MCP 依赖，请省略 `-S`。安装版可以把插件命令替换为 `python -I -m astra.team_entry`。

```sh
python -I "<astra-team.pyz 的绝对路径>" probe . shipping codex --json
python -I "<astra-team.pyz 的绝对路径>" probe . shipping codex --saved --json
```

第一条命令只启动本机内置的状态服务，实际通过标准输入输出查询一次。第二条会先比对项目配置中 `astra_live` 这一项，要求与 `connect` 生成的设置完全一致，额外字段也会被视为差异。自检不执行配置文件里的命令，不读取全局客户端配置，不调用模型，不验证客户端是否已信任项目。使用外部配置时请用第一条。最后仍要在实际客户端中确认能调用 `team_status`。

退出码 0 表示 `ready`。退出码 1 表示自检未通过。若返回 `missing_config`、`invalid_config` 或 `different_config`，先将项目配置和生成值逐项比较。遇到 `mcp_missing` 请检查 Python 环境。遇到 `timeout`、`server_failed`、`unexpected_tools` 或 `status_failed` 请检查安装情况、工作树和会话。参数或工作树错误的退出码为 2。

## 3. 查看重叠，分别修改并提交

在原仓库查看当前状态，或持续轮询。用 Ctrl+C 停止监听。

```sh
python -m astra team status . shipping
python -m astra team watch . shipping --interval 4
```

`watch` 只在状态变化时打印，轮询间隔可设为 1 至 3,600 秒。加 `--json` 可输出机器可读结果，监听模式下每次更新输出一行 JSON。命令行状态可能含有本机绝对路径，对外分享前请检查。

`files` 是便笺中声明的路径，`dirty` 是尚未提交的改动和未跟踪文件，`changed` 是成员分支已经提交的变化。即使还没动手，只要便笺中写了相同路径，也会看到重叠提示。是否冲突要看实际的合并预览。

让三个客户端各自只改分配到的返回值。在每个工作树中分别核对并提交，确保暂存区没有夹带其他改动。

```sh
git branch --show-current
git diff -- DeliveryFees.cs
git add -- DeliveryFees.cs
git diff --cached
git commit -m "Adjust assigned shipping fee"
```

## 4. 先预览，再更新集成分支

请各方暂停编辑。在原仓库先预览已提交的修改。

```sh
python -m astra team sync . shipping --json
```

如果任务要求**指定成员都必须交付改动**，预览和应用时均加上 `--require-changes codex claude antigravity`。仅有客户端成功退出、任务便笺或空提交都不能通过。指定成员的提交必须相对其与集成分支的共同基线有文件差异。只负责评审的成员不用列入。合并完成后用普通的状态命令确认，已集成的改动不会被当作新交付。

预览可能生成尚无分支指向的 Git 对象，现有分支和文件保持不变。看到 `ready` 后，把下方两处 `<commit>` 替换为预览返回的**完整 `commit` 值**。先核对第一条命令显示的差异，确认后再执行第二条命令。

```sh
git diff astra/shipping/integration <commit>
python -m astra team sync . shipping --apply --expect <commit>
git diff HEAD..astra/shipping/integration -- DeliveryFees.cs
```

`--apply` 会重新计算合并结果。配合 `--expect`，只有与预览完全一致的结果才能更新本地 `astra/shipping/integration` 分支。Git 还会在同一个事务中核对所有成员分支和集成分支的指向。省略 `--expect` 时，可能应用预览后发生变化的结果。原分支和原工作区都留在原处。

| 状态 | 接下来怎么做 |
| --- | --- |
| `ready` | 复核预览结果，决定是否应用 |
| `merged` | 核查本地集成版本，通知各成员快进 |
| `unchanged` | 集成分支已包含全部成员提交 |
| `dirty` | 在列出的工作树中检查尚未提交的内容，提交需要保留的改动后再试 |
| `incomplete` | 查看 `missing` 列出的成员，核对是否真正提交了文件改动。集成分支没有前移。 |
| `conflict` | 集成分支没有前移，先协调冲突再重试 |
| `stale` | 重新计算的提交与 `expected` 不同，本次没有更新分支。重新预览并审查，再使用新的完整提交编号 |

在 Windows 上，Astra 检出文件、检查改动和快进时会读取 Git 当前生效的 `core.autocrlf` 与 `core.eol`。仓库配置优先于用户默认值。若提交后仍看到 `dirty`，先在对应工作树查看 `git status --short` 和 `git ls-files --eol`，核对项目的 `.gitattributes`。Astra 不会改写你的 Git 配置。

下一轮开始前，在**三个干净的工作树中各执行一次**下面的命令。它只让当前成员的本地分支快进，不会从远程拉取。

```sh
python -m astra team pull . shipping
```

若 `pull` 期间集成分支再次前移，当前工作树可能已快进到 `target`，但仍落后于新的 `integration_head`。此时返回 `behind` 和**退出码 1**，自动化流程应停止。请审查新增提交，确认工作树干净后再次执行 `pull`。若分支已分叉，重新预览集成。`sync` 遇到 `dirty`、`conflict` 或 `stale` 也返回退出码 1。参数或操作错误返回 2。

快进成功后，在一个成员工作树中执行项目原有的构建和测试。Git 能自动合并的代码仍可能存在行为冲突。是否将集成结果纳入原分支，由维护者另行审查决定。

## 同一行冲突时怎样恢复

要复现第二轮，先让所有成员拉取第一轮集成结果。再分别把 `Standard()` 中的同一行返回值改为 130、140、150，各自提交并重新预览。

1. 暂停编辑，查看 `conflicts`。若有 `conflict_markers`，里面的行号属于试合并结果。每个成员仍持有自己的版本。
2. 在原仓库用 `git diff astra/shipping/integration...astra/shipping/codex -- DeliveryFees.cs` 比较上次成功集成以来的提案。把末尾分支名换为 `claude`、`antigravity`，逐一查看。
3. 共同确认应采用的价格。对这个示例，在每个值不同的工作树里只修改争议行，核对差异后在原成员分支追加提交。保留其他独立改动。复杂冲突请停下来，由维护者逐项协调。
4. 再次预览。只在复核 `ready` 结果后应用，随后让各成员分别快进。便笺里若仍有同一路径，重叠提示可能继续出现。可在对应工作树执行 `python -m astra team note . shipping "已完成"` 更新便笺并清空声明路径。

## 安全结束会话

停止监听并关闭客户端。在原仓库检查 `git worktree list`，在每个成员工作树检查 `git status --short --ignored`。妥善保存仍需要的未提交、未跟踪或被忽略的文件。用 `git branch --merged astra/shipping/integration` 确认各成员分支的提交已被集成。

可以保留全部工作树，以后继续使用。若决定退役，先备份只存在于本机的内容，逐个核对完整路径，再通过 Git 的工作树管理功能清理已确认干净的目录。保留原分支、成员分支和集成分支。会话需要所有已登记的工作树，移除任何一个后就无法沿用这套流程，原会话名也不会自动释放。下一次请使用新的会话名和空目录。

## 应用前验证预览

**测试以你的本机权限运行，没有沙箱。** 请先审查命令、各分支及中间组合中的代码和测试，确认可信后再运行。测试可以读取环境变量、访问网络，也能修改临时目录以外的文件。

把 `<full-preview-commit>` 替换成已审查预览的完整提交编号。所有验证选项都要放在 `--run` 之前。其后的内容是你明确指定的可信前台命令，Astra 直接启动它，不经过 shell。

```sh
python -m astra team verify . shipping --expect <full-preview-commit> --pairs-on-failure --timeout 120 --json --run python -m unittest -q
```

只有预览状态为 `ready` 且提交编号匹配时才运行测试。可用 `--require-changes` 要求指定成员提交实际文件改动。Astra 先测试当前集成版本，再把有新增提交的成员分别单独合入同一集成版本进行测试，最后测试全体候选。每次都在新的临时快照中依次运行同一命令。快照只包含已跟踪的普通文件，没有 `.git`，遇到符号链接或子模块会拒绝验证。

`--pairs-on-failure` 为可选项。仅当有 3 至 6 名成员参与且只有全体候选失败时，才追加两两组合测试。每次命令只有退出码为 0 才算成功。各快照发现的测试集可能不同，请先核对实际运行的测试。两两结果不能证明因果关系或测试覆盖率。

默认隐藏测试输出，加 `--show-output` 可将其转发到标准错误流。仅 `status=passed` 时 `verify` 返回 0，其他情况返回 1 或 2。验证不会移动集成分支。复核后另行执行 `python -m astra team sync . shipping --apply --expect <full-preview-commit>` 应用结果。

### 确认老测试确实跑了

本节及 `probe` 属于研究分支。请从本分支源码运行，或用 `python tools/package_team.py --out results/astra-team-research.pyz` 构建。v0.4.0 发布包没有这两个命令。

```sh
python -m astra team verify . shipping --expect <full-preview-commit> --pairs-on-failure --json --unittest-pattern "test_*.py"
```

严格模式使用当前 Python 解释器重新发现测试。它比较每份快照实际启动的 unittest 用例 ID，保留重复项并忽略运行顺序。报告只包含数量和摘要。删改用例名或加入新用例都会触发 `suite_changed`，留给维护者复核。无用例、跳过、预期失败、意外成功、运行错误或证据缺失也不放行。用例名不变时，断言内容仍可能被修改。重要的兼容性检查宜在仓库之外单独保存，使用固定测试入口。

| 结果 | 如何解释 |
| --- | --- |
| `possible_interaction` | 基线与单方通过，合并候选失败，需复查失败用例和运行环境 |
| `baseline_failed` 或 `worker_failed` | 先复查基线或单方。落后的成员会先与本轮集成点试合并 |
| `suite_changed` 或 `inconclusive` | 测试集或执行证据不足以作出通过结论 |
| `stale` | 工作区或提交已经变化，重新预览并验证 |

`--run` 只根据进程结果判定，报告标为 `exit_code_only`。返回 1 视为失败，其他非零状态或超时需复查。请使用 PATH 中的命令或解释器绝对路径，脚本路径相对于各快照。快照读取原始 Git 内容，单个文件不超过 64 MiB，不应用换行转换或导出规则。超时只管理前台进程。两两检查最多覆盖 6 位成员。即使全部两两检查通过，完整候选失败仍然阻止验证通过。

可在受信任的源码副本运行 `python -I -S tools/demo_team_verify.py`。它在临时仓库中演示两项折扣单独有效、叠加后超过上限，再修复并应用。过程使用脚本，不调用模型。
