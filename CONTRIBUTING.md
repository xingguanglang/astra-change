# Contributing to Astra Change

## English

Use Python 3.12 or later and Git 2.38 or later. Work in a virtual environment and install from your checkout.

```sh
python -m pip install ".[tokens,mcp]"
python -m astra doctor
python tools/run_checks.py
python tools/demo_team.py
python tools/package_astra.py
python tools/verify_release.py
```

The first tokenizer use may download the public vocabulary. Windows with Visual Studio 2022 Roslyn 4.14 enables extra semantic checks. Full rewards execution needs the Windows .NET Framework C# compiler. The Git history tests use disposable repositories. Do not run tests on code you do not trust.

- Keep examples small and original. Add a failing case and a counterexample that must pass. For graph changes, test repeated calls, removed edges and a changed receiver type.
- In a pull request, include the behavior change, exact commands, operating system and any skipped checks. If you change a benchmark, keep the old denominator and call out sample reuse.
- Keep test data synthetic or from pinned public sources. Never include credentials, usernames, absolute machine paths or private diffs. Do not commit generated files from `results/`.
- Add each distributable file to the allowlist in `tools/package_astra.py`. A new public command needs an example in both guides.

For release verification, use a clean checkout, run the suite again, review the manifest, and compare the attached reports against the recorded input fingerprint. The checked-in report describes the release machine. CI writes its own record under `results/`.

## 中文

建议使用 Python 3.12 及以上版本和 Git 2.38 及以上版本。在虚拟环境里运行上面的命令。首次按 Token 计量可能下载公开词表。完整语义检查需要 Windows 上的 Visual Studio 2022 Roslyn 4.14。执行奖励示例还需 .NET Framework 的 C# 编译器。Git 历史测试使用临时仓库。请只执行可信代码。

- 提交小而独立的示例，包含应当失败和应当通过的对照。修改调用图时要验证重复调用、边被删除和接收者类型改变的情况。
- PR 中说明改动、验证命令、系统和跳过的检查。基准如有调整，保留原来的分母并说明是否重复使用了样本。
- 测试数据只用自造样例或固定的公开来源。不要上传凭据、用户名、个人机器路径、私有补丁和 `results/` 中的原始输出。
- 将新增发布文件列入 `tools/package_astra.py` 的白名单。新命令需在中英文指南中提供示例。

发布时在干净工作区复测，检查文件清单并核对测试输入摘要。仓库中保留的是发布机器的测试记录，CI 单独写入 `results/`。
