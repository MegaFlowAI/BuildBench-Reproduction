# 7 个案例的三轮稳定性复现报告

更新日期：2026-12-02

## 测试方法

- 使用同一冻结提交 `d226c3e45b3cc25535b40c5727dc42299c1e1cae`。
- 在 GitHub Actions 中连续执行 3 个独立轮次；每轮重新分配 runner、拉取冻结资产并创建构建容器。
- ARM64 目标使用 `ubuntu-24.04-arm`，x86_64 目标使用 `ubuntu-24.04`。
- 构建失败是目标现象；只有证据判定为 `historical_failure_reproduced` 才计作匹配。
- `html-xml-utils` 和 `lua-luv` 每轮最多执行 10 次，命中后提前停止。

工作流：[Actions run 46770752489](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46770752489)

## 总结

三轮共得到 21 个“案例 × 冷启动轮次”结果，其中 17 个匹配，轮次通过率为 80.95%。

| 案例 | 第 1 轮 | 第 2 轮 | 第 3 轮 | 稳定性 | 平均全流程耗时 |
| --- | --- | --- | --- | --- | ---: |
| `python-intbitset` | matched | matched | matched | 稳定，3/3 | 56.06 s |
| `ectrans` | matched | matched | matched | 稳定，3/3 | 99.22 s |
| `libmceliece` | matched | matched | matched | 稳定，3/3 | 77.47 s |
| `simavr` | matched | matched | matched | 稳定，3/3 | 91.82 s |
| `pybigwig` | matched | matched | matched | 稳定，3/3 | 76.62 s |
| `lua-luv` | mismatch（10 次用尽） | matched（第 2 次） | matched（第 2 次） | 概率性，2/3 轮；2/14 次尝试 | 732.25 s |
| `html-xml-utils` | unexpected success（10/10） | unexpected success（10/10） | unexpected success（10/10） | 不稳定，0/3 轮；0/30 次尝试 | 707.52 s |

## 逐轮结果

| 轮次 | 匹配数 | `lua-luv` | `html-xml-utils` | 汇总证据 |
| --- | ---: | --- | --- | --- |
| 1 | 5/7 | 10 次均未完整匹配；6 次构建失败、4 次成功 | 10 次均构建成功 | artifact `15554650664` |
| 2 | 6/7 | 第 1 次构建成功，第 2 次完整匹配 | 10 次均构建成功 | artifact `15554137268` |
| 3 | 6/7 | 第 1 次诊断不完整，第 2 次完整匹配 | 10 次均构建成功 | artifact `15555995737` |

## 结论与建议

`python-intbitset`、`ectrans`、`libmceliece`、`simavr` 和 `pybigwig` 可以视为当前 GitHub Actions 冻结环境中的稳定复现案例：三轮均在第一次构建中匹配，且没有出现新的环境依赖错误。

`lua-luv` 的故障本身是线程/handle 生命周期竞态。10 次预算能提高轮次成功率，但本次只有 2/3 轮成功、单次严格匹配率为 2/14；它适合作为概率性复现案例，不应对外描述为单次稳定复现。

`html-xml-utils` 的官方失败是并发 LTO 输出损坏。当前两 CPU、10 次预算在三个独立 ARM64 runner 上共执行 30 次，全部构建成功，因此当前配置不能稳定复现该官方失败。若要求稳定，需要进一步构造可审计的调度扰动或复原官方 worker 的精确 CPU/存储调度条件，不能把“偶尔曾命中”当作稳定结论。


