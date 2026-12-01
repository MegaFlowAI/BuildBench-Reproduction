# ARM64 → x86_64 补跑结果（3 个案例）

更新日期：2026-12-01

## 结论

本次补跑的 3 个 BuildBench 案例均已在 GitHub Actions 的 Ubuntu 24.04 x86_64 runner 上复现为 `historical_failure_reproduced`。三个案例都真实进入目标架构的包构建并以非零状态退出；官方诊断无缺失，也没有新增失败诊断。

| 案例 | 结果 | 官方/重放诊断 | 全流程耗时 | 证据 |
| --- | --- | ---: | ---: | --- |
| `launchpad-noble-arm64-amd64-python-intbitset-0ede6db7f446` | matched | 2 / 2 | 106.71 s | [run 46605678859](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46605678859), artifact `15465269111` |
| `launchpad-resolute-arm64-amd64-pybigwig-56ac842288ce` | matched | 4 / 4 | 74.71 s | [run 46605678859](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46605678859), artifact `15466905490` |
| `launchpad-noble-arm64-amd64-lua-luv-e9dbd90452a8` | matched | 5 / 5 | 107.95 s | [run 46610294098](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46610294098), artifact `15469250537` |

## 为排除复现环境干扰所做的调整

- `python-intbitset`：Release 导出器额外带入的 `wget 1.21.4-1ubuntu4.4` 依赖 `libssl3t64`，与历史冻结环境中的 `libssl3 3.0.10` 冲突。该 `wget` 不是源码构建依赖，因此仅在一次性运行时副本中移除该 fallback，并使用 OBS 本地 bootstrap；官方源码输入未修改。
- `pybigwig`：官方日志使用 `/usr/bin/x86_64-linux-gnu-gcc`，GitHub runner 的 merged-/usr 环境记录为 `/bin/x86_64-linux-gnu-gcc`。判定器只归一化这两个等价路径，实际失败仍是 `libBigWig.a` 的非 PIC `R_X86_64_PC32` 重定位链接错误。
- `lua-luv`：这是概率性的线程/handle 生命周期竞态。10 次探索运行中多次在第 98 个线程亲和性测试后得到 SIGSEGV/Error 139；dh-lua 的失败包装目标可能是 `test-lua-dynamic-real` 或 `test-app-dynamic-real`。判定器仅对该案例的这两个动态前端 Error 139 做等价归一化。最终 CI 第一次尝试即得到 5/5 诊断完全匹配。

本轮没有修改三个案例的官方源码输入、冻结包版本或官方失败日志。


