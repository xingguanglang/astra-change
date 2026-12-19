# 两个分支各自能编译，组合后会发生什么？

以结算费率为例。A 给终端增加 `Fee(int)`，最低收费 25 分。B 新增预览入口，传入 1000 分。B 单独编译时只能调用 `Fee(long)`，按 1% 收取 10 分。组合后，编译器为同一行代码选中了 `Fee(int)`。结算仍按 10 分收费，预览却显示 25 分。两个作者修改了不同文件，调用者也符合访问规则。

下面的对照实验用同一对提交运行默认检查和 Roslyn 检查，比较它们能提供哪些证据。每组均为手写的微型 C# 示例。

## 复现

在 Windows 上准备 Git、Python 3.12 或更高版本、`pyproject.toml` 的基础依赖、.NET Framework 及 Visual Studio 2022 或 Build Tools 自带的 Roslyn 4.14。从源码目录或解压后的源码包根目录执行。

```powershell
python benchmarks/binding_replay.py
```

脚本在独立的临时 Git 仓库中写入固定基线和两个同父提交，禁用用户 Git 配置与初始化模板。两次审查使用相同提交 ID。脚本不联网、不读取用户项目，也不运行示例业务代码。Roslyn 助手在内存中编译源码并提取绑定与诊断。若想单独执行开头的计费示例，可运行 `python tools/demo_pair.py --run-tests`。

完整回放后，脚本会写入或覆盖 `results/binding_replay.json`。每条记录保留预期、两份原始审查结果和不符合预期的项目。所有断言均符合预期时退出码为 0。环境缺失会中止运行，请检查本次退出码，以免误用旧结果。

## 本机回放

| 样例 | 默认 | Roslyn | 关键证据 |
| --- | --- | --- | --- |
| `overload` | clean | interaction | B 的费用预览从 `Fee(long)` 改绑到 `Fee(int)` |
| `extension` | clean | interaction | A 新增实例方法，B 的 `c.Apply()` 不再调用扩展方法 |
| `constructor` | clean | interaction | B 的 `new Parcel(n)` 从按克计量的 `long` 构造器改绑到按千克计量的 `int` 构造器 |
| `ambiguous_null` | clean | interaction | A 新增 `byte[]` 重载，B 传入 `null`，仅组合后与 `string` 重载产生歧义，报 CS0121 |
| `one_side_only` | clean | clean | A 单独已改绑，B 仅增加收据类，组合没有进一步改变目标 |
| `reordered` | clean | clean | A 调整声明顺序，B 新增调用，方法位置移动但声明标识保持不变 |
| `overlap` | indeterminate | indeterminate | 双方对 `Ledger.cs` 的编辑不同，工具不会自动合并该文件 |
| `broken_side` | clean | indeterminate | A 已有未定义名称 CS0103，组合后仍存在，不能归因于两边交互 |
| `policy` | interaction | interaction | A 新增调用限制，B 新增不符合该限制的广告入口，两种模式都能发现 |
| `units_blind_spot` | clean | clean | A 把超时单位从秒改成毫秒，B 仍乘以 1000。调用目标没有改变，两种模式都会漏掉 |

## 解读

三个改绑例和一个组合编译错误都只有 Roslyn 模式报告了交互。脚本逐项核对编译错误码、各快照错误数、规则、重叠路径、可比较调用数。对改绑还核对前后声明标识、行号和 UTF-8 字节范围。扩展方法示例在调用前包含中文与表情，以覆盖字符偏移换算。

最后一例刻意保留了业务盲区。即使所有回归断言都符合预期，`clean` 仍只代表当前检查没有发现问题。这里使用简化的框架引用和内存编译，未加载真实解决方案的包、条件配置或源码生成器。人工设计的案例不能用来估算真实 PR 的误报率、召回率或部署收益。
