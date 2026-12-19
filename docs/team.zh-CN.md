# 三个客户端同时修改一个文件

[项目首页](../README.zh-CN.md) · [English guide](team.md) · [演示记录](team-demo.json)

Codex、Claude Code 和 Antigravity 可以同时修改 `DeliveryFees.cs`。关键是**给每个客户端打开不同的 Git 工作树**。三个目录各有一份文件，保存时互不覆盖。它们共用一个本地 Git 仓库。Astra 提示改动重叠，预览已经提交的修改，并按需更新本地集成分支。

在同一台机器上使用可信仓库。不同的克隆目录各有独立的 Git 数据，即使在同一台机器上，也不会共享这套会话、分支和便笺。Astra 不启动三款客户端，不调用模型，不实时同步编辑器里的文字，也不会推送到远程。团队命令可以协调 Git 管理的各种语言文件，源码分析功能面向 C#。

## 独立插件

把 [astra-team.pyz](https://github.com/xingguanglang/astra-change/releases/download/v0.3.0/astra-team.pyz) 下载到项目目录旁边。准备好 Python 3.12+ 和 Git 2.38+，将 `my-project` 替换成至少有一次提交的 Git 仓库目录。

```sh
python -I -S astra-team.pyz start my-project shipping
python -I -S astra-team.pyz watch my-project shipping
```

让三个客户端分别打开命令打印的对应目录。用 Ctrl+C 停止监看。各自提交后，运行 `python -I -S astra-team.pyz sync my-project shipping` 预览。添加 `--apply` 才会更新本地集成分支。再按下文从各个干净的工作树运行 `pull`。本文的 `python -m astra team` 都可以替换为 `python -I -S <astra-team.pyz的绝对路径>` 或安装后的 `astra-team`。

接入可选的只读 MCP 时，在虚拟环境中安装 `mcp==1.30.0`。将该环境的 Python 解释器设为启动命令，参数填 `["-I", "<astra-team.pyz的绝对路径>", "serve", "<分配给该客户端的工作树绝对路径>", "shipping"]`。此时省略 `-S`，让解释器能加载 MCP。独立版服务只提供指定仓库和会话的 `team_status`。向云端助手提供状态前，请确认便笺和文件名可以分享。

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

预览可能生成尚无分支指向的 Git 对象，现有分支和文件保持不变。用 `git diff astra/shipping/integration <commit>` 查看与上次集成的差异，把 `<commit>` 替换为返回的提交哈希。看到 `ready` 并确认组合后的修改符合预期，再执行以下命令。

```sh
python -m astra team sync . shipping --apply
git diff HEAD..astra/shipping/integration -- DeliveryFees.cs
```

`--apply` 会重新计算合并结果，更新时核对分支指向，**只移动本地的 `astra/shipping/integration` 分支**。原分支和原工作区都留在原处。有人在预览后又提交了代码时，请重新预览。

| 状态 | 接下来怎么做 |
| --- | --- |
| `ready` | 复核预览结果，决定是否应用 |
| `merged` | 核查本地集成版本，通知各成员快进 |
| `unchanged` | 集成分支已包含全部成员提交 |
| `dirty` | 在列出的工作树中检查尚未提交的内容，提交需要保留的改动后再试 |
| `conflict` | 集成分支没有前移，先协调冲突再重试 |

在 Windows 上，Astra 检出文件、检查改动和快进时会读取 Git 当前生效的 `core.autocrlf` 与 `core.eol`。仓库配置优先于用户默认值。若提交后仍看到 `dirty`，先在对应工作树查看 `git status --short` 和 `git ls-files --eol`，核对项目的 `.gitattributes`。Astra 不会改写你的 Git 配置。

下一轮开始前，在**三个干净的工作树中各执行一次**下面的命令。它只让当前成员的本地分支快进，不会从远程拉取。

```sh
python -m astra team pull . shipping
```

如果当前成员分支已经与集成分支分叉，先核对额外提交，再重新预览集成。快进成功后，在一个成员工作树中执行项目原有的构建和测试。Git 能自动合并的代码仍可能存在行为冲突。是否将集成结果纳入原分支，由维护者另行审查决定。

## 同一行冲突时怎样恢复

要复现第二轮，先让所有成员拉取第一轮集成结果。再分别把 `Standard()` 中的同一行返回值改为 130、140、150，各自提交并重新预览。

1. 暂停编辑，查看 `conflicts`。若有 `conflict_markers`，里面的行号属于试合并结果。每个成员仍持有自己的版本。
2. 在原仓库用 `git diff astra/shipping/integration...astra/shipping/codex -- DeliveryFees.cs` 比较上次成功集成以来的提案。把末尾分支名换为 `claude`、`antigravity`，逐一查看。
3. 共同确认应采用的价格。对这个示例，在每个值不同的工作树里只修改争议行，核对差异后在原成员分支追加提交。保留其他独立改动。复杂冲突请停下来，由维护者逐项协调。
4. 再次预览。只在复核 `ready` 结果后应用，随后让各成员分别快进。便笺里若仍有同一路径，重叠提示可能继续出现。可在对应工作树执行 `python -m astra team note . shipping "已完成"` 更新便笺并清空声明路径。

## 可选的只读 MCP 状态查询

在 Astra 源码目录执行 `python -m pip install ".[mcp]"`。让每个客户端从它自己的工作树中启动下面的 stdio 服务，也可以把 `.` 换成该工作树的绝对路径。

```sh
astra-mcp . --team shipping
```

等价的 Python 命令是 `python -m astra.mcp_server . --team shipping`。可选工具 `team_status(budget=4000)` 只读查询指定会话的便笺、文件重叠和落后提交数。需要刷新时再次调用。它无法发布便笺、提交或同步代码。其他 MCP 工具可以返回源码片段，请只连接有权读取项目的客户端。

## 安全结束会话

停止监听并关闭客户端。在原仓库检查 `git worktree list`，在每个成员工作树检查 `git status --short --ignored`。妥善保存仍需要的未提交、未跟踪或被忽略的文件。用 `git branch --merged astra/shipping/integration` 确认各成员分支的提交已被集成。

可以保留全部工作树，以后继续使用。若决定退役，先备份只存在于本机的内容，逐个核对完整路径，再通过 Git 的工作树管理功能清理已确认干净的目录。保留原分支、成员分支和集成分支。会话需要所有已登记的工作树，移除任何一个后就无法沿用这套流程，原会话名也不会自动释放。下一次请使用新的会话名和空目录。
